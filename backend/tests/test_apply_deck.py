import hashlib
import json
from datetime import date
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from career_agent.api import create_app, LOCAL_SCOPE
from career_agent.applications import save_application_profile
from career_agent.apply_deck import decide, enqueue_prep, execute_deck, deck
from career_agent.ats_drafting import Answer, Draft
from career_agent.ats_schema import ApplicationForm, FormField, Option, parse_posting
from career_agent.deck_answers import (ApplyProfile, answer_memory, draft_answers, label_key, load_profile, memory_key, model_question,
                                       refresh_profile_answers, remember_answer, resolve_follow_ups)
from career_agent.deck_browser import fill_approved
from career_agent.deck_offline import fixture_schema, fixture_with_letter, local_form, offline_services, seed
from career_agent.deck_writing import letter_pdf, write_materials
from career_agent.finder.backlog import Backlog
from career_agent.finder.employer_url import destination
from career_agent.store import Store, now
from career_agent.worker import tick

SCOPE = LOCAL_SCOPE
URL = 'https://job-boards.greenhouse.io/example/jobs/1'


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / 'deck-offline')
    Backlog(s, SCOPE)
    seed(s, SCOPE)
    return s


def field(label, kind='text', **kwargs):
    return FormField(id=label, name=label, label=label, type=kind, raw_type=kind,
                     required=kwargs.pop('required', True), **kwargs)


@pytest.mark.parametrize('url,ats', [(URL,'greenhouse'), ('https://jobs.lever.co/demo/id','lever'),
    ('https://jobs.ashbyhq.com/demo/00000000-0000-0000-0000-000000000001','ashby'),
    ('https://demo.wd1.myworkdayjobs.com/jobs','workday'), ('https://demo.icims.com/jobs','icims'),
    ('https://jobs.smartrecruiters.com/demo','smartrecruiters'), ('https://example.org/jobs','other')])
def test_resolve_only_one_request(url, ats):
    calls = []
    def handle(request):
        calls.append((request.method, str(request.url)))
        return httpx.Response(307, headers={'location': url + '?utm_source=f&job=12'})
    assert destination('https://freehire.me/jobs/demo', transport=httpx.MockTransport(handle)) == {
        'employer_url': url + '?job=12', 'ats': ats}
    assert calls == [('GET','https://freehire.me/api/v1/go/demo')]


def test_profile_policies(store):
    root = store.app_path.parent
    pdf = root / 'base.pdf'
    pdf.write_bytes(letter_pdf('Sample'))
    (root / 'apply-profile.json').write_text(json.dumps(dict(first_name='Example', location=None, linkedin_url=None,
        work_authorized_us=True, needs_sponsorship=False, start_date_offset_days=14, resume_pdf=str(pdf))))
    profile, files, cfg = load_profile(store, SCOPE, date(2026, 12, 20))
    options = [dict(value='decline',label='Prefer not to say'),dict(value='other',label='Other')]
    fields = [field('Are you legally authorized to work in the US?'),
              field('Will you now or in the future require sponsorship for employment visa status?'),
              field('Desired salary'),field('Start date','date'),field('Gender', 'single_select', options=options, survey=True),
              field('Ethnicity','single_select', options=options, survey=True, required=False),
              field('I agree to the terms','boolean'),field('City'), field('Resume','file', file_upload=True)]
    form = fixture_schema(parse_posting(URL)).model_copy(update={'fields': fields, 'locations':['United States']})
    job = dict(company='Example Studio', salary='USD 90000–120000 year')
    answers, _ = draft_answers(store, SCOPE, form, job, profile, files, cfg)
    assert [a.value for a in answers.values()] == ['Yes','No','105000','2027-01-03','decline',None,None,None,'resume']
    assert 'advertised' in answers['Desired salary'].reason
    job['salary'] = None
    answers, _ = draft_answers(store, SCOPE, form, job, profile, files, cfg)
    assert answers['Desired salary'].value is None and answers['Desired salary'].needs_review


def test_conditional_visa_details_require_saved_citizenship_in_the_posting_country(store):
    path = store.app_path.parent / 'apply-profile.json'
    prompt = field('Please provide visa status and expiration if applicable.', required=False)
    citizenship = field('Are you a US citizen?', 'boolean')
    sponsorship = field('Will you now or in the future require sponsorship for employment visa status '
                        '(e.g. H-1B visa status)? If yes, please explain.')
    fields = [citizenship, sponsorship, prompt]
    form = fixture_schema(parse_posting(URL)).model_copy(update={'fields': fields, 'locations': ['United States']})
    job = dict(company='Example Studio', title='Engineer', url=URL)

    profile, files, cfg = load_profile(store, SCOPE)
    answers, _ = draft_answers(store, SCOPE, form, job, profile, files, cfg)
    assert answers[citizenship.id].value is None
    assert answers[prompt.id].value is None

    stored = {f.id: Answer().model_dump() for f in fields}
    stored[citizenship.id] = Answer(value='Yes', needs_review=False, source='standard answer').model_dump()
    refresh_profile_answers(form, job, stored, lambda: None)
    assert stored[citizenship.id]['value'] is None

    path.write_text(json.dumps(dict(needs_sponsorship=False, standard_answers=[dict(match=['^are you a us citizen$'], answer='Yes')])))
    profile, files, cfg = load_profile(store, SCOPE)
    answers, _ = draft_answers(store, SCOPE, form, job, profile, files, cfg)
    assert answers[citizenship.id].value == 'Yes'
    assert answers[prompt.id].value == 'Not applicable'
    assert not answers[prompt.id].needs_review

    stored = {key: answer.model_dump() for key, answer in answers.items()}
    refresh_profile_answers(form, job, stored, lambda: (profile, cfg, {}))
    assert stored[prompt.id]['value'] == 'Not applicable'

    for question, value in ((citizenship, 'No'), (sponsorship, 'Yes, I need a visa transfer.')):
        edited = {**stored, question.id: Answer(value=value, source='job_answer', needs_review=False).model_dump()}
        resolve_follow_ups(form, edited, job=job, cfg=cfg)
        assert edited[prompt.id]['value'] is None
        assert edited[question.id]['value'] == value

    with_description = prompt.model_copy(update={'description': 'Provide all countries and expiration dates.'})
    refresh_profile_answers(form.model_copy(update={'fields': [citizenship, sponsorship, with_description]}), job, stored,
                            lambda: (profile, cfg, {}))
    assert stored[prompt.id]['value'] is None

    select = sponsorship.model_copy(update={'type': 'single_select', 'options': [Option(value='No', label='No')]})
    conditional = {select.id: Answer(value='No', needs_review=False).model_dump(),
                   with_description.id: Answer().model_dump()}
    foreign = form.model_copy(update={'locations': ['Canada'], 'fields': [select, with_description]})
    resolve_follow_ups(foreign, conditional, job=job)
    assert conditional[with_description.id]['value'] is None

    assert memory_key(prompt, job['company'], URL)
    saved = {**stored, prompt.id: Answer(value='H-1B, expires in 2027', source='answer memory',
                                         needs_review=False).model_dump()}
    resolve_follow_ups(form, saved, job=job, cfg=cfg)
    assert saved[prompt.id]['value'] == 'H-1B, expires in 2027'

    refresh_profile_answers(form, job, stored, lambda: (profile, cfg, {}))
    assert stored[prompt.id]['value'] == 'Not applicable'
    foreign = form.model_copy(update={'locations': ['Canada']})
    refresh_profile_answers(foreign, job, stored, lambda: (profile, cfg, {}))
    assert stored[prompt.id]['value'] is None


def test_post_graduation_experience_range_stays_visible_for_review(store):
    (store.app_path.parent / 'apply-profile.json').write_text(json.dumps(dict(standard_answers=[
        dict(match=['^how many years of (?:professional |relevant |work )?experience do you have\\??$'], answer='2'),
    ])))
    profile, files, cfg = load_profile(store, SCOPE)
    options = [Option(value='early', label='1–3 years'), Option(value='mid', label='3-5 years')]
    question = field('How many years of industry experience do you have?', 'single_select',
                     options=options, description="<p>Exclude internships or personal projects. Include jobs you've held after graduating university.</p>")
    form = fixture_schema(parse_posting(URL)).model_copy(update={'fields': [question]})
    job = dict(company='Example Studio', title='Engineer', url=URL)

    drafted, _ = draft_answers(store, SCOPE, form, job, profile, files, cfg)
    assert drafted[question.id].value == 'early' and drafted[question.id].needs_review
    stored = {question.id: Answer().model_dump()}
    refresh_profile_answers(form, job, stored, lambda: (profile, cfg, {}))
    assert stored[question.id] == drafted[question.id].model_dump()

    for changed in (
        question.model_copy(update={'description': 'Include fintech industry experience only.'}),
        question.model_copy(update={'options': options + [Option(value='overlap', label='2–4 years')]}),
    ):
        other_form = form.model_copy(update={'fields': [changed]})
        answers, _ = draft_answers(store, SCOPE, other_form, job, profile, files, cfg)
        assert answers[changed.id].value is None

    cfg.standard_answers[0].answer = '8'
    overlap = question.model_copy(update={'options': [
        Option(value='mid', label='5-8 years'), Option(value='senior', label='8-10+ years'),
    ]})
    answers, _ = draft_answers(store, SCOPE, form.model_copy(update={'fields': [overlap]}), job, profile, files, cfg)
    assert answers[overlap.id].value is None


@pytest.mark.parametrize('confirm_with_edit', [False, True])
@pytest.mark.parametrize('live', [False, True])
def test_approval_accepts_reviewed_experience_range(store, monkeypatch, simulate_submit, confirm_with_edit, live):
    simulate_submit(live)
    question = field('How many years of industry experience do you have?', 'single_select',
                     options=[Option(value='early', label='1–3 years'), Option(value='mid', label='3–5 years')],
                     description="<p>Exclude internships or personal projects. Include jobs you've held after graduating university.</p>")
    store_axon_card(store, [question])
    stored = store.get(SCOPE, 'apply_card', 'finder-1')
    store.put(SCOPE, 'apply_card', 'finder-1', {**stored, 'offline': False})
    (store.app_path.parent / 'apply-profile.json').write_text(json.dumps(dict(standard_answers=[
        dict(match=['how many years of experience do you have'], answer='2'),
    ])))
    client = TestClient(create_app(store.app_path.parent))
    card = client.get('/apply-deck/1/detail').json()
    assert card['review_question_ids'] == [question.id]
    payload = dict(action='accept', version=card['version'], live=live)
    assert not card['missing']
    payload.update(reviewed_answers={question.id: 'early'}, reviewed_snapshot=card['review_snapshot'])
    if confirm_with_edit:
        payload['edits'] = {question.id: 'mid'}
    assert client.post('/apply-deck/1/decision', json=payload).json() == {'status': 'filling'}
    assert store.get(SCOPE, 'apply_card', 'finder-1')['authorized_submit'] == live


def test_resuming_workday_accepts_reviewed_experience_range(store, monkeypatch, simulate_submit):
    simulate_submit()
    question = field('How many years of industry experience do you have?', 'single_select',
                     options=[Option(value='early', label='1–3 years')])
    _, form = store_axon_card(store, [question])
    stored = store.get(SCOPE, 'apply_card', 'finder-1')
    stored.update(status='awaiting_answer', offline=False, authorized_submit=True,
                  form=form.model_copy(update={'ats': 'workday'}).model_dump())
    stored['answers'][question.id] = Answer(value='early', source='profile.experience_years', needs_review=True).model_dump()
    store.put(SCOPE, 'apply_card', 'finder-1', stored)
    payload = dict(action='save', version=stored['version'], live=True)
    client = TestClient(create_app(store.app_path.parent))
    card = client.get('/apply-deck/1/detail').json()
    payload.update(reviewed_answers={question.id: 'early'}, reviewed_snapshot=card['review_snapshot'])
    assert client.post('/apply-deck/1/decision', json=payload).json() == {'status': 'filling'}


@pytest.mark.parametrize('legacy', [False, True])
def test_confirmed_enrollment_answer_reuses_equivalent_degree_program_question(store, legacy):
    description = "<p>Like a Bachelor's, Master's, or PhD program</p>"
    original = field('Are you currently enrolled in full-time education program?', 'boolean', description=description)
    equivalent = field('Are you currently enrolled in Full time\xa0 Education?', 'boolean',
                       description=description.replace('</p>', '.</p>'))
    part_time = field('Are you currently enrolled in part-time education?', 'boolean', description=description)
    other_context = equivalent.model_copy(update={'id': 'different', 'description': 'Select Yes only if you study abroad.'})
    alpha = dict(company='Example Studio', title='Engineer', url=URL)
    beta = dict(company='Example Two', title='Engineer', url=URL.replace('/1', '/2'))
    form = fixture_schema(parse_posting(URL)).model_copy(update={'fields': [equivalent, part_time, other_context]})
    answers, _ = draft_answers(store, SCOPE, form, beta, {}, {}, ApplyProfile())
    assert all(a.value is None for a in answers.values())

    if legacy:
        old_form = form.model_copy(update={'fields': [original]})
        store.put(SCOPE, 'apply_card', 'finder-1', dict(job=alpha, form=old_form.model_dump()))
        old_key = label_key(f"example studio\n{URL}\nare you currently enrolled in full-time education program\n"
                            "like a bachelor's, master's, or phd program")
        store.put(SCOPE, 'apply_answer', old_key, dict(question=original.label, answer='No', finder_id=1, approved_at=now()))
    else:
        with store.db() as db:
            remember_answer(db, SCOPE, original, alpha, 'No', finder_id=1, stamp=now())
    answers, _ = draft_answers(store, SCOPE, form, beta, {}, {}, ApplyProfile())
    assert [a.value for a in answers.values()] == ['No', None, None]
    assert not answers[equivalent.id].needs_review


@pytest.mark.parametrize('sponsor', [False,True])
def test_short_eligibility_questions_follow_private_profile(store,sponsor):
    (store.app_path.parent / 'apply-profile.json').write_text(json.dumps(dict(
        work_authorized_us=not sponsor, needs_sponsorship=sponsor)))
    profile, files, cfg = load_profile(store,SCOPE)
    sponsors = ['Will you now or in the future require sponsorship?', 'Do you require sponsorship?',
                'Will you require visa sponsorship?', 'Will you need visa sponsorship now or in the future?']
    auth = ['Are you legally authorized to work in the US?', 'Are you currently authorised to work in the U.S.A.?',
            'Do you have the legal right to work in the United States?']
    options = [dict(value='1',label='Yes'),dict(value='0',label='No')]
    form = fixture_schema(parse_posting(URL)).model_copy(update={
        'fields':[field(label,'single_select',options=options) for label in sponsors+auth], 'locations':['Remote']})
    answers, _ = draft_answers(store,SCOPE,form,dict(company='Example',location='United States'),profile,files,cfg)
    assert [answers[k].value for k in sponsors] == [str(int(sponsor))]*len(sponsors)
    assert [answers[k].value for k in auth] == [str(int(not sponsor))]*len(auth)


def test_existing_greenhouse_card_only_lists_questions_that_need_a_candidate(store):
    root = store.app_path.parent
    (root / 'apply-profile.json').write_text(json.dumps(dict(
        location={'city': 'Chicago'}, work_authorized_us=True, needs_sponsorship=False,
        eeo={'hispanic_or_latino': 'Yes'},
        standard_answers=[dict(match=['travel'], answer='Up to 25%')], has_restrictive_agreement=False)))
    options = [dict(value='1', label='Yes'), dict(value='0', label='No')]
    first = field('First Name')
    resume = field('Resume/CV', 'file', file_upload=True, alternative_group='resume').model_copy(update={'id': 'resume'})
    paste = field('Resume/CV', 'textarea', alternative_group='resume')
    known = [
        field('What city do you currently reside in?'),
        field('Location (City)'),
        field('Are you legally authorized to work in the United States for any US employer?',
              'single_select', options=options),
        field('Will you now or in the future require sponsorship for employment in the United States?',
              'single_select', options=options),
        field('Are you Hispanic/Latino?'),
    ]
    unknown = [
        field('Why this company?', 'textarea'),
        field('Are you willing and able to travel up to 25%?', 'single_select', options=options),
        field('Do you have any contractual obligations, agreements, relationships, or commitments to another '
              'person or entity that would impact, impede or interfere with your ability to join Example Studio?',
              'single_select', options=options),
        field('Can you provide verification of both your identity and authorization to work in the United States, '
              'to the extent required by law?', 'single_select', options=options),
    ]
    form = fixture_schema(parse_posting(URL)).model_copy(update={
        'fields': [first, resume, paste, *known, *unknown], 'locations': ['Canada', 'United States']})
    job = dict(company='Example Studio', title='Engineer', location='Remote', ats='greenhouse', url=URL)
    answers = {f.id: Answer().model_dump() for f in form.fields}
    answers[first.id] = Answer(value='Alex', source='profile.first_name', needs_review=False).model_dump()
    answers[resume.id] = Answer(value='resume', source='document', needs_review=False).model_dump()
    answers[unknown[1].id] = Answer(source='standard answer', reason='Needs your answer: Travel is undecided.').model_dump()
    store.put(SCOPE, 'apply_card', 'finder-1', dict(finder_id=1, status='needs_you', version=1, job=job,
        form=form.model_dump(), answers=answers, files={'resume': str(root / 'sample.pdf')}, letter=''))

    with TestClient(create_app(root)) as client:
        card = client.get('/apply-deck/1/detail').json()
        assert set(card['review_question_ids']) >= {f.id for f in (unknown[0], *unknown[2:])}
        assert card['missing_labels'] == [[unknown[2].label], [unknown[3].label]]
        assert [card['answers'][f.id]['value'] for f in known] == ['Chicago', 'Chicago', '1', '0', 'Yes']
        assert card['answers'][unknown[1].id]['value'] == '1'
        assert card['answers'][unknown[3].id]['value'] is None
        assert not store.get(SCOPE, 'apply_card', 'finder-1')['answers'][known[0].id]['value']
        response = client.post('/apply-deck/1/decision', json=dict(action='save', version=1,
                                                                  edits={unknown[0].id: 'I like the product.'}))
        assert response.status_code == 200
        saved = client.get('/apply-deck/1/detail').json()
        assert set(saved['review_question_ids']) == set(card['review_question_ids']) - {unknown[0].id}
        assert [store.get(SCOPE, 'apply_card', 'finder-1')['answers'][f.id]['value'] for f in known] == [
            'Chicago', 'Chicago', '1', '0', 'Yes']

    profile, files, cfg = load_profile(store, SCOPE)
    drafted, _ = draft_answers(store, SCOPE, form, job, profile, files, cfg)
    assert [drafted[f.id].value for f in known] == ['Chicago', 'Chicago', '1', '0', 'Yes']
    assert drafted[unknown[1].id].value == '1'
    assert drafted[unknown[2].id].value is None
    assert drafted[unknown[3].id].needs_review and drafted[unknown[3].id].value is None

    travel = form.model_copy(update={'fields': [unknown[1]]})
    stored_travel = {unknown[1].id: Answer(reason='Candidate has not decided.').model_dump()}
    refresh_profile_answers(travel, job, stored_travel, lambda: (profile, cfg, {}))
    assert stored_travel[unknown[1].id]['value'] == '1'

    qualified_travel = unknown[1].model_copy(update={'options': [
        Option(value='yes', label='Yes, including overnight travel up to 50%'), Option(value='no', label='No'),
    ]})
    qualified = form.model_copy(update={'fields': [qualified_travel]})
    answers, _ = draft_answers(store, SCOPE, qualified, job, profile, files, cfg)
    assert answers[qualified_travel.id].value is None

    workday = form.model_copy(update={'ats': 'workday'})
    unchanged, _ = draft_answers(store, SCOPE, workday, job, profile, files, cfg)
    assert unchanged[known[3].id].value is None
    assert unchanged[unknown[1].id].value is None

    (root / 'apply-profile.json').write_text('{')
    with TestClient(create_app(root)) as client:
        card = client.get('/apply-deck/1/detail').json()
        assert card['review_question_ids'] == [f.id for f in unknown[2:]]
        assert client.post('/apply-deck/1/decision', json=dict(action='save', version=card['version'],
                                                               edits={unknown[1].id: '0'})).status_code == 200


def test_existing_country_selection_does_not_inherit_a_newly_drafted_jurisdiction(store):
    countries = [{'value': 'ca', 'label': 'Canada'}, {'value': 'us', 'label': 'United States'}]
    where = field('Which country do you intend to work from?', 'single_select', options=countries)
    followup = field('Are you authorized to work in the location(s) you selected in your previous response?')
    form = fixture_schema(parse_posting(URL)).model_copy(update={'fields': [where, followup]})
    job = {'company': 'Example Studio'}
    profile = dict(work_countries=['United States'], work_authorization={'United States': True, 'Canada': False})
    cfg = ApplyProfile()
    drafted, _ = draft_answers(store, SCOPE, form, job, profile, {}, cfg)
    assert drafted[followup.id].value == 'Yes'

    stored = {where.id: Answer(value='ca', source='job_answer').model_dump(), followup.id: Answer().model_dump()}
    refresh_profile_answers(form, job, stored, lambda: (profile, cfg, {}))
    assert stored[where.id]['value'] == 'ca' and stored[followup.id]['value'] is None


def test_existing_private_disclosure_is_reconciled_even_when_profile_is_unavailable():
    options = [dict(value='1', label='Yes'), dict(value='0', label='No'), dict(value='decline', label='Decline to state')]
    fields = [field('Hispanic or Latino', 'single_select', options=options, survey=True),
              field('Hispanic/Latino', 'single_select', options=options, survey=True, required=False),
              field('Are you Hispanic/Latino?', 'single_select', options=options, survey=True)]
    form = fixture_schema(parse_posting(URL)).model_copy(update={'fields': fields})
    stored = {f.id: Answer(value='1', source='profile.eeo.hispanic_or_latino', needs_review=False).model_dump()
              for f in fields}
    stored[fields[-1].id]['source'] = 'job_answer'
    refresh_profile_answers(form, {'company': 'Example Studio'}, stored, lambda: None)
    assert [a['value'] for a in stored.values()] == ['decline', None, '1']
    assert not stored[fields[1].id]['needs_review']


@pytest.mark.parametrize('required', [False, True])
def test_preparation_keeps_default_letter_and_defers_motivation_draft(store, monkeypatch, required):
    from career_agent.claim_checker import Step

    def unexpected_call(*_args, **_kwargs):
        pytest.fail('Apply preparation called a model')

    monkeypatch.setattr(Step, 'run', unexpected_call)
    with store.db() as db:
        db.execute("UPDATE finder_jobs SET posting=json_set(posting, '$.description', 'Develop reporting software.') WHERE id=1")
    enqueue_prep(store, SCOPE, 1)
    question = 'Why this company?'
    def schema(posting):
        form = fixture_with_letter(posting)
        form.fields.extend([field(question, 'textarea', required=required),
                            field('Anything else?', 'textarea', required=False),
                            field('Why did you leave your previous role?', 'textarea', required=False)])
        return form
    card = execute_deck(store, store.claim(), reader=schema)
    template = Path(__file__).parents[1] / 'letter-template.example.md'
    expected = template.read_text().strip().replace('{role}', 'Engineer').replace('{company}', 'Example Studio').replace('{name}', 'Example')
    assert card['status'] == ('needs_you' if required else 'ready') and card['cost_usd'] == 0
    expected = expected.replace('{why_team}', 'I’d welcome a conversation about Example Studio’s priorities for the team and where my experience could help.')
    assert card['letter'] == expected
    assert expected.startswith('Dear Example Studio hiring team,')
    assert expected.endswith('Best regards,\nExample')
    assert card['answers']['cover_letter']['value'] == 'cover_letter'
    answer = card['answers'][question]
    assert answer['value'] is None and answer['needs_review']
    assert card['answers']['Anything else?']['value'] is None
    assert card['answers']['Why did you leave your previous role?']['value'] is None


