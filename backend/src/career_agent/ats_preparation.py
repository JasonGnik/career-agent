"""Prepare and freeze one selector-filled ATS form for the PR1 human approval gate."""
from pathlib import Path

from playwright.sync_api import Page

from .application_materials import selected_pdf
from .deck_answers import selected_letter_answer, writable_letter
from .application_approvals import save_review
from .application_judgment import assess_questions
from .application_submission import review_submit_target, same_job
from .application_tools import application_job_context, inspect_application
from .letter_policy import get_policy
from .applications import _original
from .ats_consent import human_only
from .ats_drafting import draft_evidence, draft_form
from .ats_filler import SUBMIT_GUARD, fill_fields, prepare_route, readback
from .ats_forms import read_form
from .ats_locations import posting_country
from .ats_schema import ApplicationForm, Posting
from .profile_facts import profile_facts
from .profile_projection import CONTACT_FIELDS

CONTACT_SOURCES = {'profile.' + key for key in CONTACT_FIELDS | {'full_name'}}


def inspect_ats_review(page: Page, packet: dict, job: dict, profile: dict, steps: list[dict], observation: dict):
    """Recheck the same packet and upload proofs immediately before an authorized dispatch."""
    from .applying import assert_no_upload_error, read_field_values, required_handoff
    form = ApplicationForm.model_validate(packet['form'])
    if not same_job(page.url, form.apply_url) or required_handoff(observation):
        raise ValueError('Employer destination changed or needs user verification')
    uploads = [f for f in form.fields if f.id in packet['file_hashes']]
    for missing in observation['missing_required']:
        # An uploaded attachment may be represented by a receipt and an empty picker.
        if missing['type'] != 'file' or not any(f.label == missing['label'].rstrip('* ') for f in uploads):
            raise ValueError('The employer form has unanswered required controls')
    if observation['validation_errors'] or observation['pending_uploads']:
        raise ValueError('Resolve employer form errors and pending uploads before review')
    assert_no_upload_error(page)
    fields = readback(page, form)
    for field in fields:
        if reason := packet['review_reasons'].get(field['id']):
            field.update(needs_review=True, review_reason=reason)
    actual = {f['id']: f for f in fields}
    for field in fields:
        if field['id'] in packet['boolean_answers']:
            field['value'] = packet['boolean_answers'][field['id']]
        raw = field['raw_value']
        populated = any(raw) if isinstance(raw, list) else bool(raw)
        if field['id'] not in packet['verified_values'] and populated:
            raise ValueError('Employer form contains an unverified answer: ' + field['label'])
    for key, expected in packet['verified_values'].items():
        if actual.get(key, {}).get('raw_value') != expected:
            raise ValueError(f'Answer changed or missing on readback: {key}')
    for key, digest in packet['file_hashes'].items():
        if actual.get(key, {}).get('sha256') != digest:
            raise ValueError('Attached file changed or missing on readback')
    if packet['resume_sha256'] not in packet['file_hashes'].values():
        raise ValueError('Resume upload is missing')
    # Check the live DOM too, including controls the public board did not describe.
    if page.evaluate("()=>[...document.querySelectorAll('input,select,textarea')].some(e=>e.willValidate&&!e.validity.valid)"):
        raise ValueError('Employer form still has invalid fields')
    observed = read_field_values(page, observation)
    # The public schema may omit a widget the employer added to the page.
    # Include those live controls in the packet the human sees and approves.
    schema_keys = {key for f in form.fields for key in (f.id, f.name, f.control_id) if key}
    schema_labels = {f.label.casefold() for f in form.fields if f.label}
    for item in observed:
        if (item.get('id') not in schema_keys and item.get('name') not in schema_keys
                and item['label'].strip().rstrip('* ').casefold() not in schema_labels):
            fields.append({**item, 'index':len(fields)})
    contact = {f['label']: f['value'] for f in actual.values() if f['id'] in packet['contact_ids']}
    target = review_submit_target({**observation, 'text': page.inner_text('body')}, job,
        {**profile, 'answers': {}}, {}, steps, form.apply_url, contact, verified_resume=True)
    if not target:
        raise ValueError('Final submission control is unavailable')
    return fields, observed, target


