"""Fill observed controls from candidate evidence and verify each step before advancing."""
import re

from playwright.sync_api import TimeoutError as PlaywrightTimeout

from .application_judgment import normalize
from .ats_consent import human_only
from .ats_drafting import Answer, DECLINE_OPTIONS, Draft, _choice
from .ats_filler import _attr
from .ats_schema import FormField, Option, coverage
from .deck_answers import draft_answers, standard, writable_letter
from .deck_browser import dry_run_attachments
from .workday_dom import SCAN


PROFILE_IDS = {
    'legalNameSection_firstName': 'first_name', 'legalNameSection_lastName': 'last_name',
    'addressSection_addressLine1': 'street_address', 'addressSection_city': 'city',
    'addressSection_postalCode': 'postal_code', 'addressSection_countryRegion': 'state',
    'country': 'country', 'phone-number': 'phone', 'email': 'email',
}
US_STATES = dict(item.split(' ', 1) for item in 'AL Alabama|AK Alaska|AZ Arizona|AR Arkansas|CA California|CO Colorado|CT Connecticut|DE Delaware|DC District of Columbia|FL Florida|GA Georgia|HI Hawaii|ID Idaho|IL Illinois|IN Indiana|IA Iowa|KS Kansas|KY Kentucky|LA Louisiana|ME Maine|MD Maryland|MA Massachusetts|MI Michigan|MN Minnesota|MS Mississippi|MO Missouri|MT Montana|NE Nebraska|NV Nevada|NH New Hampshire|NJ New Jersey|NM New Mexico|NY New York|NC North Carolina|ND North Dakota|OH Ohio|OK Oklahoma|OR Oregon|PA Pennsylvania|RI Rhode Island|SC South Carolina|SD South Dakota|TN Tennessee|TX Texas|UT Utah|VT Vermont|VA Virginia|WA Washington|WV West Virginia|WI Wisconsin|WY Wyoming'.split('|'))
OPTIONS = '[role=option]:visible,[data-automation-id=promptOption]:visible,[data-automation-id=promptLeafNode]:visible'


def field_answer(f, answer, step, profile, cfg, facts):
    key = f.name.removeprefix('formField-')
    disclosure = normalize(step) == 'voluntary disclosures'
    if f.type == 'boolean' and disclosure and f.required and any(
            normalize(f.label) == normalize(label) for label in cfg.workday_disclosure_consents):
        return standard('Yes', 'Explicit disclosure consent for this label.', 'profile consent')
    if human_only(f):
        return Answer(reason='Personal acknowledgement required.')
    if f.survey:
        choices = [o.value for o in f.options if normalize(o.label).strip(' .') in DECLINE_OPTIONS]
        if len(choices) == 1:
            return standard(choices[0], 'Decline self-identification.', 'profile.eeo_policy')
        if f.type == 'boolean' and normalize(f.label) in DECLINE_OPTIONS:
            return standard('Yes', 'Decline self-identification.', 'profile.eeo_policy')
        return Answer()
    if normalize(step) == 'my information':
        location = profile.get('location')
        state = profile.get('state') or (location.get('state') if isinstance(location, dict) else '') or ''
        if key in ('countryRegion', 'addressSection_countryRegion') and state:
            name = US_STATES.get(state.upper(), state)
            return standard(_choice(f, name) or name, 'State from profile location.', 'profile.location.state')
        if key == 'candidateIsPreviousWorker' and f.options:
            employer = normalize(profile.get('_employer') or '')
            previous = [normalize(e) for e in cfg.previous_employers]
            worked = bool(employer) and any(p and (p in employer or employer in p) for p in previous)
            pick = [o.value for o in f.options if normalize(o.label) == ('yes' if worked else 'no')]
            if employer and len(pick) == 1:
                return standard(pick[0], 'Previous employers listed in profile.', 'profile.previous_employers')
    if answer.value is not None or answer.source == 'standard answer':
        return answer
    if normalize(step) == 'my information' and key in PROFILE_IDS:
        value = profile.get(PROFILE_IDS[key])
        if value:
            return standard(_choice(f, value), 'Workday profile field.', 'profile.' + PROFILE_IDS[key])
    if normalize(step) == 'my experience' and f.required:
        prop = {'job title': ('experience', 'title'), 'company': ('experience', 'company'),
                'school or university': ('education', 'school'), 'school': ('education', 'school'),
                'degree': ('education', 'degree'), 'field of study': ('education', 'discipline')}.get(normalize(f.label))
        if prop:
            records = [r for r in facts if r['key'].startswith(prop[0] + '.')]
            groups = {r['key'].split('.')[1] for r in records}
            matched = [r for r in records if r['key'].split('.')[2:] == [prop[1]]]
            if len(groups) == len(matched) == 1 and isinstance(matched[0]['value'], str):
                return Answer(value=_choice(f, matched[0]['value']), source='profile fact', evidence=matched,
                              reason='Unique imported record.', needs_review=False)
    return answer