def test_model_drafts_are_checked_and_remain_in_review(store, monkeypatch, checked_writing_only):
    checked_writing_only(store)
    from contextlib import contextmanager
    from career_agent.apply_deck import draft_card_answers

    question = 'How many documents fit in a Tuesday?'
    unknown = 'Are you currently enrolled in a full-time education program?'
    unsupported = 'Describe a project with spacecraft.'
    resume_line = 'Coordinated thousands of records in a vendor testing project.'
    text = 'I would time one batch and use it to estimate the day’s capacity. I coordinated thousands of records in a vendor testing project.'

    def schema(posting):
        form = fixture_schema(posting)
        form.fields.extend([field(question), field(unknown, 'boolean'), field(unsupported, 'textarea')])
        return form

    with store.db() as db:
        db.execute("UPDATE profile_facts SET value=?, quote=? WHERE id='sample-tool'", (json.dumps(resume_line), resume_line))
        db.execute("UPDATE finder_jobs SET posting=json_set(posting, '$.description', 'Process vendor records.') WHERE id=1")
    enqueue_prep(store, SCOPE, 1)
    execute_deck(store, store.claim(), reader=schema)
    card = store.get(SCOPE, 'apply_card', 'finder-1')
    card['offline'] = False
    store.put(SCOPE, 'apply_card', card['id'], card)
    root = store.app_path.parent
    (root / 'letter-template.md').write_text('I like to work on concrete problems.')
    calls = []

    def call(step, context):
        calls.append(step.name)
        if step.name == 'draft_apply_answers':
            assert 'I like to work on concrete problems.' not in json.dumps(context)
            assert 'Process vendor records.' in context['posting']['description']
            assert set(context['questions']) == {question, unsupported}
            assert 'sample-tool' in {f['id'] for f in context['facts']}
            return {'responses': [
                {'field_id': question, 'answer': {'text': text, 'fact_ids': ['sample-tool']}},
                {'field_id': unsupported, 'answer': {'text': 'I designed a rocket. It reached orbit.', 'fact_ids': ['sample-tool']}},
            ]}
        if step.name == 'check_apply_card':
            return {'supported_indices': [0, 1]}
        if step.name == 'check_atomic_claims_batch':
            return {'units': [
                {'unit': 0, 'claims': [{'text': text.split('. ')[0] + '.', 'basis': 'opinion-transition'}]},
                {'unit': 1, 'claims': [
                    {'text': 'I coordinated thousands of records in a vendor testing project.', 'types': ['plain'],
                     'basis': 'candidate', 'fact_ids': ['sample-tool'], 'reason': 'The cited fact records this.', 'verdict': 'supported'},
                ]},
                {'unit': 2, 'claims': [
                    {'text': 'I designed a rocket.', 'types': ['plain'], 'basis': 'candidate',
                     'fact_ids': [], 'reason': 'The cited fact is about vendor testing.', 'verdict': 'unsupported'},
                ]},
                {'unit': 3, 'claims': [
                    {'text': 'It reached orbit.', 'types': ['plain'], 'basis': 'candidate',
                     'fact_ids': [], 'reason': 'The cited fact is about vendor testing.', 'verdict': 'unsupported'},
                ]},
            ]}
        return {'units': []}

    @contextmanager
    def grounded_run(*args, **kwargs):
        yield call

    monkeypatch.setattr('career_agent.apply_deck.readiness', lambda **_: {'ready': True})
    monkeypatch.setattr('career_agent.apply_deck.grounded_run', grounded_run)
    client = TestClient(create_app(root))
    assert client.post('/apply-deck/1/draft-answers').status_code == 200
    assert client.post('/apply-deck/1/draft-answers').status_code == 200
    reviewed, = deck(store, SCOPE)['cards']
    answer = reviewed['answers'][question]
    assert calls[:3] == ['draft_apply_answers', 'check_atomic_claims_batch', 'check_apply_card']
    assert calls.count('draft_apply_answers') == 1
    assert question in reviewed['review_question_ids']
    assert unknown in reviewed['review_question_ids'] and reviewed['missing_labels'] == [[unknown], [unsupported]]
    assert reviewed['answers'][unknown]['needs_review']
    assert answer['source'] == 'model draft' and answer['value'] == text
    assert reviewed['answers'][unsupported]['needs_review']
    assert [fact['id'] for fact in answer['evidence']] == ['sample-tool']
    assert answer['evidence'][0]['quote'] == resume_line
    # A transient failure during an upgrade must preserve the earlier answer and evidence.
    card = store.get(SCOPE, 'apply_card', 'finder-1')
    card['answer_draft_version'] -= 1
    store.put(SCOPE, 'apply_card', card['id'], card)

    def failed(*args, **kwargs):
        raise RuntimeError('Provider unavailable')

    monkeypatch.setattr('career_agent.apply_deck.write_materials', failed)
    assert draft_card_answers(store, SCOPE, 1)['draftable'] == 2
    refreshed = store.get(SCOPE, 'apply_card', card['id'])
    assert refreshed['answers'][question] == card['answers'][question]
    assert refreshed['citations'] == [c for c in card['citations'] if c['target'] != unsupported]
    assert not draft_card_answers(store, SCOPE, 1)['draftable']
    approved = decide(store, SCOPE, 1, action='accept', version=refreshed['version'], anyway=True)
    assert approved['status'] == 'filling'
    assert approved['answers'][question]['value'] == text


@pytest.mark.parametrize('required', [False, True])
def test_opening_card_drafts_prose_independently_of_review_flag(store, monkeypatch, required, checked_writing_only):
    checked_writing_only(store)
    from contextlib import contextmanager
    from career_agent.apply_deck import draft_card_answers

    question = 'Describe a specific AI-assisted workflow you built.'
    interest = 'What excites you most about this opportunity?'
    value = 'Which Example Studio value resonates most with you and why?'

    def schema(posting):
        form = fixture_schema(posting)
        form.fields.extend(field(q, 'textarea', required=required) for q in (question, interest, value))
        return form

    with store.db() as db:
        db.execute("UPDATE finder_jobs SET posting=json_set(posting, '$.description', 'Improve reporting software.') WHERE id=1")
    enqueue_prep(store, SCOPE, 1)
    execute_deck(store, store.claim(), reader=schema)
    card = store.get(SCOPE, 'apply_card', 'finder-1')
    card['offline'] = False
    card['answers'][question] = Answer(value='Dear hiring team', source='letter template').model_dump()
    for key in (interest, value):
        card['answers'][key]['needs_review'] = False
    store.put(SCOPE, 'apply_card', card['id'], card)

    @contextmanager
    def grounded_run(*args, **kwargs):
        yield None

    def write(call, job, facts, questions, **kwargs):
        assert set(kwargs['motivation_ids']) == {interest, value}
        return '', {f.id: Answer(source='model draft', value='Draft for ' + f.id) for f in questions}, [], []

    monkeypatch.setattr('career_agent.apply_deck.readiness', lambda **_: {'ready': True})
    monkeypatch.setattr('career_agent.apply_deck.grounded_run', grounded_run)
    monkeypatch.setattr('career_agent.apply_deck.write_materials', write)
    assert deck(store, SCOPE)['cards'][0]['draft_pending']
    draft_card_answers(store, SCOPE, 1)
    reviewed, = deck(store, SCOPE)['cards']
    for key in (question, interest, value):
        assert key in reviewed['review_question_ids']
        assert reviewed['answers'][key]['value'] == 'Draft for ' + key
    assert not reviewed.get('draft_pending')


def test_unanswered_optional_fields_do_not_hold_application_review(store):
    optional = field('Would you like to receive news and updates?', 'boolean', required=False)
    required = field('What dates did you attend this training program?', 'text')
    store_axon_card(store, [optional, required])
    card, = deck(store, SCOPE)['cards']
    assert card['review_question_ids'] == [required.id]
    assert card['answers'][optional.id]['value'] is None
    assert card['answers'][optional.id]['needs_review']
    assert card['missing'] == [[required.id]]
    accepted = decide(store, SCOPE, 1, action='accept', version=card['version'],
                      reviewed_answers={required.id: None}, reviewed_snapshot=card['review_snapshot'],
                      edits={required.id: 'March 2022'})
    assert accepted['status'] == 'filling' and not accepted['answers'][optional.id]['value']


def test_optional_prose_excludes_personal_and_conditional_questions():
    job = dict(company='Tracebit', description='Develop analytical software.')
    blank = Answer(needs_review=False).model_dump()
    for prompt in ('Why Tracebit?', 'Describe a time you disagreed with a team member.',
                   'Any questions or comments?', 'Have you tried our tools? What did you build?'):
        assert model_question(field(prompt, 'textarea', required=False), job, blank)
    for prompt in ('Link to code or a project you are proud of', 'If yes, describe your experience.',
                   'Describe your salary expectations', 'Describe your visa status',
                   'If you’re an AI tool, describe your favorite algorithm.'):
        assert not model_question(field(prompt, 'textarea', required=False), job, blank)


def test_writer_receives_form_order_and_dates_for_recent_projects():
    job = dict(company='Studio', title='Engineer', description='Develop analytical software.')
    prompts = [field('What did you build recently?', 'textarea'), field('How did you know it worked?', 'textarea')]
    facts = [dict(id=str(i), key=f'experience.role{i}.bullet', quote='Built analytical software.') for i in range(16)]
    facts.extend([dict(id='date', key='experience.role0.end', quote='April 2026'),
                  dict(id='other', key='experience.unrelated.end', quote='May 2020')])
    contexts = {}

    def call(step, context):
        contexts[step.name] = context
        return {'responses': []} if step.name == 'draft_apply_answers' else {'supported_indices': []}

    _, answers, _, _ = write_materials(call, job, facts, prompts, include_letter=False)
    assert not answers
    draft = contexts['draft_apply_answers']
    assert draft['field_order'] == [q.id for q in prompts]
    assert [f['id'] for f in draft['facts'] if f['key'].endswith('.end')] == ['date']


def test_omitted_prose_requires_checked_repair():
    question = field('Describe a workflow you built.', 'textarea')
    job = dict(company='Example Studio', title='Engineer', description='Improve reporting software.')
    text = 'I built a reporting tool. I tested it with vendors.'
    facts = [dict(id='tool', quote=text)]
    calls = []

    def call(step, context):
        calls.append(step.name)
        if step.name == 'draft_apply_answers':
            return {'responses': []}
        if step.name == 'check_apply_card':
            unit, = context['units']
            assert unit['question'] == question.label and not unit['text']
            return dict(supported_indices=[], repairs=[dict(index=0, reason='Omitted', text=text, fact_ids=['tool'])])
        if step.name == 'check_atomic_claims_batch':
            return {'units': [{'unit': u['unit'], 'claims': [
                dict(text=u['line'], types=['plain'], basis='candidate', fact_ids=['tool'],
                     reason='Exact match.', verdict='supported')]} for u in context['units']]}
        assert step.name == 'recheck_apply_card'
        return {'supported_indices': [0]}

    _, answers, _, _ = write_materials(call, job, facts, [question], include_letter=False)
    assert calls == ['draft_apply_answers', 'check_apply_card', 'check_atomic_claims_batch', 'recheck_apply_card']
    assert answers[question.id].value == text and answers[question.id].needs_review


def test_required_pronouns_use_only_an_employer_offered_decline(store):
    decline = field('Pronouns', description='<p>If you prefer not to answer or wish to self-identify privately, '
                    'please put "n/a".</p>')
    no_decline = field('Preferred Pronouns', 'single_select', options=[Option(value='they', label='They/Them')])
    optional = field('Optional pronouns', required=False, description=decline.description)
    required = field('Please enter your pronouns', description='<p>Provide your pronouns.</p>')
    form = fixture_schema(parse_posting(URL)).model_copy(update={'fields': [decline, no_decline, optional, required]})
    job = {'company': 'Example Studio', 'title': 'Engineer'}
    profile, files, cfg = load_profile(store, SCOPE)

    prepared, _ = draft_answers(store, SCOPE, form, job, profile, files, cfg)
    saved = {f.id: Answer().model_dump() for f in form.fields}
    refresh_profile_answers(form, job, saved, lambda: (profile, cfg, {}))

    assert prepared[decline.id].value == saved[decline.id]['value'] == 'n/a'
    assert not prepared[decline.id].needs_review and not saved[decline.id]['needs_review']
    for field_needing_input in (no_decline, optional, required):
        assert prepared[field_needing_input.id].value is None
        assert saved[field_needing_input.id]['value'] is None


def test_other_web_profile_uses_github_only_when_the_employer_accepts_it(store):
    github = 'https://github.com/example'
    accepted = field('Other web profile', 'url', required=False,
                     description='<p>Github, portfolio or other social profile you’d like to share?</p>')
    unrelated = field('Website or portfolio', 'url', required=False, description='<p>Provide your portfolio.</p>')
    form = fixture_schema(parse_posting(URL)).model_copy(update={'fields': [accepted, unrelated]})
    job = {'company': 'Example Studio', 'title': 'Engineer'}
    profile, files, cfg = load_profile(store, SCOPE)
    profile['github_url'] = github

    prepared, _ = draft_answers(store, SCOPE, form, job, profile, files, cfg)
    saved = {f.id: Answer().model_dump() for f in form.fields}
    refresh_profile_answers(form, job, saved, lambda: (profile, cfg, {}))

    assert prepared[accepted.id].value == saved[accepted.id]['value'] == github
    assert prepared[accepted.id].source == saved[accepted.id]['source'] == 'profile.github_url'
    assert prepared[unrelated.id].value is None and saved[unrelated.id]['value'] is None


def test_professional_site_choices_respect_scope_and_available_links(store):
    labels = ['Website or Portfolio URL', 'Website/Portfolio/Github etc:',
              'Professional Profile (LinkedIn, Github, Website, etc)', 'Website (Github, Portfolio, Etc.)']
    fields = [field(label, 'text', required=False, section='Links') for label in labels]
    portfolio = field('Portfolio', 'url', required=False)
    samples = field('Website or portfolio', 'url', required=False, description='Provide your portfolio.')
    employer = field('Employer website or portfolio', 'url', required=False)
    fields.extend([portfolio, samples, employer])
    form = fixture_schema(parse_posting(URL)).model_copy(update={'fields': fields})
    job = {'company': 'Example Studio', 'title': 'Engineer'}
    linkedin = 'https://www.linkedin.com/in/engineer'
    profile, files, cfg = load_profile(store, SCOPE)
    profile.update(website='', linkedin_url=linkedin, github_url='', portfolio_url='')
    saved = {f.id: Answer(source='draft unavailable').model_dump() for f in fields}
    refresh_profile_answers(form, job, saved, lambda: (profile, cfg, {}), ai=True)
    assert [saved[f.id]['value'] for f in fields] == [linkedin] * len(labels) + [None] * 3
    site = 'https://engineer.example.test'
    profile.update(website=site)
    drafts, _ = draft_answers(store, SCOPE, form, job, profile, files, cfg)
    assert all(drafts[f.id].value == site for f in fields[:len(labels)])


def test_other_follow_up_tracks_proposed_and_edited_answers():
    source = field('How did you hear about this job?', 'single_select', options=[
        Option(value='board', label='Job board'), Option(value='other', label='Other (please specify)')])
    follow_up = field('If other, please specify below', required=False)
    form = fixture_schema(parse_posting(URL)).model_copy(update={'fields': [source, follow_up]})

    answers = {source.id: Answer(value='board', needs_review=True).model_dump(),
               follow_up.id: Answer().model_dump()}
    resolve_follow_ups(form, answers)
    assert answers[follow_up.id]['value'] == 'Not applicable'
    answers[source.id]['needs_review'] = False
    resolve_follow_ups(form, answers)
    assert answers[follow_up.id]['value'] == 'Not applicable'
    assert not answers[follow_up.id]['needs_review']
    answers[source.id]['value'] = 'other'
    resolve_follow_ups(form, answers)
    assert answers[follow_up.id]['value'] is None
    answers[source.id]['value'] = 'no-longer-offered'
    resolve_follow_ups(form, answers)
    assert answers[follow_up.id]['value'] is None
    assert memory_key(follow_up, 'Example Studio', 'studio/1') is None
    answers[source.id]['value'] = 'board'
    for previous, dependent in [
        (source.model_copy(update={'survey': True}), follow_up),
        (source, follow_up.model_copy(update={'survey': True})),
        (source, follow_up.model_copy(update={'section': 'Another section'})),
    ]:
        resolve_follow_ups(form.model_copy(update={'fields': [previous, dependent]}), answers)
        assert answers[follow_up.id]['value'] is None


def test_export_control_follow_ups_use_employer_instructions_and_confirmed_choices():
    prefix = 'US Export Control laws 2026: '
    country = 'Iran, Cuba, North Korea or Syria'
    primary = field(prefix + f'Are you a citizen, national or permanent resident of {country}?', 'single_select',
                    options=[Option(value='1', label='Yes'), Option(value='2', label='No')])
    additional = field(prefix + 'Do you hold an ADDITIONAL citizenship, nationality, or permanent residency '
                       'of any other country that is NOT Iran, Cuba, Syria or North Korea?', 'single_select',
                       description='<p>If you answered <strong>No</strong> to above question(s), choose N/A here.</p>',
                       options=[Option(value='3', label='N/A'), Option(value='4', label='Yes'),
                                Option(value='5', label='No')])
    first = field(prefix + 'In which country did you obtain citizenship, nationality, or permanent residency first?',
                  'single_select',
                  description='<p>If you answered <strong>N/A</strong> or <strong>No</strong> to above question(s), '
                              'choose N/A here.</p>',
                  options=[Option(value='6', label='N/A'), Option(value='7', label=country)])
    form = fixture_schema(parse_posting(URL)).model_copy(update={'fields': [primary, additional, first]})
    answers = {f.id: Answer().model_dump() for f in form.fields}

    def values():
        resolve_follow_ups(form, answers)
        return [answers[f.id]['value'] for f in form.fields]

    assert values() == [None, None, None]
    answers[primary.id] = Answer(value='2', needs_review=True).model_dump()
    assert values() == ['2', None, None]
    answers[primary.id] = Answer(value='2', source='saved_answer', needs_review=False).model_dump()
    assert values() == ['2', None, None]
    answers[primary.id] = Answer(value='2', source='job_answer', needs_review=False).model_dump()
    assert values() == ['2', '3', '6']
    assert all(not answers[f.id]['needs_review'] for f in form.fields)
    assert memory_key(additional, 'Example Studio', 'studio/1') is None

    answers[primary.id]['value'] = '1'
    assert values() == ['1', None, None]
    answers[additional.id] = Answer(value='5', source='job_answer', needs_review=False).model_dump()
    assert values() == ['1', '5', '6']
    changed = first.model_copy(update={'description': 'Choose the country that applies.'})
    resolve_follow_ups(form.model_copy(update={'fields': [primary, additional, changed]}), answers)
    assert answers[first.id]['value'] is None

    answers[primary.id] = Answer(value='2', source='job_answer', needs_review=False).model_dump()
    answers[additional.id] = Answer().model_dump()
    consent = additional.model_copy(update={'label': additional.label + ' I agree to arbitration.'})
    ambiguous_parent = primary.model_copy(update={'options': [*primary.options, Option(value='2', label='Yes')]})
    ambiguous_child = additional.model_copy(update={'options': [*additional.options, Option(value='3', label='Yes')]})
    for fields in ([primary, consent, first],
                   [primary.model_copy(update={'name': 'Arbitration acknowledgement'}), additional, first],
                   [ambiguous_parent, additional, first], [primary, ambiguous_child, first]):
        resolve_follow_ups(form.model_copy(update={'fields': fields}), answers)
        assert answers[additional.id]['value'] is None
        assert answers[first.id]['value'] is None


def test_export_and_unrestricted_work_questions_use_confirmed_profile_facts(store):
    yes_no = [Option(value='y', label='Yes'), Option(value='n', label='No')]
    prefix = 'US Export Control laws 2026: '
    primary = field(prefix + 'Are you a citizen, national or permanent resident of Iran, Cuba, North Korea or Syria?',
                    'single_select', options=yes_no)
    additional = field(prefix + 'Do you hold an ADDITIONAL citizenship, nationality, or permanent residency '
                       'of any other country that is NOT Iran, Cuba, Syria or North Korea?', 'single_select',
                       options=[*yes_no, Option(value='na', label='N/A')],
                       description='If you answered No to above question(s), choose N/A here.')
    first = field(prefix + 'In which country did you obtain citizenship, nationality, or permanent residency first?',
                  'single_select', options=[Option(value='na', label='N/A'), Option(value='other', label='Other')],
                  description='If you answered N/A or No to above question(s), choose N/A here.')
    full_time = field('Are you currently authorized to work in the U.S on a full-time basis without '
                      'restriction and without visa sponsorship of any kind?', 'single_select', options=yes_no)
    unrestricted = field('Are you authorized to work without restriction in the United States?', 'boolean')
    status = field('What is your current Right to Work status?', 'single_select',
                   options=[Option(value='us', label='US Citizen'), Option(value='none', label='No Current Work Authorization')])
    attest = field('I certify that these answers are accurate', 'boolean')
    store_axon_card(store, [primary, additional, first, full_time, unrestricted, status, attest])
    path = store.app_path.parent / 'apply-profile.json'
    profile = dict(work_authorized_us=True, needs_sponsorship=False)
    path.write_text(json.dumps(profile))

    card, = deck(store, SCOPE)['cards']
    assert all(card['answers'][f.id]['needs_review'] for f in (status, unrestricted, full_time))
    path.write_text(json.dumps(dict(profile, standard_answers=[dict(match=['^are you a us citizen$'], answer='Yes')])))
    card, = deck(store, SCOPE)['cards']
    assert [card['answers'][f.id]['value'] for f in (primary, additional, first, full_time, unrestricted, status, attest)] == [
        None, None, None, 'y', 'Yes', 'us', 'Yes']
    for f in (full_time, unrestricted, status):
        assert f.id not in card['review_question_ids']
    for f in (primary, additional, first, attest):
        assert f.id in card['review_question_ids'] and card['answers'][f.id]['needs_review']


def test_outcome_follow_up_is_cleared_when_the_project_changes():
    project = field("What's the most impactful thing you've built? What was your specific contribution?", 'textarea')
    outcome = field('How did you know it worked? What did success actually look like?', 'textarea', required=False)
    form = fixture_schema(parse_posting(URL)).model_copy(update={'fields': [project, outcome]})
    job = {'company': 'Example Studio', 'title': 'Reporting Engineer'}
    answer = Answer(value='The dashboards helped track open tickets.', source='model draft')
    prepared = {project.id: Answer(value='I built reporting dashboards.', source='model draft'), outcome.id: answer}

    for previous, dependent in [
        (project.model_copy(update={'survey': True}), outcome),
        (project, outcome.model_copy(update={'survey': True})),
        (project, outcome.model_copy(update={'section': 'Another section'})),
    ]:
        saved = {key: value.model_dump() for key, value in prepared.items()}
        resolve_follow_ups(form.model_copy(update={'fields': [previous, dependent]}), saved)
        assert saved[outcome.id]['value'] is None

    saved = {key: value.model_dump() for key, value in prepared.items()}
    saved[project.id] = Answer(value='I released a pilot application.', source='job_answer').model_dump()
    resolve_follow_ups(form, saved)
    assert saved[outcome.id]['value'] is None
    saved[outcome.id] = Answer(value=answer.value, source='answer memory', needs_review=False).model_dump()
    resolve_follow_ups(form, saved)
    assert saved[outcome.id]['value'] is None
    saved[outcome.id] = Answer(value='The pilot reached five users.', source='job_answer').model_dump()
    resolve_follow_ups(form, saved)
    assert saved[outcome.id]['value'] == 'The pilot reached five users.'
    assert memory_key(outcome, job['company'], 'studio/1') is None