def prepare_ats_page(store, scope, rid, app, job, doc, profile, source_answers, posting: Posting,
                     page: Page, pid, steps, writer_files, writing_run_id, provider, *, reader=read_form):
    from .applying import OBSERVE, required_handoff
    form = reader(posting)
    if form.apply_url != posting.apply_url or form.job_id != posting.job_id:
        raise ValueError('Form identity differs from the selected job')
    original = _original(store, doc)
    if not original:
        raise ValueError('Original resume changed')
    files = {'resume': {'path': str(store.app_path.parent / 'uploads' / original['storage_key']),
                        'filename': original['storage_key'], 'sha256': original['sha256']}, **writer_files}
    policy = get_policy(store, scope)
    letters = {}
    if policy.mode != 'legacy':
        files.pop('cover_letter', None)
        text = policy.render(job)
        letters = {f.id: selected_letter_answer(policy, f, text) for f in form.fields if writable_letter(f)}
        uploads = [f for f in form.fields if f.file_upload and f.id in letters and letters[f.id].value]
        if uploads:
            files['cover_letter'] = selected_pdf(store, policy, job)
            groups = {f.alternative_group for f in uploads if f.alternative_group}
            for field in form.fields:
                if field.id in letters and not field.file_upload and field.alternative_group in groups:
                    letters[field.id].value = None
    judgments = {}

    def assess(questions):
        rows = assess_questions(store, scope, rid, provider, doc, questions, job_context=application_job_context(job),
                                job_id=job['id'], draft_motivation=True)
        judgments.update({j['question']: j for j in rows})
        return rows

    evidence = draft_evidence(profile_facts(store, scope), profile,
                              resume_id=doc['id'] if 'resume' not in writer_files else None)
    posting_job = {**job, 'country': posting_country(form)}
    draft = draft_form(form, profile, {k: f['filename'] for k,f in files.items()}, job=posting_job, fact_evidence=evidence,
                       job_answers=(store.get(scope, 'job_answers', job['id']) or {}).get('answers', {}),
                       selected_letters=letters, assess=assess if provider else None)
    store.event(scope, rid, 'ats_form_read', form.model_dump())
    store.event(scope, rid, 'ats_answers_drafted', draft.model_dump())

    def guard(route):
        prepare_route(route, form.apply_url)

    page.route('**/*', guard)
    try:
        page.add_init_script(SUBMIT_GUARD)
        # Reload a reused tab so an earlier draft or an autofilled answer cannot carry over silently.
        page.goto(form.apply_url, wait_until='domcontentloaded', timeout=25000)
        page.wait_for_function("""()=>!!document.querySelector('input:not([type=hidden]),textarea,select') ||
            /verify you are human|sign in to apply|no longer accepting applications/i.test(document.body.innerText)""",
            timeout=10000)
        observation = inspect_application(page, OBSERVE)
        if any(word in observation['text'].casefold() for word in ('no longer accepting applications', 'position has been filled')):
            raise ValueError('Employer posting has closed')
        if handoff := required_handoff(observation):
            return handoff
        if not same_job(page.url, form.apply_url):
            raise ValueError('Unexpected employer form redirect')
        if not same_job(job['url'], page.url) and not any(s.get('url') == page.url for s in steps):
            steps.append({'action': 'employer_handoff', 'job_id': job['id'], 'url': page.url, 'source': form.source_url})
        result = fill_fields(page, form, draft, {k: Path(f['path']) for k,f in files.items()},
                             file_hashes={k:f['sha256'] for k,f in files.items()})
        if result['selector_handoffs']:
            store.event(scope, rid, 'ats_selector_handoff', {'apply_url': form.apply_url,
                        'field_ids': result['selector_handoffs'], 'submitted': False})
        verified = result.pop('verified_values')
        missing = [next(f.label or f.id for f in form.fields if f.id in group) for group in result['missing_required']]
        hashes = {}
        contact_ids = []
        for f in form.fields:
            answer = draft.answers[f.id]
            if f.id not in verified:
                continue
            if f.file_upload:
                role = answer.value
                hashes[f.id] = files[role]['sha256']
                steps.append({'action': 'upload_' + role, 'label': files[role]['filename']})
            elif answer.source in CONTACT_SOURCES and not f.survey:
                contact_ids.append(f.id)
        if contact_ids:
            steps.append({'action': 'contact_step_observed', 'label': 'Observed candidate contact fields'})
        report = dict(page_url=page.url, draft_coverage=draft.field_coverage, **result,
                      missing_details=missing, status='blocked', reason='Required answers or attachments need attention.')
        if missing or result['failures']:
            unanswered = [f for f in form.fields if any(f.id in group for group in result['missing_required'])
                          and draft.answers[f.id].value is None]
            # Saving another answer in the interview cannot resolve a personal
            # acknowledgement. Direct the user to the employer's form for those fields.
            personal = [f for f in unanswered if human_only(f)]
            if personal:
                report['reason'] = 'Complete the personal acknowledgements or consent choices on the employer form.'
                unanswered = [f for f in unanswered if f not in personal]
            if unanswered:
                report['blocker_code'] = 'missing_candidate_fact'
                report['answer_assessments'] = [
                    {'question': f.label or f.id, 'plain_question': f.label or f.id, 'status': 'ask_user',
                     'explanation': draft.answers[f.id].reason} for f in unanswered]
            return report
        page.wait_for_function("""()=>![...document.querySelectorAll(
            '[data-state=uploading],[data-state=pending],.resume-upload-working')].some(
                e=>e.getClientRects().length && getComputedStyle(e).visibility!=='hidden')""", timeout=15000)
        packet = {'form': form.model_dump(), 'verified_values': verified, 'file_hashes': hashes,
                  'resume_sha256': files['resume']['sha256'], 'contact_ids': contact_ids,
                  'boolean_answers': {f.id:draft.answers[f.id].value for f in form.fields if f.type == 'boolean' and f.id in verified},
                  'review_reasons': {k:a.reason for k,a in draft.answers.items() if a.needs_review}}
        try:
            fields, observed, _ = inspect_ats_review(page, packet, job, profile, steps, inspect_application(page, OBSERVE))
        except ValueError as exc:
            return {**report, 'reason': str(exc)}
        packet['observed_fields'] = observed
        save_review(store, scope, app, page_url=page.url, fields=fields, answers=source_answers,
                    source_answers=source_answers, judgments=judgments, cover=files.get('cover_letter'), steps=steps,
                    run_id=rid, browser_pid=pid, ats_packet=packet, writing_run_id=writing_run_id,
                    letter_revision=policy.revision)
        return {**report, 'status': 'ready_for_review', 'reason': 'Review the filled employer form and attachments.'}
    finally:
        page.unroute('**/*', guard)