POPUP = '[data-behavior-click-outside-close]:visible'


def close_popups(page):
    """Close Workday prompt popovers left open; they intercept clicks on the next control."""
    for _ in range(3):
        if not page.locator(POPUP).count():
            return
        page.keyboard.press('Escape')
        page.wait_for_timeout(200)
    if page.locator(POPUP).count():
        # Click outside closes "click-outside" popovers; the step heading is inert.
        heading = page.locator('h2:visible,h3:visible').first
        if heading.count():
            heading.click(position={'x': 2, 'y': 2})
            page.wait_for_timeout(200)


def choose_prompt(page, control, field, answer_for):
    box = control.locator('input:visible').first
    target = box if box.count() else control.first
    # Some prompts only load matches after typing. Obtain the candidate's search term
    # using the same policies, then resolve it again against the actually offered choices.
    hint = answer_for(field.model_copy(update={'type':'text'})).value
    # Keep a prefilled choice (e.g. Country, phone code) unless policy asks for a different value.
    current = observed(control.first, field)
    if current and current not in ('Select One',) and (not hint or normalize(hint) in normalize(current)):
        return Answer(value=current, source='prefilled', reason='Workday prefilled this choice.', needs_review=False)
    close_popups(page)
    target.click()
    if hint and target.evaluate("e=>e.tagName === 'INPUT' && !e.readOnly"):
        target.fill(hint)
    options = page.locator(OPTIONS)
    try:
        options.first.wait_for(timeout=2200)
    except PlaywrightTimeout:
        pass
    # Selected values elsewhere (e.g. the phone-code pill) are also promptOption nodes; skip them.
    offered = options.evaluate_all(
        "els=>els.map((e,i)=>[i,e.innerText.trim(),!!e.closest('[data-automation-id=selectedItem]')]).filter(x=>!x[2])")
    labels = [label for _, label in ((i, l) for i, l, _ in offered)]
    field.options = [Option(value=s, label=s) for s in labels if s]
    answer = answer_for(field)
    if answer.value and labels.count(answer.value) == 1:
        options.nth(offered[labels.index(answer.value)][0]).click()
    else:
        close_popups(page)
        if hint and target.evaluate("e=>e.tagName === 'INPUT' && !e.readOnly"):
            target.fill('')
    return answer


def observed(control, f):
    if not control.count():
        return None
    if f.raw_type == 'radio':
        for index, item in enumerate(control.all()):
            if item.is_checked():
                return str(index)
        return None
    if f.raw_type == 'checkbox':
        return 'Yes' if control.is_checked() else None
    if f.raw_type == 'file':
        return control.evaluate(r"""e=>e.files?.[0]?.name || (e.closest('[data-automation-id^="formField-"]') ||
            e.parentElement).innerText.match(/dry-run-[\w-]+\.pdf/i)?.[0] || ''""")
    if f.raw_type == 'prompt':
        return control.evaluate("""e=>{
            const box=e.closest('[data-automation-id^="formField-"]') || e;
            const labels=box.querySelectorAll('[data-automation-id=selectedItem]');
            return [...labels].map(n=>(n.querySelector('[data-automation-id=promptOption]')||n).textContent.trim()).join(', ')
              || box.querySelector('[data-automation-id=promptSelectionLabel]')?.textContent.trim()
              || (e.tagName==='BUTTON'?e.innerText.trim():'');
        }""")
    if f.type == 'multi_select':
        return control.evaluate('e=>Array.from(e.selectedOptions,o=>o.value)')
    if f.type != 'unsupported':
        return control.input_value()
    return None