@pytest.mark.parametrize('follows_source', [True, False])
def test_ashby_fill_rechecks_the_preceding_question_of_a_reviewed_follow_up(store, monkeypatch, simulate_submit, follows_source):
    simulate_submit()
    url = 'https://jobs.ashbyhq.com/studio/00000000-0000-0000-0000-000000000001'
    with store.db() as db:
        db.execute("UPDATE finder_jobs SET posting=json_set(posting,'$.url',?) WHERE id=1", (url,))
    source = field('How did you hear about this job?', 'single_select', options=[
        Option(value='board', label='Job board'), Option(value='other', label='Other (please specify)')])
    follow_up = field('If other, please specify below', required=False)
    unrelated = field('Unrelated optional note', required=False)

    def schema(posting):
        form = fixture_schema(posting).model_copy(update={'ats': 'ashby'})
        form.fields.extend([source, follow_up, unrelated])
        return form

    enqueue_prep(store, SCOPE, 1)
    prepared = execute_deck(store, store.claim(), reader=schema)
    assert prepared['answers'][follow_up.id]['value'] == 'Not applicable'
    approved = decide(store, SCOPE, 1, action='accept', live=True, version=prepared['version'])
    assert approved['authorized_submit']

    form = schema(parse_posting(url))
    prefix = form.fields[:-3]
    reordered = [unrelated, source, follow_up] if follows_source else [source, unrelated, follow_up]
    fresh = form.model_copy(update={'fields': [*prefix, *reordered]})
    observed = []

    def fill(*args, verify_schema, **kwargs):
        observed.append(verify_schema())
        return {'status': 'dry_run_filled'}

    execute_deck(store, store.claim(), reader=lambda _posting: fresh, filler=fill)
    assert len(observed) == 1 and (observed[0] is not None) is follows_source


def test_saved_previous_employment_answers_require_current_evidence(store):
    employment = field('Have you previously worked at Epic?', 'boolean')
    application = field('Have you ever applied or worked at our company before?', 'boolean')
    form = fixture_schema(parse_posting(URL)).model_copy(update={'fields': [employment, application]})
    source = 'profile.previous_employers'
    answers = {f.id: Answer(value='No', source=source, needs_review=False).model_dump() for f in form.fields}
    profile, _, cfg = load_profile(store, SCOPE)
    cfg.previous_employers = ['Epic']

    refresh_profile_answers(form, {'company': 'Epic'}, answers, lambda: (profile, cfg, {}))

    assert answers[employment.id]['value'] == 'Yes'
    assert answers[employment.id]['source'] == source
    assert answers[application.id]['value'] is None
    assert answers[application.id]['needs_review']


@pytest.mark.parametrize('source', ['profile.previous_employers', 'job_answer'])
def test_only_explicit_prior_employment_negatives_replay(store, source):
    employment = field('Have you previously worked at Example Studio?', 'boolean')
    branch = employment.model_copy(update={'id': 'branch-employment', 'description': 'Include branch offices.'})
    form = fixture_schema(parse_posting(URL)).model_copy(update={'fields': [branch, employment]})
    job = {'company': 'Example Studio', 'employer_url': URL}
    stored = Answer(value='No', source=source, needs_review=False).model_dump()
    inferred = Answer(value='No', source='profile.previous_employers', needs_review=False).model_dump()
    store.put(SCOPE, 'apply_card', 'finder-1', dict(job=job, form=form.model_dump(),
              answers={branch.id: inferred, employment.id: stored}))
    with store.db() as db:
        remember_answer(db, SCOPE, employment, job, 'No', finder_id=1, stamp=now())
    key = memory_key(employment, job['company'])

    memories = answer_memory(store, SCOPE)
    prior = {employment.id: Answer(value='No', source='answer memory', needs_review=False).model_dump()}
    profile, _, cfg = load_profile(store, SCOPE)
    refresh_profile_answers(form, job, prior, lambda: (profile, cfg, {}), memories=memories)

    assert (key in memories) == (source == 'job_answer')
    assert prior[employment.id]['value'] == ('No' if source == 'job_answer' else None)


@pytest.mark.parametrize('decision', ['accept', 'reject'])
def test_sponsorship_guess_does_not_propagate_across_companies(store, decision):
    original = field('Will you now or in the future require sponsorship for employment visa status (e.g., H-1B visa status)?',
                     'single_select', options=[dict(value='yes', label='Yes'), dict(value='no', label='No')])
    job, form = store_axon_card(store, [original])
    (store.app_path.parent / 'apply-profile.json').write_text('{"needs_sponsorship":null}')
    card, = deck(store, SCOPE)['cards']
    assert card['answers'][original.id]['value'] is None
    params = dict(action=decision, version=1, reviewed_answers={original.id: None}, reviewed_snapshot=card['review_snapshot'])
    if decision == 'accept':
        with pytest.raises(ValueError, match='required fields'):
            decide(store, SCOPE, 1, **params)
    else:
        decide(store, SCOPE, 1, **params)
    assert not store.claim()
    later = [
        field('Will you now or in the future require sponsorship for any employment visa status (including but not limited to OPT/CPT, H-1B, H-1B transfer, etc.)?',
              'single_select', options=[dict(value='1', label='Yes'), dict(value='0', label='No')]),
        field('Will you now or in the future require sponsorship for employment visa status (e.g. H-1B visa status)? If yes, please explain.'),
        field('Will you now require immigration sponsorship?', 'boolean'),
        field('Will you in the future require immigration sponsorship?', 'boolean'),
        field('Will you now or in the future require visa sponsorship to work in Canada?', 'boolean'),
        field('Will you now or in the future require visa sponsorship?', 'boolean', description='I agree to a background check.'),
        field('Will you now or in the future require sponsorship (e.g. H-1B or a Canadian work permit)?'),
        field('Will you now or in the future require sponsorship to work in the country where this role is located?', 'boolean'),
    ]
    later_form = form.model_copy(update={'fields': later, 'locations': ['United States']})
    later_job = {**job, 'company': 'Other Studio', 'url': URL + '2'}
    answers, _ = draft_answers(store, SCOPE, later_form, later_job, {}, {}, ApplyProfile())
    assert [a.value for a in answers.values()] == [None] * len(later)
    assert not store.all(SCOPE, 'apply_answer')


@pytest.mark.parametrize('ats', ['greenhouse', 'workday'])
@pytest.mark.parametrize('source', ['profile', 'now', 'future'])
def test_consistent_us_sponsorship_no_covers_each_period(store, source, ats):
    fields = [field(f'Will you {when} require visa sponsorship?', 'boolean')
              for when in ('now', 'in the future', 'now or in the future')]
    job, form = store_axon_card(store, fields)
    form = form.model_copy(update={'ats': ats, 'locations': ['United States']})
    profile = {}
    if source == 'profile':
        profile = {'visa_sponsorship': {'United States': False}}
    else:
        with store.db() as db:
            remember_answer(db, SCOPE, fields[0] if source == 'now' else fields[1], job, 'No',
                            finder_id=1, stamp=now(), country='United States')
    answers, _ = draft_answers(store, SCOPE, form, job, profile, {}, ApplyProfile())
    assert [(a.value, a.needs_review) for a in answers.values()] == [('No', False)] * 3


def test_relative_us_eligibility_reuses_memory_and_profile_on_saved_cards(store):
    sponsor = field('Will you now or in the future require Example Studio to commence or sponsor an '
                    'immigration case in order to employ you (for example H1-B or other employment based immigration)?',
                    'boolean')
    authorization = field('Are you authorized to work lawfully in the United States for Example Studio?', 'boolean')
    relative = field('Are you authorized to work in the country where the job is located?', 'boolean')
    other = field('Will you now or in the future require Another Studio to sponsor an immigration case '
                  'in order to employ you?', 'boolean')
    job, form = store_axon_card(store, [sponsor, authorization, relative, other])
    job.update(company='Example Studio', location='Palo Alto HQ; United States')
    form.locations = ['Palo Alto HQ']
    cfg = ApplyProfile()
    profile = {'work_authorization': {'United States': True}}
    with store.db() as db:
        original = field('Will you in the future require immigration sponsorship?', 'boolean')
        remember_answer(db, SCOPE, original, job, 'No', finder_id=1, stamp=now(), country='United States')
    drafted, _ = draft_answers(store, SCOPE, form, job, profile, {}, cfg)
    assert [x.value for x in drafted.values()] == ['No', 'Yes', 'Yes', None]
    answers = {f.id: Answer().model_dump() for f in form.fields}
    refresh_profile_answers(form, job, answers, lambda: (profile, cfg, {}),
                            memories=answer_memory(store, SCOPE))
    assert [x['value'] for x in answers.values()] == ['No', 'Yes', 'Yes', None]
    for locations, location in [
        (['Palo Alto HQ', 'Toronto'], job['location']),
        (['Unknown; Canada'], 'United States'),
        (['Remote (Canada Only)'], 'United States'),
        (['Toronto, Canada; Seattle, WA'], 'United States'),
        (['Remote'], 'United States; Europe'),
    ]:
        form.locations = locations
        drafted, _ = draft_answers(store, SCOPE, form, {**job, 'location': location}, profile, {}, cfg)
        assert drafted[relative.id].value is None


def test_changed_hidden_profile_values_require_fresh_review(store):
    sponsor = field('Will you now or in the future require visa sponsorship?', 'boolean')
    start = field('Start date', 'date')
    job, form = store_axon_card(store, [sponsor, start])
    form.locations = ['United States']
    card = store.get(SCOPE, 'apply_card', 'finder-1')
    card['form'] = form.model_dump()
    card['answers'][sponsor.id] = Answer(value='No', source='profile.visa_sponsorship.United States',
                                         needs_review=False).model_dump()
    card['answers'][start.id] = Answer(value='2000-01-01', source='profile.start_date',
                                        needs_review=False).model_dump()
    store.put(SCOPE, 'apply_card', 'finder-1', card)
    profile = store.app_path.parent / 'apply-profile.json'
    profile.write_text('{"needs_sponsorship":false,"start_date_offset_days":14}')
    client = TestClient(create_app(store.app_path.parent))
    original = client.get('/apply-deck/1/detail').json()
    assert original['answers'][sponsor.id]['value'] == 'No'
    assert original['answers'][start.id]['value'] > '2000-01-01'
    assert not original['review_question_ids']

    profile.write_text('{"needs_sponsorship":true,"start_date_offset_days":14}')
    body = dict(action='accept', version=card['version'], reviewed_answers={},
                reviewed_snapshot=original['review_snapshot'])
    stale = client.post('/apply-deck/1/decision', json=body)
    assert stale.status_code == 409 and 'prepared answers changed' in stale.json()['detail']
    assert store.claim() is None
    latest = client.get('/apply-deck/1/detail').json()
    assert latest['answers'][sponsor.id]['value'] == 'Yes'
    approved = client.post('/apply-deck/1/decision', json={**body, 'reviewed_snapshot': latest['review_snapshot']})
    assert approved.json() == {'status': 'filling'}


def test_saving_web_draft_before_yes_does_not_write_answer_memory(store):
    city = field('City')
    store_axon_card(store, [city])
    client = TestClient(create_app(store.app_path.parent))
    saved = client.post('/apply-deck/1/decision', json=dict(action='save', version=1, remember=True,
                                                           edits={city.id: 'Sample City'}))
    assert saved.json() == {'status': 'ready'}
    assert not store.all(SCOPE, 'apply_answer')
    card = client.get('/apply-deck/1/detail').json()
    approved = client.post('/apply-deck/1/decision', json=dict(action='accept', version=card['version'],
                                                               reviewed_snapshot=card['review_snapshot']))
    assert approved.json() == {'status': 'filling'}
    assert [entry['answer'] for entry in store.all(SCOPE, 'apply_answer')] == ['Sample City']


def test_reviewed_eligibility_guess_preserves_profile_conflict(store):
    sponsor = field('Will you now or in the future require visa sponsorship?', 'boolean')
    job, form = store_axon_card(store, [sponsor])
    form.locations = ['United States']
    card = store.get(SCOPE, 'apply_card', 'finder-1')
    card['form'] = form.model_dump()
    store.put(SCOPE, 'apply_card', 'finder-1', card)
    store.app_path.parent.joinpath('apply-profile.json').write_text('{"needs_sponsorship":true}')
    with store.db() as db:
        remember_answer(db, SCOPE, sponsor, job, 'No', finder_id=1, stamp=now(), country='United States')

    client = TestClient(create_app(store.app_path.parent))
    outstanding = client.get('/apply-deck/1/detail').json()
    assert outstanding['review_question_ids'] == [sponsor.id]
    assert outstanding['answers'][sponsor.id]['value'] == 'No'
    decision = dict(action='accept', version=card['version'], reviewed_snapshot=outstanding['review_snapshot'],
                    reviewed_answers={sponsor.id: 'No'}, edits={sponsor.id: 'No'})
    accepted = client.post('/apply-deck/1/decision', json=decision)
    assert accepted.json() == {'status': 'filling'}
    profile, files, cfg = load_profile(store, SCOPE)
    drafted, _ = draft_answers(store, SCOPE, form, {**job, 'company': 'Different Company'}, profile, files, cfg)
    assert drafted[sponsor.id].value == 'No' and drafted[sponsor.id].needs_review


@pytest.mark.parametrize(('posting_region', 'expected'), [('Canada', 'Yes'), ('United States', None)])
def test_workday_sponsorship_names_the_posting_country(store, posting_region, expected):
    question = field('Will you now or in the future require visa sponsorship to work in Canada?', 'boolean')
    job, form = store_axon_card(store, [question])
    form = form.model_copy(update={'ats': 'workday', 'locations': [posting_region]})
    profile = {'visa_sponsorship': {'Canada': True}}
    answers, _ = draft_answers(store, SCOPE, form, job, profile, {}, ApplyProfile())
    assert answers[question.id].value == expected


def test_legacy_sponsorship_keeps_now_and_future_answers_separate(store):
    current = field('Will you now require immigration sponsorship by our company to attain or maintain your employment eligibility (e.g., H-1B)?', 'boolean')
    future = field('Will you in the future require immigration sponsorship by our company to attain or maintain your employment eligibility (e.g., H-1B)?', 'boolean')
    job, form = store_axon_card(store, [current, future])
    for f, value in [(current, 'No'), (future, 'Yes')]:
        key = memory_key(f, job['company'], job['url'], reuse_eligibility=False)
        store.put(SCOPE, 'apply_answer', key, dict(question=f.label, answer=value, finder_id=1, approved_at=now()))
    qualified = field('Will you now require visa sponsorship?', 'single_select', options=[
        dict(value='yes', label='Yes'),
        dict(value='no', label='No, I do not require visa sponsorship now or in the future'),
    ]).model_copy(update={'id': 'qualified'})
    later = [field('Will you now require visa sponsorship?', 'boolean'),
             field('Will you in the future require visa sponsorship?', 'boolean'),
             field('Will you now or in the future require visa sponsorship?', 'boolean'), qualified,
             field('Will you now require visa sponsorship now or in the future?', 'boolean')]
    form = form.model_copy(update={'fields': later, 'locations': ['United States']})
    answers, _ = draft_answers(store, SCOPE, form, {**job, 'company': 'Other Studio', 'url': URL + '2'},
                               {}, {}, ApplyProfile())
    assert [a.value for a in answers.values()] == ['No', 'Yes', None, None, None]


def test_existing_eligibility_and_consent_answers_reopen_when_memory_cannot_fill(store):
    original = field('Will you now or in the future require visa sponsorship?', 'boolean')
    job, form = store_axon_card(store, [original])
    explain = field('Will you now or in the future require sponsorship for employment visa status (e.g. H-1B visa status)? If yes, please explain.')
    consent = field('Please email me about future job openings', 'boolean', required=False)
    form = form.model_copy(update={'fields': [explain, consent], 'locations': ['United States']})
    stored = {
        explain.id: Answer(value='No', source='answer memory', needs_review=False).model_dump(),
        consent.id: Answer(value='Yes', source='answer memory', needs_review=False).model_dump(),
    }
    legacy = memory_key(explain, job['company'], job['url'], reuse_eligibility=False)
    store.put(SCOPE, 'apply_answer', legacy,
              dict(question=explain.label, answer='No', finder_id=1, approved_at='2025-01-01T00:00:00Z'))
    with store.db() as db:
        remember_answer(db, SCOPE, original, job, 'Yes', finder_id=1, stamp=now(), country='United States')
    profile = {'visa_sponsorship': {'United States': False}}
    refresh_profile_answers(form, job, stored, lambda: (profile, ApplyProfile(), {}),
                            memories=answer_memory(store, SCOPE))
    assert all(answer['value'] is None and answer['needs_review'] for answer in stored.values())
    assert 'explain' in stored[explain.id]['reason']
    assert 'consent' in stored[consent.id]['reason']


def test_existing_current_location_and_names_fill_from_profile(store):
    location = field('Current Location', 'single_select', options=[
        dict(value='city', label='US - Illinois (Chicago Metro)'),
        dict(value='outside', label='US - Illinois (Chicago Non-Metro)'),
        dict(value='other', label='US - New York')])
    fields = [location, field('Legal First Name'), field('Legal Last Name'), field('Preferred First Name'),
              field('Current or most recent company?'), field('Website', required=False)]
    job, _ = store_axon_card(store, fields)
    (store.app_path.parent / 'apply-profile.json').write_text(json.dumps(dict(
        location=dict(city='Chicago', state='IL', country='United States'),
        first_name='Alex', last_name='Sample', current_company='Current Studio',
        recent_company='Prior Studio', website='')))
    card, = deck(store, SCOPE)['cards']
    assert [card['answers'][f.id]['value'] for f in fields] == ['city', 'Alex', 'Sample', 'Alex', 'Current Studio', None]
    assert not card['review_question_ids']
    location.options.append(Option(value='duplicate', label='US - Illinois (Chicago)'))
    profile, files, cfg = load_profile(store, SCOPE)
    form = fixture_schema(parse_posting(URL)).model_copy(update={'fields': [location]})
    answers, _ = draft_answers(store, SCOPE, form, job, profile, files, cfg)
    assert answers[location.id].value is None and answers[location.id].needs_review


def test_prepared_applicant_contact_fields_use_interview_residence(store):
    residence = field('Where do you currently reside? Please enter City, State/Province/Region (if applicable), Country.')
    city_state = field('Current city/state of residence?')
    state = field('Which state do you reside in?', 'single_select', options=[
        dict(value='OR', label='Oregon'), dict(value='WA', label='Washington')])
    email = field('Email', 'email').model_copy(update={'section': 'Basic Contact Information'})
    reference = field('Where do I currently reside?').model_copy(update={'section': 'Reference information'})
    future = field('Where do you currently reside or plan to relocate?')
    store_axon_card(store, [residence, city_state, state, email, reference, future])
    save_application_profile(store, SCOPE, dict(city='Portland Oregon Portland Oregon', state='OR',
                                               country='United States', email='avery@example.test'))
    card, = deck(store, SCOPE)['cards']
    assert [card['answers'][f.id]['value'] for f in (residence, city_state, state, email)] == [
        'Portland, OR, United States', 'Portland, OR', 'OR', 'avery@example.test']
    assert card['answers'][reference.id]['value'] is None
    assert card['answers'][future.id]['needs_review']


def test_approval_keeps_preferred_and_legal_names_distinct(store):
    preferred = field('Preferred First Name')
    legal = field('Legal First Name')
    job, form = store_axon_card(store, [preferred])
    with store.db() as db:
        remember_answer(db, SCOPE, preferred, job, 'Alex', finder_id=1, stamp=now())
    form = form.model_copy(update={'fields': [legal, preferred]})
    answers, _ = draft_answers(store, SCOPE, form, {**job, 'company': 'Other Studio', 'url': URL + '2'},
                               {'first_name': 'Alexander'}, {}, ApplyProfile())
    assert [a.value for a in answers.values()] == ['Alexander', 'Alex']


@pytest.mark.parametrize('site,question', [
    ('Greater San Francisco Area', 'Will you now, or in the future, require visa sponsorship to work for Example Studio?'),
    ('New York City, NY', 'Will you now or in the future require sponsorship for employment (H1B, Visa, OPT, etc)?')])
def test_scoped_sponsorship_and_compensation(store, site, question):
    (store.app_path.parent / 'apply-profile.json').write_text('{"work_authorized_us":true,"needs_sponsorship":false}')
    profile, files, cfg = load_profile(store, SCOPE)
    salary = "What annual compensation range are you hoping for in this role (base, plus variable if it applies)?"
    fields = [field(question, 'single_select', options=[dict(value='1',label='Yes'),dict(value='0',label='No')]),
              field(salary)]
    form = fixture_schema(parse_posting(URL)).model_copy(update={'fields':fields,'locations':[site]})
    answers, _ = draft_answers(store,SCOPE,form,dict(company='Example Studio',salary='USD 240000–260000/year'),
                               profile,files,cfg)
    assert answers[question].value == '0'
    assert answers[salary].value == 'USD 240,000–260,000'
    answers, _ = draft_answers(store,SCOPE,form,dict(company='Example Studio',
                               description='Annual compensation: USD 240000–260000/year.'),profile,files,cfg)
    assert answers[salary].value == 'USD 240,000–260,000'


def test_prepared_eligibility_uses_confirmed_country_and_meaningful_option_labels(store):
    authorization = field('Are you currently eligible to work legally in the United States of America?', 'boolean')
    relative = field('Are you legally authorized to work in the country for which you are applying?', 'boolean')
    combined = field('Are you legally authorized to work in the United States without current or future visa sponsorship?', 'boolean')
    sponsor = field(
        'Do you now or will you ever in the future require Axon to sponsor a visa in order for you to be eligible to work in the US?',
        'single_select', description='Select...', options=[
            dict(value='requires', label='I do currently (or will eventually) require sponsorship in order to work in the US'),
            dict(value='exempt', label='I do not (and will not ever) require sponsorship in order to work in the US')])
    store_axon_card(store, [authorization, relative, combined, sponsor])
    (store.app_path.parent / 'apply-profile.json').write_text('{"work_authorized_us":true,"needs_sponsorship":false}')
    card, = deck(store, SCOPE)['cards']
    assert [card['answers'][f.id]['value'] for f in (authorization, relative, combined, sponsor)] == [
        'Yes', 'Yes', 'Yes', 'exempt']

    profile, files, cfg = load_profile(store, SCOPE)
    form = fixture_schema(parse_posting(URL)).model_copy(update={'fields': [relative], 'locations': ['Toronto', 'Chicago']})
    answers, _ = draft_answers(store, SCOPE, form, dict(company='Example Studio'), profile, files, cfg)
    assert answers[relative.id].value is None


@pytest.mark.parametrize('enabled,status', [(False,'dry_run_filled'),(True,'submitted')])
def test_browser_against_local_employer(store, monkeypatch, enabled, status):
    if enabled:
        monkeypatch.setattr('career_agent.deck_browser.submit_enabled', lambda: True)
    else:
        assert not __import__('career_agent.deck_browser', fromlist=['submit_enabled']).submit_enabled()
    root = store.app_path.parent
    pdf = root / 'base.pdf'
    pdf.write_bytes(letter_pdf('Sample resume'))
    form = fixture_schema(parse_posting(URL))
    draft = Draft(answers={'first':{'value':'Example'}, 'resume':{'value':'resume'}},
                  field_coverage=1, required_fields=1, answered_required=1)
    with local_form() as (url, activity):
        form.apply_url = url
        result = fill_approved(form, draft, {'resume':pdf}, {'resume':hashlib.sha256(pdf.read_bytes()).hexdigest()},
                               'Example Studio', root/'shot.png', authorized=enabled)
        assert result['status'] == status, result
        assert sorted(activity) == (['POST','click'] if enabled else [])
    assert [f['status'] for f in result['readback']] == ['filled','filled']
    upload = result['readback'][1]
    assert upload['value'] == (['base.pdf'] if enabled else ['dry-run-resume.pdf'])
    assert len(upload['sha256']) == 64 and (upload['sha256'] == hashlib.sha256(pdf.read_bytes()).hexdigest()) == enabled
    assert (root/'shot.png').read_bytes().startswith(b'\x89PNG')


