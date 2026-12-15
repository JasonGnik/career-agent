"""Replay the nine captured ATS forms with a synthetic interview. Never load real profile data."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from career_agent.applications import _resume
from career_agent.ats_drafting import FORM_SOURCE, draft_evidence, draft_form
from career_agent.ats_forms import normalize_form
from career_agent.ats_locations import posting_country
from career_agent.ats_schema import parse_posting, required_groups
from career_agent.deck_answers import deck_evidence, draft_answers, load_profile, refresh_profile_answers
from career_agent.deck_choices import needs_confirmation
from career_agent.deck_writing import letter_pdf
from career_agent.interview_intake import Turn, interview
from career_agent.profile_facts import import_document, profile_facts
from career_agent.profile_projection import project_application
from career_agent.store import Store


def captured_forms():
    fixtures = Path(__file__).resolve().parents[1] / 'backend' / 'tests' / 'fixtures' / 'ats'
    for site in ('greenhouse', 'lever', 'ashby'):
        for path in sorted((fixtures / site).glob('*.json')):
            raw = json.loads(path.read_text())
            meta = raw['meta']
            posting = parse_posting(meta.get('apply_url') or meta['absolute_url'], board=meta['board'])
            yield normalize_form(posting, raw.get('payload', raw.get('posting')),
                                 raw.get('apply_form_html', raw.get('apply_form_fields')))


SCOPE = 'synthetic-test'
BASE = [
    'My name is Casey Example. Email casey@example.test. Phone 312 555 0123. I live in Chicago. '
    'Experience I build tools for small teams. Current company Example Labs.',
    'I want QA engineer roles. Locations Chicago and Austin. Work modes hybrid. I have five years of experience and need at least $90k.',
    'I can travel up to 25%, but prefer 10%. Extra years two. Levels Associate. Employment types Full time. Highest degree Bachelor.',
    'I am a US citizen. I do not need sponsorship. No clearance. Willing to get clearance yes.',
    'Start date 2028-01-15. Notice period two weeks. Willing to relocate yes. No non-compete. 100 jobs a week.',
]
EXTRA = [
    'I live in Chicago, Illinois, United States. Current title QA Engineer. '
    'LinkedIn https://linkedin.com/in/synthetic-example. I decline all voluntary disclosures.',
    'I worked as a tester at Sample Workshop from June 2019 to May 2021. '
    'I earned a BS in Computer Science from Example College in May 2019.',
]
# Replies for this opening only. Prefixes identify the displayed prompt, never an opaque control ID.
REPLIES = {
    'airbnb': {
        'Why have you': 'I want to build better accessibility checks for travelers comparing listings.',
        'What city': 'Chicago. I cannot commute to Barcelona twice a week at my own expense.',
        'How many years': 'Less than 6 years',
        'Are you fluent': 'No',
        'Are you legally': 'No, I am not currently legally authorized to work in the country where the job is located.',
        'Will you now': 'Yes, I will require immigration sponsorship now to legally work in the country where the job is located.',
        'Are you currently or': 'No',
    },
    'reddit': {
        'How did': 'A job search tool',
        'The person': 'No',
        'Are you currently': 'No',
        'Do you now': 'Yes',
    },
    'stripe': {
        'Please select the country or': 'US',
        'If this role': 'No, I intend to work from an office location.',
        'Have you ever': 'No',
    },
    'spotify': {
        'Have you ever': 'No',
        'Have you owned': 'No',
        'Tell us about': 'I have not led a product initiative with those goals. My work focused on test automation.',
    },
    'Ashby': {
        'Which country': 'Spain',
        'Will you now': 'Yes',
        'Describe the best': 'My best colleague wrote regression tests teammates could read. Another top engineer focused on speed but needed to explain the tests.',
        'What is something': 'I wrote a replay tool that reproduces timing failures from sanitized event logs. It helped customers report problems without sharing private data.',
    },
    'notion': {'We work': 'No'},
    'openai': {'Are you able': 'No'},
}


def score(store, forms, stage, *, attach=False, seed=False, details=False):
    facts = profile_facts(store, SCOPE)
    profile = project_application(facts)
    resume = _resume(store, SCOPE) if attach else None
    files = {}
    if attach:
        assert resume['original_available']
        files['resume'] = resume['original_file']['storage_key']
    evidence = draft_evidence(facts, profile, resume_id=resume['source_id'] if resume else None)
    ready = total = 0
    for index, form in enumerate(forms):
        job = dict(company=form.board, country=posting_country(form))
        draft = draft_form(form, profile, files, job=job, fact_evidence=evidence)
        if seed:
            store.put(SCOPE, 'apply_card', f'finder-{index}', dict(
                finder_id=index, status='needs_you', job=job, form=form.model_dump(),
                answers=draft.model_dump()['answers']))
        for group in required_groups(form.fields):
            total += 1
            if any(draft.answers[k].value and not draft.answers[k].needs_review for k in group):
                ready += 1
            elif details:
                key = next(iter(group))
                field = next(f for f in form.fields if f.id == key)
                print(form.board, field.label[:90] or key, '•', draft.answers[key].reason)
    print(stage, f'{ready}/{total}')
    return ready


def check_deck(store, forms):
    profile, files, config = load_profile(store, SCOPE)
    evidence = deck_evidence(profile_facts(store, SCOPE), profile, store, SCOPE)
    matched = ready = 0
    assert Path(files["resume"]).is_file()
    for index, form in enumerate(forms):
        card = store.get(SCOPE, 'apply_card', f'finder-{index}')
        job = dict(**card['job'], ats=form.ats, title=form.title, url=form.apply_url, location=', '.join(form.locations))
        draft = draft_form(form, profile, {}, job=job, fact_evidence=evidence)
        fresh, _ = draft_answers(store, SCOPE, form, job, profile, files, config)
        fields = {field.id: field for field in form.fields}
        for group in required_groups(form.fields):
            if any(fresh[k].value and not fresh[k].needs_review and
                   not needs_confirmation(fields[k], fresh[k].model_dump()) for k in group):
                ready += 1
        refresh_profile_answers(form, job, card['answers'], lambda: (profile, config, evidence))
        for field in form.fields:
            answer = draft.answers[field.id]
            if field.label == 'Gender' and field.required:
                assert needs_confirmation(field, fresh[field.id].model_dump())
            if answer.source.startswith(FORM_SOURCE):
                assert fresh[field.id].value == card['answers'][field.id]['value'] == answer.value
                matched += 1
    print('Fresh card groups without a confirmation or review flag', ready)
    print('Matching replies on new and refreshed review cards', matched)
    return matched


def replay(store):
    forms = list(captured_forms())
    for stage, replies in [('PR 115 facts', BASE), ('Expanded interview', EXTRA)]:
        for reply in replies:
            state = interview(store, SCOPE, Turn(text=reply))
        assert not state['missing'] and not state['issues'], (state['missing'], state['issues'])
        interview(store, SCOPE, Turn(confirm=True))
        score(store, forms, stage)
    pdf = letter_pdf('Casey Example\nQA Engineer\nExperience\nI build tools for small teams.')
    import_document(store, SCOPE, pdf, 'example.pdf', 'resume')
    score(store, forms, 'With uploaded PDF', attach=True, seed=True)
    state = interview(store, SCOPE)
    count = 0
    for board, questions in REPLIES.items():
        for prompt, reply in questions.items():
            matches = [key for key in state['optional'] if key.startswith('form_')
                       and state['fields'][key]['group'].startswith(f'For {board} · ')
                       and state['fields'][key]['label'].startswith(prompt)]
            if len(matches) != 1:
                print('Unavailable prompt', board, prompt)
                continue
            key = matches[0]
            state = interview(store, SCOPE, Turn(text=reply, focus=key))
            if state['values'].get(key) != reply:
                print('Unrecognized reply', board, prompt)
            else:
                count += 1
    interview(store, SCOPE, Turn(confirm=True))
    score(store, forms, f'With {count} job-specific replies, no PDF attached')
    ready = score(store, forms, 'Job-specific replies and PDF', attach=True, details=True)
    assert check_deck(store, forms) == count == sum(map(len, REPLIES.values()))
    return ready


if __name__ == '__main__':
    os.environ.update(CAREER_CONFIG_ENV_ONLY='1', CAREER_ALLOW_LIVE='0', CAREER_ISOLATED_PROFILE='1')
    with TemporaryDirectory() as directory:
        replay(Store(Path(directory)))