def write_control(control, field, answer, paths):
    value = answer.value
    if not value or control.first.is_disabled() or control.first.get_attribute('readonly') is not None:
        return
    if field.file_upload and value in paths:
        control.set_input_files(paths[value])
    elif field.raw_type == 'radio':
        control.nth(int(value)).check()
    elif field.type == 'boolean':
        control.set_checked(value == 'Yes')
    elif field.raw_type == 'select':
        control.select_option(value)
    elif field.type not in ('unsupported','file'):
        control.fill(value)
        control.blur()


def fill_step(page, form, step, store, scope, card, profile, cfg, facts, folder, placeholders):
    job = card['job']
    profile = dict(profile, _employer=job.get('company') or '')
    seen, written, letters = {}, {}, {}
    survey = normalize(step).startswith(('voluntary disclosure', 'self identify', 'self-identif', 'self identif'))
    for attempt in range(5):
        batch = [FormField(**data, section=step, survey=survey) for data in page.evaluate(SCAN)]
        current_ids = {f.id for f in batch}
        for key in set(written) - current_ids:
            written.pop(key)
            seen.pop(key, None)
            letters.pop(key, None)
        if attempt and all(seen.get(f.id) == f for f in batch):
            break
        dynamic = form.model_copy(update={'fields':batch})
        documents = {'resume':'Dry-run placeholder PDF'} if placeholders else {}
        answers, _ = draft_answers(store, scope, dynamic, job, profile, documents, cfg, facts)
        for f in batch:
            if placeholders and f.file_upload and not human_only(f) and not writable_letter(f) and re.search(
                    r'resume|résumé|\bcv\b', f.label + ' ' + f.name, re.I):
                answers[f.id] = standard('resume', 'Dry-run placeholder PDF.', 'document')
            if writable_letter(f):
                learned = f.model_copy(update={'id':step + '/' + f.id})
                letters[f.id] = learned.model_dump()
                if learned in form.fields and learned.id in card['answers']:
                    answers[f.id] = Answer.model_validate(card['answers'][learned.id])
        draft = Draft(answers=answers, **coverage(batch, set()))
        directory = folder / str(attempt)
        directory.mkdir()
        draft, paths, hashes = dry_run_attachments(dynamic, draft, directory, placeholders)
        for f in batch:
            control = page.locator(_attr('data-career-field', f.id))
            if seen.get(f.id) == f:
                continue
            seen[f.id] = f.model_copy(deep=True)
            answer = field_answer(f, draft.answers[f.id], step, profile, cfg, facts)
            if f.raw_type == 'prompt' and control.count() and not control.first.is_disabled():
                def resolve(field):
                    current = dynamic.model_copy(update={'fields':[field]})
                    supplied, _ = draft_answers(store, scope, current, job, profile, documents, cfg, facts)
                    return field_answer(field, supplied[field.id], step, profile, cfg, facts)
                answer = choose_prompt(page, control, f, resolve)
            elif control.count():
                close_popups(page)
                write_control(control, f, answer, paths)
            expected = paths[answer.value].name if f.file_upload and answer.value in paths else answer.value
            written[f.id] = (f, answer, expected, hashes.get(answer.value) if f.file_upload else None)
        page.evaluate('new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))')
        page.locator('[aria-busy=true]:visible,[data-automation-id=applyFlowLoadingPage]:visible').first.wait_for(state='hidden')
    else:
        raise ValueError('Workday fields kept changing on this step.')
    rows, gaps = [], []
    for f, answer, expected, digest in written.values():
        control = page.locator(_attr('data-career-field', f.id))
        value = observed(control, f)
        matches = value == expected or f.type == 'boolean' and expected == 'No' and value is None
        if not expected and isinstance(value, str) and value.strip() and value.strip() != 'Select One':
            expected, matches = value, True  # Workday prefilled this control (e.g. Country); keep it.
        status = 'filled' if expected and matches else 'blank'
        if expected and not matches or f.required and not expected:
            status = 'mismatch' if expected else 'blank-required'
            gaps.append(f)
        labels = {o.value:o.label for o in f.options}
        display = [labels.get(v,v) for v in value] if isinstance(value,list) else labels.get(value,value)
        row = dict(id=f.id, label=f.label, value=display, status=status, step=step, source=answer.source, evidence=answer.evidence)
        if digest and matches:
            row['sha256'] = digest
        rows.append(row)
    return rows, gaps, list(letters.values())