def test_browser_marks_dispatched_application_without_receipt_unconfirmed(store, monkeypatch, simulate_submit):
    simulate_submit()
    monkeypatch.setenv('CAREER_BROWSER_PROFILE', '0')
    monkeypatch.setattr('career_agent.deck_browser.RECEIPT_WAIT_S', 1, raising=False)
    form = fixture_schema(parse_posting(URL))
    draft = Draft(answers={'first': {'value': 'Example'}, 'resume': {'value': None}},
                  field_coverage=1, required_fields=1, answered_required=1)
    with local_form(receipt='The employer returned no receipt.') as (url, activity):
        result = fill_approved(form.model_copy(update={'apply_url': url}), draft, {}, {},
                               'Example Studio', store.app_path.parent / 'shot.png', authorized=True)
    assert activity.count('POST') == 1
    assert result['status'] == 'submission_unconfirmed'


@pytest.mark.parametrize('status', ['verification_pending', 'submission_unconfirmed'])
def test_manual_receipt_reconciles_pending_submission_in_tracker(store, status):
    client = TestClient(create_app(store.app_path.parent))
    enqueue_prep(store, SCOPE, 1)
    card = execute_deck(store, store.claim(), reader=fixture_schema)
    key = 'finder-1'
    record = store.get(SCOPE, 'application', key)
    store.put(SCOPE, 'apply_card', key, {**card, 'status': status, 'reason': 'Missing receipt.'})
    store.put(SCOPE, 'application', key, {**record, 'status': status})
    url = f'/applications/{key}/events'
    event = {'status': 'submitted', 'idempotency_key': 'receipt'}
    assert client.post(url, json=event).status_code == 409

    event['evidence'] = {'text': 'The employer emailed a receipt.'}
    result = client.post(url, json=event)
    assert result.status_code == 200
    assert result.json()['events'][-1]['origin'] == 'user_report'
    assert client.post(url, json=event).json() == result.json()
    snapshot = client.get('/apply-deck').json()
    item, = snapshot['pipeline']
    assert item['status'] == 'submitted' and not item['reason']
    assert snapshot['cards'][0]['status'] == 'submitted' and snapshot['counts'] == {'submitted': 1}
    assert store.get(SCOPE, 'apply_card', key)['version'] == card['version'] + 1
    assert client.get('/apply-deck/activity').json()['totals']['submitted'] == 1


def test_interrupted_live_browser_attempt_blocks_another_approval(store, monkeypatch, simulate_submit):
    from career_agent.apply_deck import check_prior_attempt

    simulate_submit()
    enqueue_prep(store, SCOPE, 1)
    card = execute_deck(store, store.claim(), reader=fixture_schema)
    decide(store, SCOPE, 1, action='accept', version=card['version'], live=True)
    run = store.claim()
    store.recover()

    assert store.get_run(SCOPE, run['id'])['status'] == 'interrupted'
    assert store.get(SCOPE, 'apply_card', 'finder-1')['status'] == 'submission_unconfirmed'
    assert store.get(SCOPE, 'application', 'finder-1')['status'] == 'submission_unconfirmed'
    with store.db() as db, pytest.raises(ValueError, match='unresolved attempt'):
        check_prior_attempt(db, SCOPE, {**card, 'finder_id': 2})


@pytest.mark.parametrize('url', [URL, 'https://jobs.lever.co/studio/id',
    'https://jobs.ashbyhq.com/studio/00000000-0000-0000-0000-000000000001'])
def test_web_yes_dispatches_reviewed_application_once(store, monkeypatch, simulate_submit, url):
    simulate_submit()
    client = TestClient(create_app(store.app_path.parent))
    with store.db() as db:
        db.execute("UPDATE finder_jobs SET posting=json_set(posting,'$.url',?)", (url,))

    def schema(posting):
        form = fixture_schema(posting).model_copy(update={'ats':posting.ats})
        if posting.ats == 'greenhouse':
            form.fields.append(FormField(id='question_2[]', name='question_2[]', label='How did you hear about us?',
                required=True, type='multi_select', raw_type='multi_value_multi_select',
                options=[Option(value='1', label='Job Board'), Option(value='2', label='Billboard')]))
        return form

    assert client.post('/apply-deck/prepare').json()['queued'] == 1
    card = execute_deck(store, store.claim(), reader=schema)
    assert card['answers']['first']['value'] == 'Example'
    assert store.claim() is None and not client.get('/apply-deck/activity').json()['totals']['submitted']
    snapshot = client.get('/apply-deck/1/detail').json()
    seen = {key: snapshot['answers'][key]['value'] for key in snapshot['review_question_ids']}
    body = dict(action='accept', live=True, version=card['version'], reviewed_answers=seen,
                reviewed_snapshot=snapshot['review_snapshot'])
    assert client.post('/apply-deck/1/decision', json=body).status_code == 200
    assert client.post('/apply-deck/1/decision', json=body).status_code == 409
    def employer(form, *args, **kwargs):
        with local_form(form.ats, grouped_source=form.ats == 'greenhouse') as (local, activity):
            fresh = kwargs['verify_schema']().model_copy(update={'apply_url':local})
            result = fill_approved(fresh, *args, **{**kwargs,'verify_schema':lambda: fresh})
            assert sorted(activity) == ['POST', 'click']
            return result
    result = execute_deck(store, store.claim(), reader=schema, filler=employer)
    assert result['status'] == 'submitted', result['reason']
    assert result['evidence']['kind'] == 'browser_confirmation'
    record, = client.get('/state').json()['applications']
    assert record['status'] == 'submitted' and record['submitted_at']
    assert record['events'][-1]['origin'] == 'browser_confirmation'
    assert client.get('/apply-deck').json()['pipeline'][0]['status'] == 'submitted'
    assert client.get('/apply-deck/activity').json()['totals']['submitted'] == 1
    assert store.claim() is None


def test_saved_greenhouse_checkbox_options_use_the_parent_control(store):
    parent = field('How did you hear about us?', 'multi_select', options=[
        Option(value='1', label='Job Board'), Option(value='2', label='Billboard'),
    ]).model_copy(update={'id': 'question_2[]', 'name': 'question_2[]'})
    option = field('Billboard', 'unsupported').model_copy(update={
        'id': 'question_2[]_2', 'control_id': 'question_2[]_2', 'raw_type': 'checkbox',
    })
    unknown = field('Unrecognized required option', 'unsupported').model_copy(update={
        'id': 'question_2[]_3', 'control_id': 'question_2[]_3', 'raw_type': 'checkbox',
    })
    job, form = store_axon_card(store, [parent, option, unknown])
    card, = deck(store, SCOPE)['cards']
    assert [f['id'] for f in card['form']['fields']] == [parent.id, unknown.id]
    assert card['answers'][parent.id]['value'] == ['1']
    assert card['form']['fields'][0]['options'] == [o.model_dump() for o in parent.options]
    assert card['review_question_ids'] == [unknown.id]
    assert card['missing'] == [[unknown.id]]


def test_greenhouse_required_data_retention_consent_stays_in_review(store, monkeypatch, simulate_submit):
    from playwright.sync_api import sync_playwright

    from career_agent.ats_filler import fill_fields, readback
    from career_agent.ats_forms import normalize_form

    payload = dict(id=1, title='Engineer', language='en', company_name='Example Studio',
                   data_compliance=[dict(type='gdpr', requires_consent=True, requires_processing_consent=True,
                                         requires_retention_consent=True, retention_period=548,
                                         demographic_data_consent_applies=False)])
    form = normalize_form(parse_posting(URL), payload)
    consent, = form.fields
    store_axon_card(store, [consent])
    saved = store.get(SCOPE, 'apply_card', 'finder-1')
    store.put(SCOPE, 'apply_card', 'finder-1', {**saved, 'offline': False})
    simulate_submit()

    card, = deck(store, SCOPE)['cards']
    assert card['review_question_ids'] == [consent.id]
    assert not card['missing']
    assert '548 days' in consent.label
    assert card['answers'][consent.id]['needs_review']
    result = decide(store, SCOPE, 1, action='accept', live=True, version=card['version'],
                    reviewed_snapshot=card['review_snapshot'], reviewed_answers={consent.id: ['1']})
    assert result['authorized_submit'] and result['answers'][consent.id]['value'] == ['1']
    assert not store.all(SCOPE, 'apply_answer')

    markup = ('<form><input type="checkbox" id="gdpr_consent_given_1" name="gdpr_consent_given" '
              'value="1" required><label for="gdpr_consent_given_1">' + consent.label + '<span>*</span></label></form>')
    draft = Draft(answers=result['answers'], required_fields=1, answered_required=1, field_coverage=1)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.route(URL, lambda route: route.fulfill(body=markup, content_type='text/html'))
        page.goto(URL)
        assert fill_fields(page, form, draft, {})['filled_fields'] == [consent.id]
        assert readback(page, form)[0]['raw_value'] == ['1']
        page.set_content(markup.replace('548 days', '600 days'))
        assert fill_fields(page, form, draft, {})['missing_required'] == [[consent.id]]
        assert not page.locator('#gdpr_consent_given_1').is_checked()
        misleading = markup.replace('548 days', '600 days').replace(
            'value="1"', f'value="1" aria-label="{consent.label}"')
        page.set_content(misleading)
        assert fill_fields(page, form, draft, {})['missing_required'] == [[consent.id]]
        assert not page.locator('#gdpr_consent_given_1').is_checked()
        conflicting = markup.replace('<input', '<label>Consent for 600 days <input').replace(
            'required><label', 'required></label><label')
        page.set_content(conflicting)
        assert fill_fields(page, form, draft, {})['missing_required'] == [[consent.id]]
        assert not page.locator('#gdpr_consent_given_1').is_checked()
        browser.close()


def test_existing_greenhouse_card_returns_to_review_for_new_consent(store, monkeypatch, simulate_submit):
    from career_agent.ats_forms import normalize_form

    normal = field('First name', required=False)
    _, old = store_axon_card(store, [normal])
    consent, = normalize_form(parse_posting(URL), dict(
        id=1, title='Engineer', language='en', company_name='Example Studio',
        data_compliance=[dict(type='gdpr', requires_consent=True, requires_processing_consent=True,
                              requires_retention_consent=True, retention_period=548,
                              demographic_data_consent_applies=False)])).fields
    fresh = old.model_copy(update={'fields': [normal, consent]})
    saved = store.get(SCOPE, 'apply_card', 'finder-1')
    saved.update(offline=False, hashes={}, job={**saved['job'], 'employer_url': URL})
    store.put(SCOPE, 'apply_card', 'finder-1', saved)
    simulate_submit()
    card, = deck(store, SCOPE)['cards']
    decide(store, SCOPE, 1, action='accept', version=card['version'], live=True)
    def stop_on_change(*args, verify_schema, **kwargs):
        assert verify_schema() is None
        return dict(status='needs_manual', submit_clicked=False, reason='Employer form changed since review.')
    result = execute_deck(store, store.claim(), reader=lambda posting: fresh, filler=stop_on_change)
    assert result['status'] == 'needs_you'
    assert not result['authorized_submit'] and not result['accepted_at']
    next_card, = deck(store, SCOPE)['cards']
    assert not next_card['missing'] and next_card['answers'][consent.id]['needs_review']
    accepted = decide(store, SCOPE, 1, action='accept', version=next_card['version'], live=True)
    assert accepted['authorized_submit']
    assert accepted['answers'][consent.id]['value'] == next_card['answers'][consent.id]['value']


def test_saved_ashby_education_requires_school_and_worker_reads_the_selected_school(store, monkeypatch, simulate_submit):
    from playwright.sync_api import sync_playwright

    from career_agent.apply_deck import normalize_deck_form
    from career_agent.ats_education import ASHBY_EDUCATION
    from career_agent.ats_filler import fill_fields, readback
    from career_agent.ats_schema import reviewed_form
    from career_agent.profile_facts import _insert, _manual_fact

    simulate_submit()
    url = 'https://jobs.ashbyhq.com/studio/00000000-0000-0000-0000-000000000001/application'
    parent = field('Education History', 'unsupported').model_copy(update={
        'id': ASHBY_EDUCATION, 'name': ASHBY_EDUCATION, 'raw_type': 'EducationHistory',
    })
    saved_form = fixture_schema(parse_posting(url)).model_copy(update={'ats': 'ashby', 'fields': [parent]})
    job = dict(company='Example Studio', title='Engineer', url=url, employer_url=url, ats='ashby', location='Chicago')
    store.put(SCOPE, 'apply_card', 'finder-1', dict(finder_id=1, status='needs_you', version=1, job=job,
        form=saved_form.model_dump(), answers={parent.id: Answer().model_dump()}, files={}, hashes={}, letter=''))
    with pytest.raises(ValueError, match='Complete required fields'):
        decide(store, SCOPE, 1, action='accept', version=1, live=True)
    assert not store.claim()
    with store.db() as db:
        for key, value in [('school', 'Example University'), ('degree', 'Bachelor of Science in Mathematics'),
                           ('dates', 'June 2022')]:
            _insert(db, SCOPE, _manual_fact('education.example.' + key, value), now())

    def save_education(edits):
        latest, = deck(store, SCOPE)['cards']
        return decide(store, SCOPE, 1, action='save', version=latest['version'], edits=edits)

    save_education({ASHBY_EDUCATION: 'Other University', ASHBY_EDUCATION + '-degree': 'Associate degree'})
    moved, = deck(store, SCOPE)['cards']
    assert moved['answers'][ASHBY_EDUCATION + '-degree']['value'] == 'Associate degree'
    assert moved['answers'][ASHBY_EDUCATION + '-major']['value'] is None
    assert moved['answers'][ASHBY_EDUCATION + '-endDate-year']['value'] is None
    save_education({ASHBY_EDUCATION: 'Example University'})
    save_education({ASHBY_EDUCATION + '-isCurrent': 'Yes'})
    enrolled, = deck(store, SCOPE)['cards']
    assert enrolled['answers'][ASHBY_EDUCATION + '-endDate-year']['value'] is None
    assert ASHBY_EDUCATION + '-endDate-year' not in enrolled['review_question_ids']
    save_education({ASHBY_EDUCATION + '-isCurrent': 'No'})
    card, = deck(store, SCOPE)['cards']
    assert card['status'] == 'ready'
    assert card['review_question_ids'] == [ASHBY_EDUCATION + '-startDate-' + unit for unit in ('month', 'year')]
    for unit, value in [('month', '9'), ('year', '2018')]:
        answer = card['answers'][ASHBY_EDUCATION + '-startDate-' + unit]
        assert answer['value'] == value and answer['needs_review']
    seen = {key: card['answers'][key]['value'] for key in card['review_question_ids']}
    approved = decide(store, SCOPE, 1, action='accept', version=card['version'], live=True, reviewed_answers=seen,
                      reviewed_snapshot=card['review_snapshot'])
    assert approved['authorized_submit']
    form = reviewed_form(ApplicationForm.model_validate(approved['form']), normalize_deck_form(saved_form))
    assert form is not None
    relabeled = saved_form.model_copy(update={'fields': [parent.model_copy(update={'label': 'Graduate education only'})]})
    assert reviewed_form(form, normalize_deck_form(relabeled)) is None

    fixture = f"""
      <div data-field-path="{ASHBY_EDUCATION}">
        <div>
          <input role="combobox" aria-controls="schools" aria-expanded="false">
          <input id="{ASHBY_EDUCATION}-degree">
          <input id="{ASHBY_EDUCATION}-major">
          <div id="{ASHBY_EDUCATION}-startDate">
            <select><option value=""></option><option value="9">September</option></select>
            <select><option value=""></option><option value="2018">2018</option></select>
          </div>
          <div id="{ASHBY_EDUCATION}-endDate">
            <select><option value=""></option><option value="6">June</option></select>
            <select><option value=""></option><option value="2022">2022</option></select>
          </div>
          <input type="checkbox" id="{ASHBY_EDUCATION}-isCurrent">
        </div>
      </div>
      <div id="schools" role="listbox" hidden>
        <div role="option"><span class="test_canonicalSchoolResultName">Example University</span><span>US</span></div>
        <div role="option"><span class="test_canonicalSchoolResultName">Example University — Other Campus</span></div>
      </div>
      <script>
        const school = document.querySelector('[role=combobox]');
        const menu = document.querySelector('#schools');
        school.oninput = () => {{
          school.setAttribute('aria-expanded', 'true');
          menu.hidden = false;
        }};
        menu.onclick = (event) => {{
          school.value = event.target.textContent;
          school.setAttribute('aria-expanded', 'false');
          menu.hidden = true;
        }};
      </script>
    """
    draft = Draft(answers=approved['answers'], required_fields=1, answered_required=1, field_coverage=1)
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(service_workers='block')
        page.route('**/*', lambda route: route.fulfill(body=fixture, content_type='text/html')
                   if route.request.url == url and route.request.method == 'GET' else route.abort())
        page.goto(url)
        report = fill_fields(page, form, draft, {})
        assert not report['failures'] and not report['missing_required']
        result = {row['id']: row['raw_value'] for row in readback(page, form)}
        assert result[ASHBY_EDUCATION] == 'Example University'
        assert result[ASHBY_EDUCATION + '-degree'] == 'Bachelor of Science'
        assert result[ASHBY_EDUCATION + '-major'] == 'Mathematics'
        assert result[ASHBY_EDUCATION + '-endDate-month'] == ['6']
        assert result[ASHBY_EDUCATION + '-endDate-year'] == ['2022']
        assert result[ASHBY_EDUCATION + '-startDate-year'] == ['2018']
        page.get_by_role('combobox').and_(page.locator('input')).fill('Example University — Other Campus')
        assert readback(page, form)[0]['raw_value'] == ''
        page.locator('[data-field-path]').evaluate("e=>e.append(e.firstElementChild.cloneNode(true))")
        assert fill_fields(page, form, draft, {})['missing_required'] == [[ASHBY_EDUCATION]]
        browser.close()


def test_sponsorship_proposal_requires_reconfirmation_when_the_selected_country_changes(store, monkeypatch, simulate_submit):
    from career_agent.deck_answers import answer_key

    simulate_submit()
    url = 'https://jobs.ashbyhq.com/studio/00000000-0000-0000-0000-000000000001/application'
    country = field('Which country do you intend to work from?', 'location')
    sponsorship = field('Will you now or in the future require sponsorship for employment visa status to work in this location?',
                        'boolean')
    form = fixture_schema(parse_posting(url)).model_copy(update={
        'ats': 'ashby', 'fields': [country, sponsorship], 'locations': ['Remote - US', 'Remote - Canada']})
    job = dict(company='Example Studio', title='Engineer', url=url, employer_url=url,
               ats='ashby', location='Remote - US; Remote - Canada')
    (store.app_path.parent / 'apply-profile.json').write_text(json.dumps(dict(needs_sponsorship=False,
        location=dict(city='Boston', state='MA', country='United States'))))
    store.put(SCOPE, 'apply_card', 'finder-1', dict(finder_id=1, status='needs_you', version=1, job=job,
        form=form.model_dump(), answers={f.id: Answer().model_dump() for f in form.fields},
        files={}, hashes={}, letter=''))
    card, = deck(store, SCOPE)['cards']
    assert card['review_question_ids'] == [country.id, sponsorship.id]
    seen = {key: card['answers'][key]['value'] for key in card['review_question_ids']}
    assert seen == {country.id: 'United States', sponsorship.id: 'No'}
    decision = dict(action='accept', version=1, live=True, reviewed_answers=seen, reviewed_snapshot=card['review_snapshot'])
    with pytest.raises(ValueError, match='Complete required fields'):
        decide(store, SCOPE, 1, edits={country.id: 'Canada'}, **decision)
    assert not store.claim()
    accepted = decide(store, SCOPE, 1, edits={country.id: 'Canada', sponsorship.id: 'Yes'}, **decision)
    assert accepted['authorized_submit'] and accepted['answers'][sponsorship.id]['value'] == 'Yes'
    assert store.get(SCOPE, 'apply_answer', answer_key('visa_sponsorship:Canada:both'))['answer'] == 'Yes'
    assert store.get(SCOPE, 'apply_answer', answer_key('visa_sponsorship:United States:both')) is None


def test_salary_alignment_draft_is_limited_to_the_pay_question():
    from career_agent.deck_answers import salary_alignment_proposal

    cfg = ApplyProfile(salary_floor=70_000)
    cfg._private_salary_floor = True
    label = ("We do not negotiate compensation offers, and the salary for this role is $100,000 or $120,000, "
             "depending on seniority. Please confirm that this aligns with your desired salary expectations "
             "and that you're comfortable to move forward.")
    options = [{'value': '1', 'label': 'Yes, I understand the possible salary and that this is non-negotiable. '
                                      'I am still interested in moving forward with this process.'}]
    pay = field(label, 'single_select', options=options)
    draft = salary_alignment_proposal(pay, cfg)
    assert draft.value == '1' and draft.needs_review
    compound = pay.model_copy(update={'label': label + ' By selecting Yes, you consent to a drug test.'})
    assert salary_alignment_proposal(compound, cfg) is None


def test_placeholder_files_and_disabled_uploads(store,monkeypatch,tmp_path):
    from pypdf import PdfReader
    from career_agent.deck_browser import dry_run_attachments
    form = fixture_schema(parse_posting(URL))
    form.fields.append(field('Cover letter','file',file_upload=True))
    draft = Draft(answers={'first':{'value':'Example'},'resume':{'value':'resume'},
                           'Cover letter':{'value':'upload-custom'}},field_coverage=1,required_fields=2,answered_required=2)
    _, files, hashes = dry_run_attachments(form,draft,tmp_path,True)
    for key, kind in [('resume','resume'),('upload-custom','cover letter')]:
        pdf = PdfReader(files[key])
        assert len(pdf.pages) == 1
        text = pdf.pages[0].extract_text()
        if kind == 'resume':
            assert all(word in text for word in ('@example.invalid', 'Experience', 'Education', 'Skills'))
        else:
            assert text.strip() == f'Placeholder {kind} - dry run'
        assert hashlib.sha256(files[key].read_bytes()).hexdigest() == hashes[key]
    monkeypatch.setenv('CAREER_DRY_RUN_PLACEHOLDER_FILES','0')
    monkeypatch.setattr('career_agent.deck_browser.submit_enabled',lambda:True)
    with local_form() as (url,activity):
        form.apply_url = url
        result = fill_approved(form,draft,{'resume':tmp_path/'unused.pdf'}, {}, 'Example',tmp_path/'skip.png',authorized=False)
        assert result['status'] == 'needs_manual' and result['attachment_mode'] == 'skipped' and not activity
        assert all(not row.get('sha256') for row in result['readback'])


def test_yes_batch_manual_and_no_reason(store):
    with store.db() as db:
        db.execute("""UPDATE finder_jobs SET posting=json_set(posting,'$.url','https://demo.icims.com/job/1')""")
    client = TestClient(create_app(store.app_path.parent))
    assert client.get('/apply-deck').json()['unprepared'] == 1
    assert client.post('/apply-deck/prepare').json() == {'queued':1}
    client.post('/finder/jobs/1/feedback', json={'feedback':'yes'}).raise_for_status()
    assert len(store.runs(SCOPE)) == 1
    assert tick(store)[0]
    snapshot = client.get('/apply-deck').json()
    card = client.get('/apply-deck/1/detail').json()
    assert card['status'] == 'unsupported' and card['cost_usd'] == 0
    row, = snapshot['pipeline']
    assert row['job']['ats'] == 'icims' and row['job']['employer_url'] == 'https://demo.icims.com/job/1'
    assert row['status'] == 'unsupported' and not snapshot['submit_enabled']
    proposal = client.get('/apply-deck/1/manual-materials').json()
    assert proposal['answers']['Email'] == 'candidate@example.invalid'
    assert 'Example Studio' in proposal['letter']
    assert client.post('/apply-deck/1/decision', json=dict(action='accept', version=card['version'])).status_code == 409
    client.post('/apply-deck/1/decision', json=dict(action='reject',version=card['version'],note='Location')).raise_for_status()
    with store.db() as db:
        assert tuple(db.execute('SELECT status,note FROM finder_jobs').fetchone()) == ('skipped','Location')
    assert client.get('/apply-deck/activity').json()['current'] == {'rejected_by_user':1}
    assert len(store.runs(SCOPE)) == 1


def test_application_only_manual_materials_are_scoped_and_read_only(store):
    client = TestClient(create_app(store.app_path.parent))
    job = dict(company='Fixture Studio', title='Designer', url='https://jobs.smartrecruiters.com/fixture/42')
    record = dict(job=job, url=job['url'], status='needs_input', events=[])
    store.put(SCOPE, 'application', 'app:legacy', record)
    store.put('another-candidate', 'application', 'private', record)
    before = store.get(SCOPE, 'application', 'app:legacy')
    row, = client.get('/apply-deck').json()['pipeline']
    assert row['id'] == 'app:legacy' and 'finder_id' not in row
    response = client.get('/apply-deck/manual-materials', params={'application_id': row['id']})
    assert response.status_code == 200 and response.headers['cache-control'] == 'no-store'
    assert response.json()['answers']['Email'] == 'candidate@example.invalid'
    assert 'Fixture Studio' in response.json()['letter']
    assert client.get('/apply-deck/manual-materials', params={'application_id': 'private'}).status_code == 404
    assert store.get(SCOPE, 'application', 'app:legacy') == before
    assert not store.runs(SCOPE)


@pytest.mark.parametrize('url', ['https://fixture.icims.com/jobs/42', 'https://jobs.lever.co/fixture',
                                 'https://careers.example.org/apply/42'])
def test_previously_ready_manual_card_cannot_queue_a_web_fill(store, url):
    client = TestClient(create_app(store.app_path.parent))
    job = dict(company='Fixture Studio', title='Designer', ats='lever', employer_url=url, url=url)
    store.put(SCOPE, 'apply_card', 'finder-1', dict(job=job, status='ready', finder_id=1, version=1))
    assert client.get('/apply-deck').json()['pipeline'][0]['job']['web_fill_supported'] is False
    response = client.post('/apply-deck/1/decision', json=dict(action='accept', version=1))
    assert response.status_code == 409 and 'manually' in response.json()['detail']
    assert not store.runs(SCOPE)


def test_offline_worker_and_tracker(store):
    client = TestClient(create_app(store.app_path.parent))
    enqueue_prep(store, SCOPE, 1, offline=True)
    assert tick(store)[0]
    card = client.get('/apply-deck/1/detail').json()
    decision = dict(action='accept', version=card['version'], letter='Edited sample letter.')
    client.post('/apply-deck/1/decision',json=decision).raise_for_status()
    assert client.post('/apply-deck/1/decision',json=decision).status_code == 409
    assert tick(store)[0]
    assert client.get('/apply-deck/1/screenshot').content.startswith(b'\x89PNG')
    row, = client.get('/apply-deck/activity').json()['daily']
    assert row['dry_run_filled'] == 1 and row['submitted'] == 0


def test_older_freehire_job_is_resolved_once_and_cached(store):
    calls = []
    def redirect(request):
        calls.append(str(request.url))
        return httpx.Response(302, headers={'location':URL + '?utm_source=freehire.me'})
    backlog = Backlog(store, SCOPE)
    with store.db() as db:
        db.execute("""UPDATE finder_jobs SET posting=json_set(posting,'$.url','https://freehire.me/jobs/old')""")
    for _ in range(2):
        resolved = backlog.resolve(1, transport=httpx.MockTransport(redirect))
        assert resolved['ats'] == 'greenhouse' and resolved['employer_url'] == URL
    assert calls == ['https://freehire.me/api/v1/go/old']


def test_duplicate_notice_and_personal_required_override(store, monkeypatch):
    monkeypatch.setattr('career_agent.apply_deck.submit_enabled', lambda: True)
    store.put(SCOPE,'application','earlier',dict(job={'company':'Example Studio'},accepted_at='2026-05-01',
              status='dry_run_filled',events=[]))
    enqueue_prep(store,SCOPE,1)
    def schema(posting):
        form = fixture_schema(posting)
        form.fields.append(field('Do you hold a driving license?','boolean'))
        return form
    card = execute_deck(store,store.claim(),reader=schema)
    assert card['missing'] == [['Do you hold a driving license?']]
    assert deck(store,SCOPE)['cards'][0]['job']['company_history_tags'] == []
    store.put(SCOPE, 'application', 'earlier', dict(job={'company':'Example Studio'},
              submitted_at='2026-05-01', status='submitted', events=[]))
    assert deck(store,SCOPE)['cards'][0]['job']['company_history_tags'] == ['You’ve applied to this company 1 time']
    with pytest.raises(ValueError,match='required'):
        decide(store,SCOPE,1,action='accept',version=card['version'],live=True)
    with pytest.raises(ValueError, match='required'):
        decide(store,SCOPE,1,action='accept',version=card['version'],anyway=True,live=True)
    assert store.claim() is None


def test_echo_rule_and_partial_provider_failure_preserve_review(store):
    _, fake, _ = offline_services()
    letter, _, _, flags = write_materials(fake, {'company':'Example Studio','title':'Engineer',
        'description':'One example I could bring to that discussion is a reporting tool I put together.'},
        [{'id':'sample-tool','quote':'Built a sample reporting tool.'}], [])
    assert letter and any('copied from the posting' in f for f in flags)


def test_finder_yes_enqueues_once_and_save_edits_survives_reload(store):
    client = TestClient(create_app(store.app_path.parent))
    for _ in range(2):
        client.post('/finder/jobs/1/feedback', json={'feedback':'yes','note':'Good fit'}).raise_for_status()
    assert len(store.runs(SCOPE)) == 1
    card = execute_deck(store,store.claim(),reader=fixture_with_letter)
    assert 'cover_letter' not in card['files']
    client.post('/apply-deck/1/decision', json={'action':'save','version':card['version'],
                'edits':{'first':'Sample'},'letter':'A reviewed example.'}).raise_for_status()
    reloaded = client.get('/apply-deck/1/detail').json()
    assert reloaded['answers']['first']['value'] == 'Sample' and reloaded['letter'] == 'A reviewed example.'
    assert len(store.runs(SCOPE)) == 1
    accepted = decide(store,SCOPE,1,action='accept',version=reloaded['version'])
    from pypdf import PdfReader
    assert PdfReader(accepted['files']['cover_letter']).pages[0].extract_text().strip() == 'A reviewed example.'


def test_targeted_repair_and_recheck_preserve_resume_phrases():
    job = dict(company='Example Studio', title='Engineer', description='Develop analytical software.')
    quote = 'I designed a reporting tool for fictional inventory records.'
    motivation = field('Why does this role interest you?', 'textarea')
    fake = offline_services()[1]
    steps = []
    def call(step, context):
        steps.append(step.name)
        if step.name == 'draft_apply_card':
            data = fake(step,context)
            data['paragraphs'][1]['sentences'][0]['text'] = quote
            data['responses'][0]['answer'] = dict(text='I was the director.',fact_ids=[])
            return data
        if step.name == 'check_apply_card':
            failed = [u for u in context['units'] if u['local_issue']]
            assert len(failed) == 1 and failed[0]['target'] == motivation.id
            assert any(u['text'] == quote and not u['local_issue'] for u in context['units'])
            return dict(supported_indices=[u['index'] for u in context['units'] if not u['local_issue']],
                        repairs=[dict(index=failed[0]['index'],reason='Missing citation.',fact_ids=['sample-tool'],
                                      text='The analytics work interests me. I built a reporting tool for inventory.')])
        repaired, = context['units']
        assert repaired['target'] == motivation.id
        return dict(supported_indices=[repaired['index']])
    letter, answers, citations, flags = write_materials(call,job,[dict(id='sample-tool',quote=quote)],[motivation],'Example')
    assert quote in letter and not flags and answers[motivation.id].value.startswith('The analytics')
    assert steps == ['draft_apply_card','check_apply_card','recheck_apply_card']


def test_failed_recheck_keeps_editable_motivation_and_letter():
    question = field('Why does this role interest you?', 'textarea')
    job = dict(company='Example Studio',title='Engineer',description='Develop analytical software.')
    fake = offline_services()[1]
    def call(step,context):
        if step.name == 'draft_apply_card':
            data = fake(step,context)
            data['paragraphs'] = data['paragraphs'][:1]
            return data
        if step.name == 'check_apply_card':
            return dict(supported_indices=[], repairs=[dict(index=r['index'],reason='Missing evidence.',
                        text=r['text'],fact_ids=['sample-tool']) for r in context['units']])
        raise ValueError('Fixture reviewer unavailable')
    letter, answers, _, flags = write_materials(call,job,[dict(id='sample-tool',quote='Sample tool')],[question])
    assert letter.startswith('Dear Example Studio') and any('sentence 1' in msg for msg in flags)
    assert answers[question.id].value and answers[question.id].needs_review
    assert 'unavailable' in answers[question.id].reason


def test_refresh_requires_new_review_and_status_excludes_hidden(store, monkeypatch, capsys):
    from career_agent.apply_deck import main
    enqueue_prep(store,SCOPE,1,offline=True)
    card = execute_deck(store,store.claim())
    decide(store,SCOPE,1,action='accept',version=card['version'])
    finished = execute_deck(store,store.claim())
    assert finished['status'] == 'dry_run_filled'
    assert enqueue_prep(store,SCOPE,1,offline=True)['version'] == finished['version']
    queued = enqueue_prep(store,SCOPE,1,refresh=True,offline=True)
    assert queued['status'] == 'preparing' and queued['prep_run_id'] != card['prep_run_id']
    fresh = execute_deck(store,store.claim())
    assert fresh['status'] == 'ready'
    with pytest.raises(ValueError,match='changed'):
        decide(store,SCOPE,1,action='accept',version=card['version'])
    hidden = field('hidden tracking field','hidden')
    fresh['form']['fields'].append(hidden.model_dump())
    store.put(SCOPE,'apply_card','finder-1',fresh)
    monkeypatch.setenv('CAREER_DATA_DIR',str(store.app_path.parent.parent))
    monkeypatch.setattr('sys.argv',['deck','status','1','--offline'])
    main()
    summary = json.loads(capsys.readouterr().out)['cards'][0]
    assert [f['id'] for f in summary['questions']] == ['first','resume','cover_letter'] and not summary['missing']


@pytest.mark.parametrize('flags,remember', [([],False),(['--no-remember'],False),(['--remember'],True)])
def test_cli_can_save_explicit_answers_without_approving(store, monkeypatch, flags, remember):
    from career_agent.apply_deck import main
    monkeypatch.setenv('CAREER_DATA_DIR',str(store.app_path.parent.parent))
    enqueue_prep(store,SCOPE,1,offline=True)
    execute_deck(store, store.claim())
    monkeypatch.setattr('sys.argv',['deck','save','1','--offline','--edits','{"first":"Test Placeholder"}',*flags])
    main()
    assert store.get(SCOPE,'apply_card','finder-1')['answers']['first']['value'] == 'Test Placeholder'
    assert not store.claim()
    entries = store.all(SCOPE,'apply_answer')
    assert [e['answer'] for e in entries] == (['Test Placeholder'] if remember else [])


def test_uploaded_letter_satisfies_an_unmounted_alternative(store):
    form = fixture_schema(parse_posting(URL))
    form.fields.extend([field('cover_letter', 'file', file_upload=True, alternative_group='letter'),
                        field('cover_letter_text', 'textarea', alternative_group='letter')])
    path = store.app_path.parent / 'letter.pdf'
    path.write_bytes(letter_pdf('A reviewed letter.'))
    draft = Draft(answers={'first':{'value':'Example'},'resume':{}, 'cover_letter':{'value':'cover_letter'},
                           'cover_letter_text':{'value':'A reviewed letter.','reason':'Reviewed letter.'}},
                  field_coverage=1, required_fields=2, answered_required=2)
    with local_form() as (url, activity):
        result = fill_approved(form.model_copy(update={'apply_url':url}), draft, {'cover_letter':path},
                               {'cover_letter':hashlib.sha256(path.read_bytes()).hexdigest()},
                               'Example Studio', store.app_path.parent / 'result.png')
        assert result['status'] == 'dry_run_filled' and not activity
        assert [(f['id'],f['status']) for f in result['readback'][-2:]] == [
            ('cover_letter','filled'),('cover_letter_text','intentionally blank')]


TEMPLATE = 'Hello {company},\n\nRegarding {role}.\n\nRegards,\n{name}'


@pytest.mark.parametrize('enabled,voice,greeting', [
    (True, 'warm', 'Hello Example Studio team,'),
    (True, 'formal', 'Dear Example Studio hiring committee,'),
    (False, 'direct', ''),
])
def test_letter_preferences_apply_to_new_cards_and_manual_materials(store, enabled, voice, greeting):
    path = '/apply-deck/cover-letters'
    preference = {'cover_letters': enabled, 'cover_letter_voice': voice}
    with TestClient(create_app(store.app_path.parent)) as client:
        assert client.put(path, json={**preference, 'cover_letter_voice': 'unknown'}).status_code == 422
        client.put(path, json=preference).raise_for_status()
        assert client.get(path).json() == preference
        values = client.get('/profile/intake').json()['values']
        assert preference.items() <= values.items()
        enqueue_prep(store, SCOPE, 1)
        card = execute_deck(store, store.claim(), reader=fixture_with_letter)
        assert card['letter'].partition('\n')[0] == greeting
        assert card['answers']['cover_letter']['value'] == ('cover_letter' if enabled else None)
        assert client.get('/apply-deck/1/manual-materials').json()['letter'] == card['letter']


def test_posted_salary_range_respects_confirmed_floor_and_fixed_expectation(store):
    from career_agent.profile_facts import record_answer

    (store.app_path.parent / 'apply-profile.json').write_text('{}')
    record_answer(store, SCOPE, 'criteria.salary_floor', 'USD 70000')
    form = fixture_schema(parse_posting(URL)).model_copy(update={'fields': [field('Desired salary')]})

    def proposed(salary):
        profile, files, cfg = load_profile(store, SCOPE)
        answers, _ = draft_answers(store, SCOPE, form, {'company': 'Example', 'salary': salary}, profile, files, cfg)
        return answers['Desired salary'].value

    assert proposed('USD 60000–100000 year') == '85000'
    assert proposed('USD 40000–65000 year') is None
    assert proposed('') is None
    record_answer(store, SCOPE, 'application.salary_expectation', 'USD 82500')
    assert proposed('USD 60000–100000 year') == '82500 USD'


@pytest.mark.parametrize(('ats', 'question', 'expected', 'source'), [
    ('ashby', field('When would you be able to start?'), '2030-06-15', 'profile.start_date'),
    ('greenhouse', field('What is your available start date?'), '2030-06-15', 'profile.start_date'),
    ('greenhouse', field('What are your compensation expectations?'), '95000 USD', 'profile.salary_expectation'),
    ('greenhouse', field('What is your desired salary?'), '95000 USD', 'profile.salary_expectation'),
    ('ashby', field('Salary expectation', 'number', description='<p>Kindly indicate your salary expectation '
                   'in USD for full year base salary</p>'), '95000', 'profile.salary_expectation'),
])
def test_prepare_uses_saved_start_and_pay_for_employer_questions(store, ats, question, expected, source):
    from career_agent.profile_facts import record_answer

    record_answer(store, SCOPE, 'criteria.start_date', '2030-06-15')
    record_answer(store, SCOPE, 'application.salary_expectation', 'USD 95000')

    def schema(posting):
        return fixture_schema(posting).model_copy(update={'ats': ats, 'fields': [question]})

    enqueue_prep(store, SCOPE, 1)
    card = execute_deck(store, store.claim(), reader=schema)
    answer = card['answers'][question.id]
    assert (answer['value'], answer['source'], answer['needs_review']) == (expected, source, False)


def test_reopening_card_reconciles_a_changed_salary_expectation(store):
    from career_agent.applications import save_application_profile
    from career_agent.profile_facts import record_answer

    salary = field('What is your desired salary?')
    record_answer(store, SCOPE, 'criteria.salary_floor', 'USD 70000')
    record_answer(store, SCOPE, 'application.salary_expectation', 'USD 95000')

    def schema(posting):
        return fixture_schema(posting).model_copy(update={'fields': [salary]})

    enqueue_prep(store, SCOPE, 1)
    card = execute_deck(store, store.claim(), reader=schema)
    assert card['answers'][salary.id]['value'] == '95000 USD'

    save_application_profile(store, SCOPE, {'salary_expectation': {'amount': 105000, 'currency': 'USD'}})
    with TestClient(create_app(store.app_path.parent)) as client:
        def card_answer():
            return client.get('/apply-deck/1/detail').raise_for_status().json()['answers'][salary.id]

        assert card_answer()['value'] == '105000 USD'
        save_application_profile(store, SCOPE, {})
        answer = card_answer()
        assert answer['value'].isdigit() and answer['source'] == 'salary estimate' and answer['needs_review']


@pytest.mark.parametrize('kind', ['file', 'textarea', 'text'])
def test_saved_template_slots_and_edit(store, kind):
    (store.app_path.parent / 'letter-template.md').write_text(TEMPLATE)
    (store.app_path.parent / 'apply-profile.json').write_text('{"first_name":"Sample","last_name":"Applicant"}')
    with store.db() as db:
        db.execute('DELETE FROM profile_facts')
    def schema(posting):
        form = fixture_schema(posting)
        form.fields.append(field('Cover letter', kind, file_upload=kind == 'file'))
        return form
    enqueue_prep(store, SCOPE, 1)
    card = execute_deck(store, store.claim(), reader=schema)
    assert card['letter'] == 'Hello Example Studio,\n\nRegarding Engineer.\n\nRegards,\nSample Applicant'
    assert card['letter_field_ids'] == ['Cover letter'] and not card['letter_needs_review']
    answer = card['answers']['Cover letter']
    assert answer['source'] == 'letter template' and answer['value'] == ('cover_letter' if kind == 'file' else card['letter'])
    edited = decide(store, SCOPE, 1, action='save', version=card['version'], letter='My reviewed version.')
    assert edited['letter'] == 'My reviewed version.'
    assert edited['answers']['Cover letter']['value'] == ('cover_letter' if kind == 'file' else edited['letter'])
    if kind != 'file':
        long_letter = 'A reviewed paragraph.\n\n' * 90
        accepted = decide(store, SCOPE, 1, action='accept', version=edited['version'], letter=long_letter)
        assert accepted['answers']['Cover letter']['value'] == long_letter.strip()
        assert 'cover_letter' not in accepted['files']


def test_legacy_template_falls_back_to_bundled_letter(store):
    (store.app_path.parent / 'letter-template.md').write_text('{reason}\n\n{proof}')
    enqueue_prep(store, SCOPE, 1)
    card = execute_deck(store, store.claim(), reader=fixture_with_letter)
    assert card['letter'].startswith('Dear Example Studio hiring team,')
    assert card['letter_needs_review']
    assert 'legacy reason and proof slots' in card['flags'][0]


def test_empty_saved_template_leaves_the_letter_editable(store):
    (store.app_path.parent / 'letter-template.md').write_text(' ')
    enqueue_prep(store, SCOPE, 1)
    card = execute_deck(store, store.claim(), reader=fixture_with_letter)
    assert card['letter_field_ids'] and card['letter_needs_review'] and card['letter'] == ''
    assert 'empty' in card['flags'][0]


def test_template_respects_employer_letter_prohibition(store):
    (store.app_path.parent / 'letter-template.md').write_text(TEMPLATE)
    def reader(posting):
        form = fixture_with_letter(posting)
        form.fields[-1].description = 'Please do not include a cover letter.'
        return form
    enqueue_prep(store, SCOPE, 1)
    card = execute_deck(store, store.claim(), reader=reader)
    assert card['letter_needs_review'] and not card['letter']


def test_private_standard_answers_and_current_location(store):
    root = store.app_path.parent
    cfg = {'first_name': 'Example', 'location': {'city': 'Example City', 'state': 'Oregon', 'country': 'United States'},
           'standard_answers': [
               {'match': ['years.*software engineering experience'], 'answer': '0'},
               {'match': ['worked at an early[- ]stage startup'], 'answer': 'Yes'},
               {'match': ['willing to relocate', 'open to relocation'], 'answer': 'Yes',
                'note': 'Example City or Sample Harbor.'},
               {'match': ['travel'], 'answer': None, 'flag': True, 'note': 'Check the trip frequency and destinations.'},
               {'match': ['describe a project'], 'answer': None, 'flag': True, 'note': 'Pick a new project.'},
           ]}
    (root / 'apply-profile.json').write_text(json.dumps(cfg))
    prefix_options = [dict(label='Yes, occasionally', value='available'), dict(label='No', value='declined')]
    startup = field('Have you worked at an early stage startup?', 'single_select',
                    options=[*prefix_options, dict(label='YES', value='exact')])
    startup.raw_type = 'radio'
    years = field('YEARS  of software engineering experience *', 'number')
    relocation = field('Are you OPEN TO RELOCATION?', 'single_select', options=prefix_options)
    ambiguous = field('Willing to relocate?', 'single_select',
                      options=[*prefix_options, dict(label='Yes, always', value='always')])
    travel = field('Willing to travel?', 'boolean', required=False)
    project = field('Describe a project', 'textarea')
    store.put(SCOPE, 'apply_answer', memory_key(project, 'Example Studio'),
              dict(answer='Old example.', question=project.label, finder_id=88, approved_at='2026-01-01'))
    consent = field('I consent to travel', 'boolean')
    survey = field('Travel', 'single_select', options=prefix_options, survey=True, required=False)
    city, location = field('What is your current city?'), field('What is your current location?')
    def schema(posting):
        return fixture_schema(posting).model_copy(update={
            'fields': [years, startup, relocation, ambiguous, travel, project, consent, survey, city, location]})
    enqueue_prep(store, SCOPE, 1)
    card = execute_deck(store, store.claim(), reader=schema)
    a = card['answers']
    assert a[years.id]['value'] == '0' and a[startup.id]['value'] == 'exact'
    assert a[relocation.id]['value'] == 'available' and 'Sample Harbor' in a[relocation.id]['reason']
    assert a[ambiguous.id]['value'] is None and a[ambiguous.id]['needs_review']
    assert a[travel.id]['value'] is None and a[travel.id]['needs_review']
    assert a[travel.id]['reason'] == 'Needs your answer: Check the trip frequency and destinations.'
    assert a[project.id]['value'] is None and a[project.id]['source'] == 'standard answer'
    assert a[consent.id]['value'] is None and 'acknowledgement' in a[consent.id]['reason']
    assert a[survey.id]['value'] is None and not a[survey.id]['needs_review']
    assert a[city.id]['value'] == 'Example City' and a[location.id]['value'] == 'Example City, Oregon, United States'


def test_question_bank_counts_scoped_unanswered_labels_and_cli_order(store, monkeypatch, capsys):
    from career_agent.apply_deck import main
    choices = [dict(value='a', label='Weekdays'), dict(value='b', label='Weekends')]
    label = 'Preferred shift?'
    question = field(label, 'single_select', options=choices)
    memory = field('Favorite editor')
    store.put(SCOPE, 'apply_answer', memory_key(memory, 'Example Studio'),
              dict(answer='SampleEdit', question=memory.label, finder_id=8, approved_at='2026-09-01'))
    def schema(posting):
        fields = [question, field('First name', alternative_group='name'), field('Alternate name', alternative_group='name'),
                  memory, field('Hidden field', 'hidden'), field('Optional survey', survey=True, required=False)]
        if question.label == label:
            fields += [field('PREFERRED  SHIFT? *'), field('Lunch preference'), field('Optional feedback', required=False)]
        return fixture_schema(posting).model_copy(update={'fields': fields})
    enqueue_prep(store, SCOPE, 1)
    run = store.claim()
    execute_deck(store, run, reader=schema)
    execute_deck(store, run, reader=schema)
    first = store.get(SCOPE, 'question_bank', 'preferred shift?')
    assert first['count'] == 1 and first['first_seen'] == first['last_seen']
    assert first['type'] == 'single_select' and first['options'] == ['Weekdays', 'Weekends']
    with store.db() as db:
        db.execute("""INSERT INTO finder_jobs(scope,run_id,canonical_url,company_key,route,posting,created_at,status)
            SELECT scope,run_id,canonical_url||'2','second',route,json_set(posting,'$.company','Second Example Studio',
                '$.url',canonical_url||'2'),created_at,'saved' FROM finder_jobs WHERE id=1""")
    question.label = 'Preferred  SHIFT?'
    enqueue_prep(store, SCOPE, 2)
    execute_deck(store, store.claim(), reader=schema)
    store.put('different-candidate', 'question_bank', 'private', dict(label='Private example', count=99))
    monkeypatch.setenv('CAREER_DATA_DIR', str(store.app_path.parent.parent))
    monkeypatch.setattr('sys.argv', ['deck', 'questions', '--offline'])
    main()
    shift, lunch = json.loads(capsys.readouterr().out)
    assert shift['id'] == first['id'] and shift['label'] == question.label and shift['count'] == 2
    assert shift['first_seen'] == first['first_seen'] and shift['last_seen'] >= first['last_seen']
    assert shift['employer'] == 'Second Example Studio' and shift['finder_id'] == 2
    assert lunch['id'] == 'lunch preference' and lunch['count'] == 1


def test_salary_estimate_when_posting_has_no_range(store):
    from career_agent.deck_answers import ApplyProfile, draft_answers
    form = ApplicationForm(ats='greenhouse', board='test', job_id='1', title='PM', apply_url='', source_url='',
                           fields=[field('Desired salary range'), field('Desired salary number', 'number')])
    cfg = ApplyProfile(salary_policy='posting_range', salary_floor=70000,
                       salary_estimate_low=85000, salary_estimate_high=95000)
    answers, _ = draft_answers(store, SCOPE, form, dict(company='Example Studio', location='Chicago, IL'),
                               {}, {}, cfg)
    assert answers['Desired salary range'].value == 'USD 85,000–95,000'
    assert answers['Desired salary range'].needs_review and 'saved fallback' in answers['Desired salary range'].reason
    assert answers['Desired salary number'].value == '90000'
    assert answers['Desired salary number'].needs_review


def test_market_salary_uses_role_level_location_and_floor(store):
    salary = field('What are your compensation expectations?', 'number')
    form = fixture_schema(parse_posting(URL)).model_copy(update={'fields': [salary]})

    def estimate(title, location='Chicago, IL', floor=0):
        job = dict(company='Example', title=title, location=location)
        answers, _ = draft_answers(store, SCOPE, form, job, {}, {}, ApplyProfile(salary_floor=floor))
        answer = answers[salary.id]
        assert answer.needs_review and answer.source == 'salary estimate'
        assert answer.value.isascii() and answer.value.isdigit()
        return int(answer.value)

    mid = estimate('Software Engineer')
    assert estimate('Support Specialist') < mid
    assert estimate('Junior Software Engineer') < mid < estimate('Senior Software Engineer')
    assert estimate('Software Engineer', 'New York, NY') > mid
    assert estimate('Support Specialist', floor=110000) == 110000


def test_refresh_replaces_legacy_salary_ranges_and_preserves_edits():
    salary = field('Desired compensation')
    form = fixture_schema(parse_posting(URL)).model_copy(update={'fields': [salary]})
    job = dict(company='Example', title='Consultant', description='Base salary: $90k to $110k.')
    answers = {salary.id: Answer(value='$90k to $110k', source='standard answer',
                                 reason='Used the advertised pay range: $90k to $110k').model_dump()}
    refresh_profile_answers(form, job, answers, lambda: ({}, ApplyProfile(), {}))
    assert answers[salary.id]['value'] == '100000'
    answers[salary.id].update(value='107000', source='job_answer')
    refresh_profile_answers(form, job, answers, lambda: ({}, ApplyProfile(), {}))
    assert answers[salary.id]['value'] == '107000'


@pytest.mark.parametrize('question', [
    'Current salary', 'What is your expected hourly pay?', 'Are you comfortable with the listed compensation range?',
    'What is your expected salary in CAD?', 'What is your expected monthly salary?',
])
def test_salary_estimate_does_not_answer_incompatible_questions(store, question):
    form = fixture_schema(parse_posting(URL)).model_copy(update={'fields': [field(question)]})
    answers, _ = draft_answers(store, SCOPE, form, dict(company='Example', title='Engineer'), {}, {}, ApplyProfile())
    assert answers[question].value is None


def test_posting_salary_accepts_trailing_currency():
    from career_agent.deck_answers import posting_salary
    text = 'The salary range in United States of America for this position is 111,000.00 to 139,000.00 USD Annual.'
    assert '111,000.00 to 139,000.00 USD' in posting_salary({'description': text})


def test_acknowledgements_are_filled_only_when_authorized(store):
    from career_agent.ats_consent import accept_authorized_acknowledgement
    from career_agent.ats_schema import ApplicationForm, Option
    from career_agent.deck_answers import ApplyProfile, draft_answers
    certify = FormField(id='cert', name='cert', label='I have read and agree to the terms listed above.',
                        type='boolean', required=True, raw_type='checkbox')
    terms = FormField(id='terms', name='terms', label='I consent to the above terms and conditions.',
                      type='boolean', required=True, raw_type='checkbox')
    form = ApplicationForm(ats='greenhouse', board='test', job_id='1', title='Role', apply_url='', source_url='',
                           fields=[certify, terms])
    job = dict(company='Example Studio')
    cfg = ApplyProfile()
    pending, _ = draft_answers(store, SCOPE, form, job, {}, {}, cfg, authorized=False)
    assert pending['cert'].value is None and pending['terms'].value is None
    accepted, _ = draft_answers(store, SCOPE, form, job, {}, {}, cfg, authorized=True)
    assert accepted['cert'].value == accepted['terms'].value == 'Yes'
    assert accepted['cert'].source == accepted['terms'].source == 'accept authorization'
    assert accept_authorized_acknowledgement(certify) == 'certification'
    assert accept_authorized_acknowledgement(terms) == 'data_processing'


def test_required_hispanic_draft_uses_private_eeo_only_without_decline(store):
    from career_agent.ats_schema import ApplicationForm, Option
    from career_agent.deck_answers import ApplyProfile, draft_answers
    def hispanic(**kw):
        props = dict(id='h', name='hispanicOrLatino', label='Hispanic or Latino', type='single_select',
                     required=True, raw_type='select', survey=True,
                     options=[Option(label='Yes', value='Yes'), Option(label='No', value='No')])
        props.update(kw)
        return FormField(**props)
    form = ApplicationForm(ats='greenhouse', board='test', job_id='1', title='Role', apply_url='', source_url='',
                           fields=[hispanic()])
    cfg = ApplyProfile()
    profile = {'eeo': {'hispanic_or_latino': 'Yes'}}
    job = dict(company='Example Studio')
    answers, _ = draft_answers(store, SCOPE, form, job, profile, {}, cfg)
    assert answers['h'].value == 'Yes'
    with_decline = hispanic()
    with_decline.options.append(Option(label='Decline to state', value='decline'))
    form = form.model_copy(update={'fields': [with_decline]})
    answers, _ = draft_answers(store, SCOPE, form, job, profile, {}, cfg)
    assert answers['h'].value == 'decline'
    optional = hispanic(required=False)
    form = form.model_copy(update={'fields': [optional]})
    answers, _ = draft_answers(store, SCOPE, form, job, profile, {}, cfg)
    assert answers['h'].value is None


def test_load_profile_keeps_only_private_hispanic_eeo(store):
    root = store.app_path.parent
    (root / 'apply-profile.json').write_text(json.dumps(dict(
        first_name='Example', eeo={'hispanic_or_latino': 'Yes', 'gender': 'Female', 'ethnicity': 'Hispanic'})))
    profile, _, _ = load_profile(store, SCOPE)
    assert profile['eeo'] == {'hispanic_or_latino': 'Yes'}
    (root / 'apply-profile.json').write_text(json.dumps(dict(first_name='Example')))
    profile, _, _ = load_profile(store, SCOPE)
    assert profile['eeo'] == {}



def test_review_queues_approved_edits_then_exposes_missing_labels(store, monkeypatch):
    monkeypatch.setenv('MONID_API_KEY', 'fixture-only')
    monkeypatch.delenv('CAREER_ALLOW_SUBMIT', raising=False)
    client = TestClient(create_app(store.app_path.parent))
    assert client.get('/recruiters/preferences').json()['enabled'] is False
    assert client.put('/recruiters/preferences', json={'enabled': True, 'shared_background': False}).status_code == 200
    with store.db() as db:
        db.execute("UPDATE finder_jobs SET status='new',feedback=NULL")
    assert client.post('/apply-deck/prepare').json() == {'queued': 1}
    with store.db() as db:
        assert tuple(db.execute('SELECT status,feedback FROM finder_jobs').fetchone()) == ('new', None)

    def schema(posting):
        form = fixture_with_letter(posting)
        form.fields.extend([field('Why this company?', 'textarea'), field('Postal code')])
        return form

    card = execute_deck(store, store.claim(), reader=schema)
    snapshot = client.get('/apply-deck').json()
    assert not snapshot['submit_enabled']
    assert 'answers' not in snapshot['cards'][0]
    detail = client.get('/apply-deck/1/detail').json()
    assert detail['job']['description'] == 'Develop analytical software.'
    assert detail['answers']['Why this company?']['needs_review']
    assert detail['answers']['Why this company?']['value']
    assert detail['missing_labels'] == [['Postal code']]
    payload = dict(action='accept', version=card['version'], live=False, remember=False,
                   edits={'Why this company?': 'My reviewed answer.'}, letter='My reviewed letter.')
    assert client.post('/apply-deck/1/decision', json=payload).status_code == 409
    assert client.get('/recruiters').json() == []
    reply = client.post('/apply-deck/1/decision', json={**payload, 'anyway': True})
    assert reply.json() == {'status': 'filling'}
    assert client.post('/apply-deck/1/decision', json={**payload, 'anyway': True}).status_code == 409
    assert client.get("/recruiters").json() == []

    def fill(_form, draft, _files, _hashes, _company, _shot, *, authorized, **_):
        assert not authorized
        assert draft.answers['Why this company?'].value == 'My reviewed answer.'
        return {'status': 'needs_manual', 'reason': 'Required fields remain.'}

    finished = execute_deck(store, store.claim(), reader=schema, filler=fill)
    assert finished['letter'] == 'My reviewed letter.'
    result = client.get('/apply-deck/1/detail').json()
    assert result['status'] == 'needs_manual' and result['reason'] == 'Required fields remain.'
    assert result['missing_labels'] == [['Postal code']]


def test_saved_intake_distinguishes_eligibility_from_current_clearance(store):
    labels = ['Do you currently hold a security clearance?', 'Can you obtain a security clearance?',
              'Do you have the ability to obtain an active security clearance?',
              'Can you meet CJIS eligibility requirements?', 'Are you eligible for an export license?',
              'Are you available to work nights and weekends?', 'Are you able to work in our New York office?',
              'Are you willing to travel up to 25%?', 'Have you previously worked at Epic?']
    schema = fixture_schema(parse_posting(URL)).model_copy(update={'fields': [field(label, 'boolean') for label in labels]})
    profile, files, cfg = load_profile(store, SCOPE)
    answers, _ = draft_answers(store, SCOPE, schema, {'company': 'Epic'}, profile, files, cfg)
    assert [answers[label].value for label in labels] == ['No', *['Yes'] * 8]


def test_fresh_finder_settings_include_default_cities_and_past_month(store):
    from career_agent.finder.queue import saved_settings

    settings = saved_settings(store, SCOPE)
    assert settings.cities == ['Chicago, IL', 'San Francisco Bay Area', 'New York, NY']
    assert not settings.prefer_startups and settings.posted_within_days == 30


@pytest.mark.parametrize('private_answer,expected', [(None, 'Yes'), ('No', 'No')])
def test_private_standard_answers_merge_with_bundled_clearance(store, private_answer, expected):
    label = 'Can you obtain or meet a clearance requirement?'
    private = [{'match': ['^preferred first name$'], 'answer': 'Sam'}]
    if private_answer:
        private.append({'match': ['clearance requirement'], 'answer': private_answer})
    (store.app_path.parent / 'apply-profile.json').write_text(json.dumps({'use_example_answers': True, 'standard_answers': private}))
    profile, files, cfg = load_profile(store, SCOPE)
    fields = [field(label, 'boolean'), field('Do you currently hold a security clearance?', 'boolean'),
              field('Preferred first name')]
    form = fixture_schema(parse_posting(URL)).model_copy(update={'fields': fields})
    answers, _ = draft_answers(store, SCOPE, form, {'company': 'Example Studio'}, profile, files, cfg)
    assert [a.value for a in answers.values()] == [expected, 'No', 'Sam']


def test_intake_round_trip_and_manual_materials(store, monkeypatch):
    import asyncio

    root = store.app_path.parent
    monkeypatch.setenv('CAREER_DATA_DIR', str(root))
    profile_path = root / 'apply-profile.json'
    profile_path.write_text(json.dumps({'use_example_answers': True, 'first_name': 'Example', 'postal_code': '00000',
                                        'location': {'city': 'Sample City', 'state': 'IL', 'country': 'US'}}))
    for label, count in [('Do you hold a security clearance?', 20), ('Favorite tool?', 4), ('Another question?', 1)]:
        store.put(SCOPE, 'question_bank', label.casefold(), dict(label=label, count=count, type='text'))
    store.put(SCOPE, 'apply_card', 'finder-1', dict(finder_id=1, version=1, status='unsupported', reason='Manual',
        job=dict(company='Fixture Inc', title='Engineer', url='https://jobs.smartrecruiters.com/example/1',
                 ats='smartrecruiters'), form={'fields': [field('Favorite tool?').model_dump()]}, answers={}))
    original_card = store.get(SCOPE, 'apply_card', 'finder-1')

    async def check():
        app = create_app(root)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://testserver') as client:
            response = await client.get('/apply-deck/intake')
            assert response.status_code == 200 and response.headers['cache-control'] == 'no-store'
            rows = {r['id']: r['value'] for r in response.json()['answers']}
            assert rows['first_name'] == 'Example' and rows['postal_code'] == '00000'
            assert rows['rule:clearance_held'] == 'No' and rows['rule:clearance_eligible'] == 'Yes'
            assert rows['rule:office'] == 'Yes' and rows['rule:travel_amount'] == '25%'
            assert list(rows)[-2:] == ['bank:favorite tool?', 'bank:another question?']
            assert rows['bank:favorite tool?'] == ''
            for key, value in [('first_name', 'Sample'), ('location.city', 'Example City'),
                               ('rule:preferred_name', 'Sam'), ('bank:favorite tool?', 'SQL'), ('rule:clearance_held', 'No'),
                               ('template', 'Hello {company},\nI am applying for {role}.\n{name}')]:
                saved = await client.post('/apply-deck/intake', json={'id': key, 'value': value})
                assert saved.status_code == 200 and saved.json() == {'value': value}
                assert saved.headers['cache-control'] == 'no-store'
            response = await client.post('/apply-deck/intake', json={'id': 'standard_answers', 'value': 'Unavailable'})
            assert response.status_code == 422
            response = await client.post('/apply-deck/intake', headers={'Sec-Fetch-Site': 'cross-site'},
                                         json={'id': 'first_name', 'value': 'Unavailable'})
            assert response.status_code == 403
            response = await client.post('/apply-deck/intake', json={'id': 'template', 'value': '{reason}'})
            assert response.status_code == 422
            response = await client.get('/apply-deck/intake')
            rows = {r['id']: r['value'] for r in response.json()['answers']}
            assert rows['first_name'] == 'Sample' and rows['location.city'] == 'Example City'
            assert rows['rule:preferred_name'] == 'Sam' and rows['bank:favorite tool?'] == 'SQL'
            response = await client.get('/apply-deck/1/manual-materials')
            assert response.status_code == 200 and response.headers['cache-control'] == 'no-store'
            materials = response.json()
            assert materials['letter'] == 'Hello Fixture Inc,\nI am applying for Engineer.\nSample'
            assert materials['answers']['Favorite tool?'] == 'SQL'
            assert materials['answers']['Preferred first name'] == 'Sam'
            assert 'Another question?' not in materials['answers']

    asyncio.run(check())
    saved = json.loads(profile_path.read_text())
    assert saved['location'] == {'city': 'Example City', 'state': 'IL', 'country': 'US'}
    label = 'Do you have the ability to obtain an active security clearance?'
    profile, files, cfg = load_profile(store, SCOPE)
    form = fixture_schema(parse_posting(URL)).model_copy(update={'fields': [field(label, 'boolean')]})
    answers, _ = draft_answers(store, SCOPE, form, {'company': 'Example Studio'}, profile, files, cfg)
    assert answers[label].value == 'Yes'
    assert (root / 'letter-template.md').read_text().startswith('Hello {company},')
    assert store.get(SCOPE, 'apply_card', 'finder-1') == original_card


def test_deck_ranks_by_fit_within_week_and_omits_eval_no(store):
    from datetime import datetime, timedelta, timezone
    from career_agent.apply_deck import saved_ids

    today = datetime.now(timezone.utc).date()
    jobs = [(1, 'Chicago, IL', datetime.combine(today, datetime.max.time()), None),
            (2, 'New York, NY', today, 'yes'), (3, 'Chicago, IL', today - timedelta(days=1), 'yes'),
            (4, 'Chicago, IL', datetime.combine(today, datetime.min.time()), 'yes'),
            (5, 'Chicago, IL', today, 'no')]
    with store.db() as db:
        for job_id, location, posted, _ in jobs:
            job = dict(company=f'Example {job_id}', title='Engineer', location=location, posted_at=posted.isoformat(),
                       url=f'https://example.org/{job_id}')
            db.execute("""INSERT OR REPLACE INTO finder_jobs
                (id,scope,run_id,canonical_url,company_key,route,posting,created_at,status)
                VALUES (?,?,'fixture',?,?,'fixture',?,?,'saved')""",
                       (job_id, SCOPE, job['url'], job['company'], json.dumps(job), today.isoformat()))
        scores = {1: 0, 2: None, 3: 99, 4: 45, 5: 100}
        db.executemany('UPDATE finder_jobs SET overall=? WHERE id=?', [(v, k) for k, v in scores.items()])
    for job_id, _, _, label in jobs:
        if label:
            store.put(SCOPE, 'eval_label', str(job_id), {'job_id': job_id, 'label': label})
    assert saved_ids(store, SCOPE) == [3, 4, 1, 2]
    for job_id, location, posted, _ in jobs:
        store.put(SCOPE, 'apply_card', f'finder-{job_id}', dict(finder_id=job_id, status='ready', version=1,
            job=dict(company=f'Example {job_id}', title='Engineer', location=location, posted_at=posted.isoformat(),
                     overall=None)))
    snapshot = deck(store, SCOPE)
    assert [c['finder_id'] for c in snapshot['cards']] == [3, 4, 2, 1]
    assert [c['job']['overall'] for c in snapshot['cards']] == [99, 45, 25, 0]
    assert next(c for c in snapshot['pipeline'] if c['finder_id'] == 5)['status'] == 'skipped'
    with pytest.raises(ValueError, match='No evaluation label'):
        decide(store, SCOPE, 5, action='accept', version=1)
    assert store.get(SCOPE, 'eval_label', '5')['label'] == 'no'
    assert store.get(SCOPE, 'apply_card', 'finder-5')['status'] == 'ready'
    assert not store.runs(SCOPE)


def test_pipeline_uses_recorded_submission_without_promoting_dry_runs(store, monkeypatch):
    monkeypatch.delenv('CAREER_ALLOW_SUBMIT', raising=False)
    for job_id, status in [(1, 'dry_run_filled'), (2, 'submitted'), (3, 'rejected_by_user'), (4, 'needs_manual')]:
        store.put(SCOPE, 'apply_card', f'finder-{job_id}', dict(finder_id=job_id, status=status,
            accepted_at='2026-12-01', job=dict(company='Example', title='Engineer', ats='ashby')))
    store.put(SCOPE, 'application', 'older', dict(status='interview', submitted_at='2026-10-01',
        job=dict(company='Legacy', title='Intern', url='https://example.org/job')))
    snapshot = deck(store, SCOPE)
    statuses = {row['id']: row['status'] for row in snapshot['pipeline']}
    assert statuses == {'finder-1': 'dry_run_filled', 'finder-2': 'submitted',
                        'finder-3': 'rejected_by_user', 'finder-4': 'needs_manual', 'older': 'submitted'}
    assert snapshot['submit_enabled'] is False
    store.put(SCOPE, 'application', 'finder-1', dict(status='dry_run_filled', accepted_at='2026-12-01',
        job=dict(company='Example', title='Engineer')))
    store.put(SCOPE, 'apply_card', 'finder-5', dict(finder_id=5, status='ready',
        job=dict(company='Example', title='Another role')))
    pending = next(card for card in deck(store, SCOPE)['cards'] if card['finder_id'] == 5)
    assert pending['job']['company_history_tags'] == []


def test_private_apply_paths_reject_symlinked_storage(store, tmp_path):
    from career_agent.apply_deck import attachment
    from career_agent.deck_intake import save_intake

    elsewhere = tmp_path / 'other-test-data'
    elsewhere.mkdir()
    root = store.app_path.parent
    (root / 'apply-uploads').symlink_to(elsewhere, target_is_directory=True)
    (root / 'apply-profile.lock').symlink_to(elsewhere / 'lock')
    with pytest.raises(ValueError, match='symbolic link'):
        attachment(store, 1, 'Resume', b'%PDF-fixture')
    with pytest.raises(ValueError, match='symbolic link'):
        save_intake(store, SCOPE, 'first_name', 'Example')
    assert not list(elsewhere.iterdir())

    store.put(SCOPE, 'apply_card', 'finder-1', {'screenshot': '/apply-deck/1/screenshot'})
    (elsewhere / 'finder-1.png').write_bytes(b'fixture')
    (root / 'apply-screenshots').symlink_to(elsewhere, target_is_directory=True)
    client = TestClient(create_app(root))
    assert client.get('/apply-deck/1/screenshot').status_code == 404


def test_found_job_becomes_reviewable_only_after_worker_reads_public_form(store, monkeypatch):
    from career_agent.finder import queue
    from career_agent.finder.criteria import Criteria

    client = TestClient(create_app(store.app_path.parent))
    with store.db() as db:
        db.execute("UPDATE finder_jobs SET status='new', feedback=NULL")
    found = client.get('/apply-deck').json()
    assert [(j['id'], j['title']) for j in found['found_jobs']] == [(1, 'Engineer')]
    assert found['cards'] == [] and found['unprepared'] == 1

    monkeypatch.setattr(queue, 'require_live', lambda: None)
    saved = Criteria.load(Path(__file__).parents[1] / 'criteria.example.yaml').model_dump(mode='json')
    assert client.put('/finder/criteria', json=saved).status_code == 200
    saved = client.get('/finder/criteria').json()

    def discover(_store, scope, run_id, criteria):
        assert criteria.model_dump(mode='json') == saved
        with store.db() as db:
            posting = {'company':'Example Two', 'title':'Analyst', 'location':'Remote', 'url':URL.replace('/1','/2')}
            db.execute("""INSERT INTO finder_jobs (scope,run_id,canonical_url,company_key,route,posting,created_at)
                VALUES (?,?,?,'second','fixture',?,'today')""", (scope, run_id, posting['url'], json.dumps(posting)))
        return [], {'stop_reason':'target_reached'}
    monkeypatch.setattr(queue, 'run_live', discover)
    response = client.post('/finder/runs')
    assert response.status_code == 202
    assert client.get('/apply-deck').json()['finder_run'] == {'id':response.json()['id'], 'status':'queued','target_count':15,'pool_count':0}
    assert tick(store) == (True, True)
    preparing = client.get('/apply-deck').json()
    assert preparing['finder_run']['status'] == 'completed'
    pending, = preparing['cards']
    assert pending['status'] == 'preparing' and 'form' not in pending
    assert pending['finder_id'] == 2
    assert client.post('/apply-deck/2/decision', json={'action':'accept','version':pending['version']}).status_code == 409
    assert preparing['unprepared'] == 1
    assert client.post('/apply-deck/prepare').json() == {'queued':1}
    assert client.post('/apply-deck/prepare').json() == {'queued':0}
    for _ in range(2):
        execute_deck(store, store.claim(), reader=fixture_schema)
    snapshot = client.get('/apply-deck').json()
    assert snapshot['unprepared'] == 0 and len(snapshot['found_jobs']) == 2
    for ready in snapshot['cards']:
        assert ready['status'] in ('ready', 'needs_you') and ready['job']['web_fill_supported']
        detail = client.get(f"/apply-deck/{ready['finder_id']}/detail").json()
        assert detail['form']['fields'] and detail['answers']['first']['value']
    with store.db() as db:
        assert all(tuple(r) == ('new', None) for r in db.execute('SELECT status,feedback FROM finder_jobs'))
    assert store.claim() is None


@pytest.mark.parametrize('url', [
    'https://example.icims.com/jobs/42', 'https://jobs.smartrecruiters.com/example/42',
    'https://www.linkedin.com/jobs/view/42',
])
def test_public_review_preparation_leaves_manual_boards_out_of_fill(store, url):
    with store.db() as db:
        db.execute("UPDATE finder_jobs SET posting=json_set(posting,'$.url',?)", (url,))
    client = TestClient(create_app(store.app_path.parent))
    assert client.post('/apply-deck/prepare').json() == {'queued':1}
    execute_deck(store, store.claim(), reader=lambda *_: pytest.fail('Manual form reader called'))
    manual = client.get('/apply-deck/1/detail').json()
    assert manual['status'] == 'unsupported' and not manual['job']['web_fill_supported']
    assert client.post('/apply-deck/1/decision', json={'action':'accept', 'version':manual['version']}).status_code == 409
    assert store.claim() is None


def test_incomplete_stored_draft_cannot_queue_a_web_fill(store):
    client = TestClient(create_app(store.app_path.parent))
    form = fixture_schema(parse_posting(URL)).model_dump()
    store.put(SCOPE, 'apply_card', 'finder-1', {'finder_id':1, 'version':1, 'status':'ready',
        'job':{'employer_url':URL, 'company':'Example', 'title':'Engineer'}, 'form':form, 'answers':{}})
    card = client.get('/apply-deck/1/detail').json()
    assert not card['job']['web_fill_supported']
    response = client.post('/apply-deck/1/decision', json={'action':'accept', 'version':1, 'anyway':True})
    assert response.status_code == 409
    assert store.claim() is None


def axon_fields():
    options = [dict(value='1', label='Yes'), dict(value='0', label='No')]
    labels = [
        'Are you willing and able to travel up to 25%?',
        'Can you provide verification of both your identity and authorization to work in the United States, '
        'to the extent required by law?',
        'Based on the below information, would you meet the requirements for a deemed export license '
        'in order to access EAR - controlled technology?',
        'Do you have any contractual obligations, agreements, relationships, or commitments to another '
        'person or entity that would impact, impede or interfere with your ability to join Axon?',
        'Please confirm your understanding that this role requires CJIS clearance '
        '(https://www.fbi.gov/services/cjis) across all 50 states for the entire time you are employed in this role. '
        'Your selection for this role and continued employment with Axon is contingent upon maintaining this clearance.',
        'Have you ever been employed by Axon?',
    ]
    return [field(label, 'single_select', options=options).model_copy(update={'id': f'q{index}'})
            for index, label in enumerate(labels)]


def store_axon_card(store, questions):
    job = dict(company='Axon', title='Deployment Engineer II', location='Chicago', ats='greenhouse', url=URL)
    form = fixture_schema(parse_posting(URL)).model_copy(update={'fields': questions})
    answers = {f.id: Answer().model_dump() for f in questions}
    answers['q0'] = Answer(source='standard answer', reason="Needs your answer: Travel: the candidate has not decided.").model_dump()
    (store.app_path.parent / 'apply-profile.json').write_text(json.dumps(dict(
        use_example_answers=True, standard_answers=[dict(match=['travel'], answer='Up to 25%', note='Travel: up to 25% (t131u)')])))
    store.put(SCOPE, 'apply_card', 'finder-1', dict(finder_id=1, status='needs_you', version=1, job=job,
        form=form.model_dump(), answers=answers, files={}, hashes={}, letter='', offline=True))
    return job, form


@pytest.mark.parametrize('action', ['save', 'accept'])
def test_axon_answer_replay_and_cross_employer_reuse(store, action):
    questions = axon_fields()
    job, form = store_axon_card(store, questions)
    confirmed = dict(zip((f.id for f in questions), ['1', '1', '1', '0', '1', '0']))
    card, = deck(store, SCOPE)['cards']
    assert card['answers']['q0']['value'] == '1'
    assert 't131u' in card['answers']['q0']['reason']
    assert 'q0' not in card['review_question_ids']

    saved = decide(store, SCOPE, 1, action=action, version=1, edits=confirmed,
                   remember=action == 'save')
    assert saved['status'] == ('ready' if action == 'save' else 'filling')
    assert bool(store.claim()) == (action == 'accept')
    assert {f.id: saved['answers'][f.id]['value'] for f in questions} == confirmed
    assert len(store.all(SCOPE, 'apply_answer')) == 6
    if action == 'save':
        card, = deck(store, SCOPE)['cards']
        assert not card['review_question_ids']

    profile, files, cfg = load_profile(store, SCOPE)
    same_employer, _ = draft_answers(store, SCOPE, form, job, profile, files, cfg)
    assert {k: a.value for k, a in same_employer.items()} == confirmed
    assert same_employer['q0'].source == 'standard answer'
    assert all(same_employer[f.id].source == 'answer memory' for f in questions[1:])
    assert memory_key(questions[-1], 'Axon') == memory_key(
        field('Have you previously worked at Axon?', 'boolean'), 'Axon')
    assert memory_key(questions[-1], 'Axon') == memory_key(field('Are you a former employee?', 'boolean'), 'Axon')

    labels = ['Are you willing to travel up to 25%?',
              'Can you provide proof of your identity and work authorization in the United States?',
              'Are you eligible for a deemed export license?',
              'Do you have any contractual obligations that could interfere with your ability to join Other Studio?',
              'Are you a former employee?',
              'Are you willing and able to travel up to 50%?',
              'Do you currently hold an export license?',
              'Are you willing to travel up to 25%?']
    later = [field(label, 'boolean') for label in labels[:-1]]
    later.append(field(labels[-1], 'single_select', options=[
        dict(value='yes', label='Yes, including overnight travel up to 50%'), dict(value='no', label='No')])
        .model_copy(update={'id': 'qualified_travel'}))
    later_form = form.model_copy(update={'fields': later})
    later_job = {**job, 'company': 'Other Studio', 'url': URL + '2'}
    memory_only = ApplyProfile()
    drafted, _ = draft_answers(store, SCOPE, later_form, later_job, profile, files, memory_only)
    assert [a.value for a in drafted.values()] == ['Yes', 'Yes', None, None, None, None, None, None]
    assert drafted[later[2].id].needs_review
    general_contract = field(
        'Do you have any contractual obligations that would interfere with your ability to join any employer?', 'boolean')
    with store.db() as db:
        remember_answer(db, SCOPE, general_contract, job, 'No', finder_id=1, stamp=now())
        remember_answer(db, SCOPE, later[2], job, 'Yes', finder_id=1, stamp=now())
    drafted, _ = draft_answers(store, SCOPE, later_form, later_job, profile, files, memory_only)
    assert [a.value for a in drafted.values()] == ['Yes', 'Yes', 'Yes', 'No', None, None, None, None]
    assert all(drafted[f.id].source == 'answer memory' for f in later[:4])

    assert memory_key(field('I agree to the terms and conditions', 'boolean'), 'Axon', URL) is None
    assert memory_key(questions[3].model_copy(update={'description': 'I consent to a background check.'}), 'Axon', URL) is None
    former = field('Are you a former employee?', 'boolean')
    assert memory_key(former, 'Axon') != memory_key(former, 'Axon Labs')
    assert memory_key(questions[-1], 'Axon') != memory_key(field('Have you worked with Axon?', 'boolean'), 'Axon', URL)
    collaboration = field('Have you worked with this organization?', 'boolean')
    assert memory_key(collaboration, 'Axon', URL) != memory_key(collaboration, 'Other Studio', URL+'2')


def test_answer_memory_preserves_current_rules_and_eligibility_context(store):
    _, _, export, *_ = axon_fields()
    job = dict(company='Axon', title='Engineer', url=URL, location='Chicago')
    travel = field('Are you willing and able to travel up to 25%?', 'boolean')
    able = field('Are you able to travel up to 50%?', 'boolean')
    combined = field('Are you willing and able to travel up to 50%?', 'boolean')
    export = export.model_copy(update={'description': 'Eligibility is limited to US citizens.'})
    incompatible = export.model_copy(update={'id': 'new_export', 'description': 'Eligibility requires Canadian citizenship.'})
    missing_context = export.model_copy(update={'id': 'missing_context', 'description': '<p>&nbsp;</p>'})
    with store.db() as db:
        remember_answer(db, SCOPE, able, job, 'Yes', finder_id=1, stamp=now())
        remember_answer(db, SCOPE, export, job, '1', finder_id=1, stamp=now())
        remember_answer(db, SCOPE, field('Are you eligible for a deemed export license?', 'boolean'),
                        job, 'No', finder_id=1, stamp=now())
    store.put(SCOPE, 'apply_answer', label_key(travel.label.lower().rstrip('?')),
              dict(answer='No', question=travel.label, finder_id=1, approved_at=now()))
    form = fixture_schema(parse_posting(URL)).model_copy(update={
        'fields': [travel, able, combined, export, incompatible, missing_context]})
    answers, _ = draft_answers(store, SCOPE, form, job, {}, {}, ApplyProfile())
    assert [a.value for a in answers.values()] == ['No', 'Yes', None, '1', None, None]
    assert answers[incompatible.id].needs_review and answers[missing_context.id].needs_review
    cfg = ApplyProfile(standard_answers=[dict(match=['travel up to 25%'], answer='Up to 25%', flag=True)])
    answers, _ = draft_answers(store, SCOPE, form, job, {}, {}, cfg)
    assert answers[travel.id].value == 'Yes' and answers[travel.id].needs_review
    optional_travel = travel.model_copy(update={'required': False})
    stored = {travel.id: Answer(value='Yes', source='answer memory', needs_review=False).model_dump()}
    cfg = ApplyProfile(standard_answers=[dict(match=['travel up to 25%'], answer=None)])
    refresh_profile_answers(form.model_copy(update={'fields': [optional_travel]}), job, stored,
                            lambda: ({}, cfg, {}), memories=answer_memory(store, SCOPE))
    assert stored[travel.id]['value'] is None and not stored[travel.id]['needs_review']


@pytest.mark.parametrize('decision', ['accept', 'reject'])
def test_approval_remembers_edits_but_skips_guesses(store, decision):
    requirement = field('Can you meet all requirements for this role?', 'boolean')
    city = field('City', required=False)
    alerts = field('Please email me about future job openings', 'boolean', required=False)
    job, _ = store_axon_card(store, [axon_fields()[0], requirement, city, alerts])
    card, = deck(store, SCOPE)['cards']
    assert card['review_question_ids'] == [requirement.id]
    assert card['answers'][alerts.id]['needs_review']
    assert card['answers'][requirement.id]['value'] is None
    assert card['answers'][requirement.id]['needs_review']
    assert not store.all(SCOPE, 'apply_answer')
    seen = {key: card['answers'][key]['value'] for key in card['review_question_ids']}
    if decision == 'accept':
        with pytest.raises(ValueError, match='proposed answers changed'):
            decide(store, SCOPE, 1, action=decision, version=card['version'], reviewed_answers={})
        assert not store.claim()
    decide(store, SCOPE, 1, action=decision, version=card['version'],
           edits={city.id: 'Sample City', alerts.id: 'Yes', requirement.id: 'No'}, reviewed_answers=seen, remember=False)
    entries = store.all(SCOPE, 'apply_answer')
    assert {e['question']: e['answer'] for e in entries} == (
        {axon_fields()[0].label: 'Yes', city.label: 'Sample City', requirement.label: 'No'}
        if decision == 'accept' else {})
    key = memory_key(requirement, job['company'], job['url'])
    assert bool(store.get(SCOPE, 'apply_answer', key)) == (decision == 'accept')
    assert bool(store.claim()) == (decision == 'accept')


def test_review_projects_legacy_and_new_finder_assessments_without_repreparing(store):
    with store.db() as db:
        db.execute("UPDATE finder_jobs SET posting=json_set(posting, '$.description', ?) WHERE id=1",
                   ('Use SQL, Python and Kubernetes for failure analysis. Tableau is preferred.',))
    enqueue_prep(store, SCOPE, 1)
    execute_deck(store, store.claim(), reader=fixture_schema)
    legacy = dict(summary='Build dashboard reports.', criteria_checks=[
        dict(criterion='Location and remote work', met=True, source='rules'),
        dict(criterion='SQL', met=True, source='model', note='Built SQL dashboards.'),
    ])
    with store.db() as db:
        db.execute('UPDATE finder_jobs SET assessment=?,strengths=?,gaps=? WHERE id=1',
                   (json.dumps(legacy), json.dumps(['Python and Power BI experience support analytical work.']),
                    json.dumps(['No Tableau experience for this preferred skill.', 'Lacks Kubernetes and failure analysis experience.'])))
    card, = deck(store, SCOPE)['cards']
    assert card['job']['brief'] == 'Build dashboard reports.'
    required = card['job']['required_skills']
    assert [(row['label'], row['status']) for row in required] == [
        ('SQL', 'matched'), ('Python', 'matched'), ('Kubernetes', 'gap'), ('Failure analysis', 'gap')]
    assert all(row['evidence'] == 'Use SQL, Python and Kubernetes for failure analysis.' for row in required)
    assert required[0]['reason'] == 'Built SQL dashboards.'
    assert required[1]['reason'] == 'Python and Power BI experience support analytical work.'
    assert required[2]['reason'] == 'Lacks Kubernetes and failure analysis experience.'
    assert card['job']['preferred_skills'] == [
        dict(label='Tableau', status='gap', evidence='Tableau is preferred.',
             reason='No Tableau experience for this preferred skill.')]
    structured = dict(brief='Design inventory reports.', required_skills=[dict(label='SQL', status='matched')],
                      preferred_skills=[dict(label='Forecasting', status='neutral')])
    with store.db() as db:
        db.execute('UPDATE finder_jobs SET assessment=? WHERE id=1', (json.dumps(structured),))
    fresh, = deck(store, SCOPE)['cards']
    assert fresh['version'] == card['version']
    assert fresh['job']['brief'] == 'Design inventory reports.'
    sql, = fresh['job']['required_skills']
    assert sql['label'] == 'SQL' and sql['status'] == 'matched' and sql['evidence'] == required[0]['evidence']
    forecasting, = fresh['job']['preferred_skills']
    assert forecasting['label'] == 'Forecasting' and forecasting['status'] == 'neutral'
    assert 'Design inventory reports.' in forecasting['evidence']
    assert 'profile' in forecasting['reason']


def test_dossier_selects_the_matching_qualification_without_losing_long_line_context():
    from career_agent.finder.dossier import dossier

    assessment = dict(brief='Build APIs.', required_skills=[dict(label='Java', status='matched')],
                      preferred_skills=[dict(label='RAG', status='neutral')])
    posting = ('Our customers use Java.\nRequirements\n* Build JavaScript tools.\n* Maintain Java services.\n'
               'Preferred qualifications\n* ' + 'Develop and evaluate ' * 20 + 'RAG pipelines.')
    job = dossier(assessment, ['JavaScript frameworks.', 'Java backend experience (facts: experience.example.bullet).'], [], posting)
    java, = job['required_skills']
    assert java['evidence'] == 'Maintain Java services.'
    assert java['reason'] == 'Java backend experience.'
    rag, = job['preferred_skills']
    assert 'RAG pipelines.' in rag['evidence'] and len(rag['evidence']) <= 240
    assert 'profile' in rag['reason']


def test_dossier_explains_conflicting_profile_evidence_without_claiming_a_match():
    from career_agent.finder.dossier import dossier

    job = dossier({}, ['Python scripting.'], ['No production Python experience.'], 'Maintain Python services.')
    skill, = job['required_skills']
    assert skill['status'] == 'neutral'
    assert skill['evidence'] == 'Maintain Python services.'
    assert 'No production Python experience.' in skill['reason']


def test_slim_deck_reuses_prepared_detail_across_restarts_and_tracks_edits(store, monkeypatch):
    from career_agent import apply_deck

    enqueue_prep(store, SCOPE, 1, offline=True)
    execute_deck(store, store.claim())
    with monkeypatch.context() as patch:
        def unexpected(*args):
            pytest.fail('Prepared review was recomputed')

        patch.setattr(apply_deck, 'prepared_review_form', unexpected)
        patch.setattr(apply_deck, 'apply_posting_details', unexpected)
        for _ in range(2):
            client = TestClient(create_app(store.app_path.parent))
            snapshot = client.get('/apply-deck').json()
            item, = snapshot['cards']
            assert item['has_form'] and not {'form', 'answers', 'letter'} & item.keys()
            assert client.get('/apply-deck/version').json()['version'] == snapshot['version']
            assert client.get('/apply-deck/1/detail').json()['answers']['first']['value'] == 'Example'
            assert client.get('/apply-deck/999/detail').status_code == 404
    client.post('/apply-deck/1/decision', json=dict(action='save', version=item['version'],
                                                    edits={'first': 'Edited'})).raise_for_status()
    assert client.get('/apply-deck/version').json()['version'] != snapshot['version']
    assert client.get('/apply-deck/1/detail').json()['answers']['first']['value'] == 'Edited'


def test_changing_years_hides_and_restores_prepared_finder_card(store):
    client = TestClient(create_app(store.app_path.parent))
    with store.db() as db:
        db.execute("""UPDATE finder_jobs SET status='new', feedback=NULL,
                      posting=json_set(posting,'$.description','Requires 5–7 years of experience.')""")
    assert client.post('/apply-deck/prepare').json()['queued'] == 1
    execute_deck(store, store.claim(), reader=fixture_schema)
    settings = client.get('/finder/criteria?view=selections').json()
    for years, visible in [(2, False), (3, True)]:
        settings['rule_profile']['years'] = {'experience': years}
        assert client.put('/finder/criteria', json=settings).is_success
        view = client.get('/apply-deck').json()
        assert bool(view['cards']) == visible
        assert bool(view['pipeline']) == visible
        assert view['found_jobs'][0]['excluded'] != visible
    assessment = view['cards'][0]['job']['posting_level']
    assert assessment['evidence'] == '5–7 years required'
    assert client.get('/apply-deck/1/detail').json()['job']['posting_level'] == assessment


def test_review_shows_the_imported_resume_name(store):
    from career_agent.profile_facts import import_document

    pdf = Path(__file__).parent / 'fixtures/profile/resume.pdf'
    import_document(store, SCOPE, pdf.read_bytes(), 'My resume.pdf', 'resume')
    enqueue_prep(store, SCOPE, 1, offline=True)
    assert tick(store)[0]
    card = deck(store, SCOPE)['cards'][0]
    assert card['resume_source_name'] == 'My resume.pdf'
    assert card['attachments']['resume'] == Path(load_profile(store, SCOPE)[1]['resume']).name


def test_recording_upload_is_limited_to_the_requested_media_and_survives_save(store):
    import io
    import wave

    url = 'https://jobs.ashbyhq.com/example/00000000-0000-0000-0000-000000000001/application'
    with store.db() as db:
        db.execute("UPDATE finder_jobs SET posting=json_set(posting,'$.url',?) WHERE id=1", (url,))

    def schema(posting):
        return fixture_schema(posting).model_copy(update={'ats': 'ashby', 'fields': [
            field('Voice recording', 'file', file_upload=True),
            field('Video introduction', 'file', file_upload=True, required=False),
            field('Resume', 'file', file_upload=True, required=False),
        ]})

    enqueue_prep(store, SCOPE, 1)
    execute_deck(store, store.claim(), reader=schema)
    client = TestClient(create_app(store.app_path.parent))
    view = client.get('/apply-deck/1/detail').raise_for_status().json()
    assert [f.get('upload_accept') for f in view['form']['fields']] == ['.wav', '.mp4', None]
    raw = io.BytesIO()
    with wave.open(raw, 'wb') as audio:
        audio.setparams((1, 2, 8000, 0, 'NONE', ''))
        audio.writeframes(bytes(1600))

    def upload(label, data):
        return client.post('/apply-deck/1/attachment', params={'field': label}, files={'file': ('clip.wav', data)})

    clip = raw.getvalue()
    assert upload('Resume', clip).status_code == upload('Video introduction', clip).status_code == 422
    assert upload('Voice recording', clip[:48]).status_code == 422
    assert upload('Voice recording', clip[:12] + b'JUNK' + b'\xff' * 4).status_code == 422
    assert upload('Video introduction', b'\x00\x00\x00\x18ftypisom').status_code == 422
    assert upload('Voice recording', b'%PDF-wrong').status_code == 422
    token = upload('Voice recording', clip).raise_for_status().json()['token']
    saved = decide(store, SCOPE, 1, action='save', version=view['version'], edits={'Voice recording': token})
    card = decide(store, SCOPE, 1, action='accept', version=saved['version'])
    role = card['answers']['Voice recording']['value']
    path = Path(card['files'][role])
    assert card['status'] == 'filling' and not card['missing']
    assert path.suffix == '.wav' and path.read_bytes() == clip
    assert card['hashes'][role] == hashlib.sha256(clip).hexdigest()


def test_review_resume_upload_keeps_greenhouse_slot_and_hash(store):
    client = TestClient(create_app(store.app_path.parent))
    enqueue_prep(store, SCOPE, 1, offline=True)
    assert tick(store)[0]
    card = client.get('/apply-deck/1/detail').json()
    pdf = Path(__file__).parent / 'fixtures/profile/resume.pdf'
    upload = client.post('/apply-deck/1/attachment?field=resume', files={'file': ('sample.pdf', pdf.read_bytes())})
    token = upload.raise_for_status().json()['token']
    decision = dict(action='accept', version=card['version'], edits={'resume': token})
    client.post('/apply-deck/1/decision', json=decision).raise_for_status()
    assert tick(store)[0]
    saved = store.get(SCOPE, 'apply_card', 'finder-1')
    assert saved['hashes']['resume'] == hashlib.sha256(pdf.read_bytes()).hexdigest()
    assert saved['status'] == 'dry_run_filled'


def test_profile_draft_keeps_the_original_bullet_until_evidence_changes(store):
    question = 'Why this role?'
    quote = '• I reviewed inventory discrepancies with SQL.'

    def schema(posting):
        form = fixture_schema(posting)
        form.fields.append(field(question, 'textarea'))
        return form

    with store.db() as db:
        db.execute("UPDATE profile_facts SET value=?, quote=? WHERE id='sample-tool'", (json.dumps(quote), quote))
        db.execute("UPDATE finder_jobs SET posting=json_set(posting, '$.description', ?) WHERE id=1",
                   ('You will analyze inventory discrepancies.',))
    enqueue_prep(store, SCOPE, 1)
    execute_deck(store, store.claim(), reader=schema)
    answer = deck(store, SCOPE)['cards'][0]['answers'][question]
    assert answer['source'] == 'profile draft' and answer['needs_review']
    assert answer['evidence'][0]['quote'] == quote
    assert answer['value'].endswith(quote[2:])
    with store.db() as db:
        db.execute("UPDATE profile_facts SET quote='Updated work.' WHERE id='sample-tool'")
    replacement = deck(store, SCOPE)['cards'][0]['answers'][question]
    assert replacement['needs_review'] and not replacement.get('evidence')


def test_retry_approved_ashby_card_with_new_resume_and_saved_answers(store):
    from career_agent.profile_facts import import_document

    url = 'https://jobs.ashbyhq.com/example/00000000-0000-0000-0000-000000000001/application'
    with store.db() as db:
        job = json.loads(db.execute('SELECT posting FROM finder_jobs WHERE id=1').fetchone()[0])
        job.update(url=url, employer_url=url, ats='ashby')
        db.execute('UPDATE finder_jobs SET posting=?,canonical_url=? WHERE id=1', (json.dumps(job), url))

    def schema(posting):
        return fixture_schema(posting).model_copy(update={'ats': 'ashby', 'fields': [
            FormField(id='_systemfield_resume', name='_systemfield_resume', label='Resume',
                      type='file', raw_type='File', required=True, file_upload=True),
            field('Candidate note', 'textarea', required=False),
        ]})

    def missing_resume(*args, **kwargs):
        return dict(status='needs_manual', reason='Required answers are blank or approved values differ on readback.',
                    submit_clicked=False)

    enqueue_prep(store, SCOPE, 1)
    stale = execute_deck(store, store.claim(), reader=schema)
    assert stale['answers']['_systemfield_resume']['value'] is None
    decide(store, SCOPE, 1, action='accept', version=stale['version'], anyway=True,
           edits={'Candidate note': 'My saved answer.'}, letter='My saved letter.')
    failed = execute_deck(store, store.claim(), reader=schema, filler=missing_resume)
    assert failed['accepted_at'] and failed['status'] == 'needs_manual'
    resume = b'Example Candidate\nSynthetic resume for the Ashby fixture.\n'
    import_document(store, SCOPE, resume, 'resume.txt', 'resume')
    client = TestClient(create_app(store.app_path.parent))
    response = client.post('/apply-deck/1/retry')
    assert response.status_code == 202, response.json()
    assert client.post('/apply-deck/1/retry').status_code == 409
    fresh = execute_deck(store, store.claim(), reader=schema)
    assert fresh['status'] == 'ready' and fresh['accepted_at'] is None
    assert fresh['apply_run_id'] is None and not fresh['authorized_submit']
    assert fresh['answers']['Candidate note']['value'] == 'My saved answer.'
    assert fresh['letter'] == 'My saved letter.'
    assert fresh['answers']['_systemfield_resume']['value'] == 'resume'
    assert Path(fresh['files']['resume']).read_bytes() == resume
    assert not store.claim() and not store.all(SCOPE, 'submission_attempt')


def test_saved_salary_expectation_matches_an_employer_hint(store):
    from career_agent.profile_facts import record_answer

    record_answer(store, SCOPE, 'criteria.salary_floor', 'USD 70000')
    hint = '<p>Kindly indicate your salary expectation in USD for full year base salary</p>'
    fields = [
        field('Amount', 'number', description=hint),
        field('Current salary', 'number', description=hint),
        field('Other', 'number', description='Expected annual base salary (CAD)'),
    ]
    form = fixture_schema(parse_posting(URL)).model_copy(update={'fields': fields})
    job = {'company': 'Example'}

    def answers():
        profile, files, cfg = load_profile(store, SCOPE)
        return draft_answers(store, SCOPE, form, job, profile, files, cfg)[0]

    assert not any(a.value for a in answers().values())
    record_answer(store, SCOPE, 'application.salary_expectation', 'USD 95000')
    drafted = answers()
    assert drafted['Amount'].value == '95000'
    assert drafted['Amount'].source == 'profile.salary_expectation'
    assert drafted['Current salary'].value is None
    assert drafted['Other'].value is None


@pytest.mark.parametrize('outcome', ['submitted', 'submission_unconfirmed', 'dry_run_filled'])
def test_voice_uses_only_receipted_local_form_answers(store, monkeypatch, simulate_submit, outcome):
    from career_agent.applications import record_application_event
    from career_agent.submitted_voice import AGENT

    live = outcome != 'dry_run_filled'
    simulate_submit(live)
    monkeypatch.setattr('career_agent.deck_browser.RECEIPT_WAIT_S', 1)
    question = 'Describe a project.'
    draft = 'I built an analytical tool.'
    final = 'I built the report at Example Studio. Then I tested the export.'

    def schema(posting):
        form = fixture_schema(posting)
        form.fields.append(FormField(id='story', name='story', label=question, type='textarea',
                                     raw_type='textarea', required=True))
        return form

    enqueue_prep(store, SCOPE, 1)
    card = execute_deck(store, store.claim(), reader=schema)
    card['answers']['story'] = Answer(value=draft, source='model draft').model_dump()
    store.put(SCOPE, 'apply_card', 'finder-1', card)
    for text in ('An unsent edit.', final):
        card = decide(store, SCOPE, 1, action='save', edits={'story': text}, version=card['version'])
        assert not store.episodes(SCOPE, AGENT)
    decide(store, SCOPE, 1, action='accept', version=card['version'], live=live)
    assert not store.episodes(SCOPE, AGENT)

    def employer(form, *args, **kwargs):
        receipt = 'No confirmation yet.' if outcome == 'submission_unconfirmed' else None
        with local_form(narrative=True, receipt=receipt) as (local, activity):
            fresh = kwargs['verify_schema']().model_copy(update={'apply_url': local})
            result = fill_approved(fresh, *args, **{**kwargs, 'verify_schema': lambda: fresh})
            assert sorted(activity) == (sorted(['POST', 'click', final]) if live else [])
            return result

    result = execute_deck(store, store.claim(), reader=schema, filler=employer)
    assert result['status'] == outcome, result['reason']
    if outcome != 'submitted':
        assert not store.episodes(SCOPE, AGENT)
    if not live:
        return
    if outcome == 'submission_unconfirmed':
        for _ in range(2):
            record_application_event(store, SCOPE, 'finder-1', 'submitted', idempotency_key='receipt',
                                     evidence={'text': 'Mock application received.'})
    episode, = store.episodes(SCOPE, AGENT)
    assert episode['details'] == dict(answer=final, question=question, original_draft=draft,
                                      user_edited=True, category='project', company='Example Studio')
    assert not store.episodes('other', AGENT)


def test_writer_uses_only_scoped_voice_patterns_and_invalidates_reusable_answer(store):
    from career_agent.submitted_voice import AGENT, voice_examples

    question = field('Tell us about your experience testing SQL.', 'textarea')
    job = dict(company='New Studio', title='Engineer', description='Improve the internal reporting system.')
    text = 'I wrote the report. I tested the export.'
    facts = [dict(id='fact', quote=text)]
    prompts = []

    def call(step, context):
        assert all(s not in json.dumps(context) for s in ('PeachDesk', '993', 'payroll', 'Confidential'))
        if step.name == 'draft_apply_answers':
            prompts.append(context)
            return dict(responses=[dict(field_id=question.id, answer=dict(text=text, fact_ids=['fact']))])
        assert 'voice_examples' not in context
        if step.name == 'check_atomic_claims_batch':
            return dict(units=[dict(unit=i, claims=[dict(text=line, types=['plain'], basis='candidate',
                              fact_ids=['fact'], reason='Exact match.', verdict='supported')])
                               for i, line in enumerate(['I wrote the report.', 'I tested the export.'])])
        return dict(supported_indices=[0])

    def draft():
        examples = voice_examples(store, SCOPE, [question], job['company'])
        _, answers, _, _ = write_materials(call, job, facts, [question], include_letter=False,
                                            cache=(store, SCOPE), examples=examples)
        assert answers[question.id].value == text

    draft()
    draft()
    assert len(prompts) == 1 and 'voice_examples' not in prompts[0]

    def add(key, question, answer, *, topic='experience', edited=True, scope=SCOPE):
        store.episode(scope, key, topic, dict(category=topic, answer=answer, company='PeachDesk',
                      question=question, original_draft='Confidential', user_edited=edited), agent=AGENT)

    add('edited', question.label, "I'd start with payroll. Then I tested 993 rows at PeachDesk.")
    add('unchanged', question.label, 'I checked payroll.', edited=False)
    add('different', 'Describe a migration.', 'We tested payroll.')
    for i in range(52):
        add(str(i), 'Why do you want to work with SQL?', 'I like databases.', topic='motivation')
    add('other', question.label, 'I do not belong here.', scope='other')
    draft()
    draft()
    assert len(prompts) == 2
    samples = prompts[1]['voice_examples'][question.id]
    assert len(samples) == 5
    assert [row['rhythm'] for row in samples[:3]] == ["I'd … with …. Then I … at ….", 'I ….', 'We ….']
    assert samples[0]['words'] == 11
    assert prompts[0]['facts'] == prompts[1]['facts']


@pytest.mark.parametrize('label', [
    'If you select "Other," please provide details below.',
    'If Other, please provide source:',
    'If you selected Other, please share how you first learned about Example:',
])
def test_named_job_board_follows_other_only_for_automatic_source(label):
    parent = field('How did you hear about us?', 'single_select', options=[
        Option(value='x', label='Other'), Option(value='y', label='Referral')])
    child = field(label, required=False)
    form = fixture_schema(parse_posting(URL)).model_copy(update={'fields': [parent, child]})
    answers = {parent.id: Answer(source='standard answer', value='x', needs_review=False).model_dump(),
               child.id: Answer().model_dump()}
    job = dict(company='Example', url='https://www.indeed.com/jobs/1')
    resolve_follow_ups(form, answers, job=job)
    assert answers[child.id]['value'] == 'Indeed'
    answers[parent.id]['source'] = 'job_answer'
    resolve_follow_ups(form, answers, job=job)
    assert not answers[child.id]['value']
    answers[child.id] = Answer(source='job_answer', value='Newsletter').model_dump()
    resolve_follow_ups(form, answers, job=job)
    assert answers[child.id]['value'] == 'Newsletter'


@pytest.mark.parametrize('submitted', [False, True])
def test_future_verified_pool_reopens_only_dry_runs(store, submitted):
    from career_agent.finder.pool import active_ids, eligible_ids, replace_pool

    enqueue_prep(store, SCOPE, 1, offline=True)
    tick(store)
    card = store.get(SCOPE, 'apply_card', 'finder-1')
    decide(store, SCOPE, 1, action='accept', version=card['version'])
    tick(store)
    record = store.get(SCOPE, 'application', 'finder-1')
    assert record['status'] == 'dry_run_filled'
    if submitted:
        store.put(SCOPE, 'application', 'finder-1', dict(record, submitted_at=now()))
    with store.db() as db:
        assert not eligible_ids(db, SCOPE, [1])
        db.execute("INSERT INTO runs VALUES ('future',?,'completed','{}',?)", (SCOPE, now()))
        ids = eligible_ids(db, SCOPE, [1], rediscover=True)
        assert ids == (set() if submitted else {1})
        replace_pool(db, SCOPE, ids, 'future')
        assert active_ids(db, SCOPE) == ids
    if not submitted:
        tick(store)
        reopened = store.get(SCOPE, 'apply_card', 'finder-1')
        assert reopened['status'] == 'ready' and not reopened.get('accepted_at')
        assert reopened['version'] > card['version']
        assert 'dry_run_filled' in [event['status'] for event in store.get(SCOPE, 'application', 'finder-1')['events']]


def test_preparation_retry_excludes_prior_submission_attempt(store):
    def unavailable(posting):
        raise ValueError('Form unavailable.')

    enqueue_prep(store, SCOPE, 1)
    execute_deck(store, store.claim(), reader=unavailable)
    client = TestClient(create_app(store.app_path.parent))
    assert client.get('/apply-deck').json()['pipeline'][0]['can_retry_preparation']
    store.put(SCOPE, 'submission_attempt', 'finder-1', {'status': 'unconfirmed'})
    assert not client.get('/apply-deck').json()['pipeline'][0].get('can_retry_preparation')
    assert client.post('/apply-deck/1/retry').status_code == 409
    assert store.claim() is None


@pytest.mark.parametrize('ats,required,mode,optional', [
    ('greenhouse', True, 'blank', False),
    ('lever', False, 'blank', True),
    ('ashby', True, 'pdf', False),
    ('greenhouse', False, 'blank', False),
])
def test_selected_pdf_reaches_the_upload_in_dry_run(store, ats, required, mode, optional):
    from career_agent.letter_policy import LetterChoice, save_choice

    url = {'greenhouse': URL,
           'lever': 'https://jobs.lever.co/example/00000000-0000-0000-0000-000000000001',
           'ashby': 'https://jobs.ashbyhq.com/example/00000000-0000-0000-0000-000000000001'}[ats]
    with store.db() as db:
        db.execute("UPDATE finder_jobs SET posting=json_set(posting, '$.url', ?) WHERE id=1", (url,))
    original = letter_pdf('Original {name} at {company}') if mode == 'pdf' else None
    policy = save_choice(store, SCOPE, LetterChoice(mode=mode, optional=optional), pdf=original)
    def reader(posting):
        form = fixture_with_letter(posting)
        form.ats = posting.ats
        form.fields[-1].required = required
        return form
    def fill(form, draft, files, hashes, company, screenshot, **kwargs):
        assert form.ats == ats and not kwargs['authorized']
        with local_form(ats, letter_required=required) as (local, activity):
            result = fill_approved(form.model_copy(update={'apply_url': local}), draft, files, hashes,
                                   company, screenshot, offline=True)
            assert not activity
            return result
    enqueue_prep(store, SCOPE, 1)
    card = execute_deck(store, store.claim(), reader=reader)
    assert card['status'] == 'ready', card['reason']
    assert not card['letter']
    decide(store, SCOPE, 1, action='accept', version=card['version'])
    result = execute_deck(store, store.claim(), filler=fill)
    assert result['status'] == 'dry_run_filled', result['reason']
    assert not result['submit_clicked']
    row = next(row for row in result['readback'] if row['id'] == 'cover_letter')
    if required or optional:
        assert row['status'] == 'filled'
        assert row['sha256'] == hashlib.sha256(original or policy.pdf(store)).hexdigest()
    else:
        assert row['status'] == 'blank' and not row['sha256']


def test_old_edited_card_follows_choice_and_blocks_a_replaced_pdf(store):
    from career_agent.letter_policy import LetterChoice, save_choice

    enqueue_prep(store, SCOPE, 1, offline=True)
    card = execute_deck(store, store.claim())
    saved = decide(store, SCOPE, 1, action='save', version=card['version'], letter='Old letter.')
    choice = LetterChoice(mode='pdf', optional=True)
    save_choice(store, SCOPE, choice, pdf=letter_pdf('First'))
    review = deck(store, SCOPE)['cards'][0]
    assert review['letter_mode'] == 'pdf' and not review['letter']
    save_choice(store, SCOPE, choice, pdf=letter_pdf('Second'))
    with pytest.raises(ValueError, match='changed'):
        decide(store, SCOPE, 1, action='accept', version=saved['version'], reviewed_snapshot=review['review_snapshot'])
    save_choice(store, SCOPE, LetterChoice(mode='none'))
    latest = deck(store, SCOPE)['cards'][0]
    assert not latest['answers']['cover_letter']['value']
    approved = decide(store, SCOPE, 1, action='accept', version=saved['version'])
    assert 'cover_letter' not in approved['files']


def test_required_text_letter_needs_an_answer_when_only_a_pdf_was_selected(store, monkeypatch):
    from career_agent.letter_policy import LetterChoice, save_choice

    def reader(posting):
        form = fixture_schema(posting)
        form.fields.append(field('Cover letter', 'textarea'))
        return form

    monkeypatch.setattr('career_agent.apply_deck.write_materials', lambda *a, **kw: pytest.fail('drafted a letter'))
    save_choice(store, SCOPE, LetterChoice(mode='blank'))
    enqueue_prep(store, SCOPE, 1)
    execute_deck(store, store.claim(), reader=reader)
    card = deck(store, SCOPE)['cards'][0]
    assert card['missing'] == [['Cover letter']]
    assert not card['answers']['Cover letter']['value']
    decide(store, SCOPE, 1, action='save', version=card['version'], edits={'Cover letter': 'Manual response.'})
    assert deck(store, SCOPE)['cards'][0]['answers']['Cover letter']['value'] == 'Manual response.'
    save_choice(store, SCOPE, LetterChoice(mode='text', text='For {role} at {company}. {name} {why_team}'))
    card = deck(store, SCOPE)['cards'][0]
    assert card['answers']['Cover letter']['value'] == 'For Engineer at Example Studio. {name} {why_team}'
    assert not card['missing']


def test_letter_change_while_waiting_requires_review(store):
    from career_agent.autonomy import PolicyBlocked, require_dispatch
    from career_agent.letter_policy import LetterChoice, save_choice

    policy = save_choice(store, SCOPE, LetterChoice(mode='blank'))
    card = dict(letter_revision=policy.revision, authorized_submit=False)
    require_dispatch(store, SCOPE, card)
    save_choice(store, SCOPE, LetterChoice(mode='blank', optional=True))
    with pytest.raises(PolicyBlocked, match='cover letter changed'):
        require_dispatch(store, SCOPE, card)


@pytest.mark.parametrize('optional_timeout', [False, True])
def test_required_batch_survives_review_and_preserves_manual_answers(store, monkeypatch, optional_timeout):
    from contextlib import contextmanager

    from career_agent import apply_deck as deck_api
    from career_agent.providers import ProviderTimeout

    job = dict(company='Example', title='Engineer', url=URL, description='Improve reports.')
    form = fixture_schema(parse_posting(URL))
    form.fields = [field('What did you build?', 'textarea'), field('Would you move for this role?', 'boolean'),
                   field('Edit'), field('Consent to fingerprint scan?', 'boolean'), field('Transcript', 'file')]
    optional = field('Describe a project with reporting tools in one sentence.', 'textarea', required=False)
    if optional_timeout:
        form.fields.append(optional)
    answers = {f.id: Answer().model_dump() for f in form.fields}
    answers['Edit'] = Answer(value='Keep this.', source='job_answer').model_dump()
    store.put(SCOPE, 'apply_card', 'finder-1', dict(finder_id=1, status='needs_you', version=1,
              job=job, form=form.model_dump(), answers=answers))
    calls = []

    @contextmanager
    def run(*args, **kwargs):
        def propose(step, context):
            calls.append([q['label'] for q in context['questions']])
            return dict(answers=[dict(field_id=q, answer=v, ask='') for q, v in zip(
                ['1', '2'], ['I built a reporting tool.', 'Yes'], strict=True)])
        yield propose

    def timed_out(*args, **kwargs):
        raise ProviderTimeout()

    monkeypatch.setattr(deck_api, 'write_materials', timed_out)
    monkeypatch.setattr(deck_api, 'readiness', lambda **kwargs: {'ready': True})
    monkeypatch.setattr(deck_api, 'grounded_run', run)
    assert deck_api.draft_card_answers(store, SCOPE, 1)['drafted'] == 2
    assert not deck_api.draft_card_answers(store, SCOPE, 1)['draftable']
    assert calls == [['What did you build?', 'Would you move for this role?']]
    card = store.get(SCOPE, 'apply_card', 'finder-1')
    if optional_timeout:
        assert card['answers'][optional.id]['reason'] == deck_api.DRAFT_ERROR
    candidate = deck_api.review_profile(store, SCOPE)
    form = deck_api.prepared_review_form(card, job, lambda: candidate, dict)
    deck_api.complete_review(form, card, job, candidate, False)
    reviewed = card['answers']
    assert [reviewed[q]['value'] for q in calls[0]] == ['I built a reporting tool.', 'Yes']
    assert all(reviewed[q]['needs_review'] for q in calls[0])
    assert reviewed['Edit']['value'] == 'Keep this.'
    assert 'biometric' in reviewed['Consent to fingerprint scan?']['reason']
    assert 'PDF' in reviewed['Transcript']['reason']


def test_apply_fills_reviewable_eligibility_text_without_an_extra_approval(store):
    def schema(posting):
        form = fixture_schema(posting)
        form.fields.append(FormField(id='story', name='story', label='Do you hold a PMP certification?',
                                     type='textarea', raw_type='textarea', required=True))
        return form

    enqueue_prep(store, SCOPE, 1)
    execute_deck(store, store.claim(), reader=schema)
    card, = deck(store, SCOPE)['cards']
    draft = card['answers']['story']
    assert draft['needs_review'] and draft['value'] == 'Could we discuss the certification requirements for this role?'
    decide(store, SCOPE, 1, action='accept', version=card['version'], reviewed_snapshot=card['review_snapshot'],
           reviewed_answers={key: card['answers'][key]['value'] for key in card['review_question_ids']})

    def employer(form, *args, **kwargs):
        assert not kwargs['authorized']
        with local_form(narrative=True) as (url, activity):
            fresh = kwargs['verify_schema']().model_copy(update={'apply_url': url})
            result = fill_approved(fresh, *args, **{**kwargs, 'verify_schema': lambda: fresh})
            assert not activity
            return result

    result = execute_deck(store, store.claim(), reader=schema, filler=employer)
    assert result['status'] == 'dry_run_filled', result['reason']
    row = next(item for item in result['readback'] if item['id'] == 'story')
    assert row['status'] == 'filled' and row['value'] == draft['value']


def test_undo_skip_restores_card_and_removes_skip_preference(store):
    store_axon_card(store, [field('Travel')])
    client = TestClient(create_app(store.app_path.parent))
    with store.db() as db:
        before = tuple(db.execute('SELECT status,feedback,note FROM finder_jobs WHERE id=1').fetchone())
    response = client.post('/apply-deck/1/decision', json=dict(action='reject', version=1, note='Salary'))
    url = '/apply-deck/1/undo-skip?version=' + str(response.json()['undo_version'])
    assert client.post(url + '&search_id=other').status_code == 409
    assert client.post(url).json() == {'restored': True}
    assert client.post(url).status_code == 409
    assert store.get(SCOPE, 'apply_card', 'finder-1')['status'] == 'needs_you'
    with store.db() as db:
        assert tuple(db.execute('SELECT status,feedback,note FROM finder_jobs WHERE id=1').fetchone()) == before
        assert not db.execute("SELECT 1 FROM profile_facts WHERE source_kind='card_rejection' AND status='active'").fetchone()
    assert not store.all(SCOPE, 'submission_attempt')
