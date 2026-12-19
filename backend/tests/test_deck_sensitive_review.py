import pytest

from career_agent.apply_deck import decide, deck, execute_deck
from career_agent.ats_drafting import Answer
from career_agent.ats_schema import FormField, parse_posting
from career_agent.deck_offline import fixture_schema, seed
from career_agent.finder.backlog import Backlog
from career_agent.store import Store


@pytest.fixture
def store(tmp_path):
    db = Store(tmp_path / 'deck-offline')
    Backlog(db, SCOPE)
    seed(db, SCOPE)
    db.app_path.parent.joinpath('apply-profile.json').write_text('{}')
    return db


def field(label, kind='text', **kwargs):
    return FormField(id=label, name=label, label=label, type=kind, raw_type=kind, required=True, **kwargs)


SCOPE = 'synthetic'
URL = 'https://job-boards.greenhouse.io/example/jobs/1'
ASHBY = 'https://jobs.ashbyhq.com/demo/00000000-0000-0000-0000-000000000001/application'
AUTH = field('Are you legally authorized to work in the United States?', 'boolean')
SCORE = field('What was your SAT score?', 'single_select', options=[
    dict(value='a', label='1200–1399'), dict(value='b', label='1400–1600')])


def prepare(store, url, *fields, answers=None):
    posting = parse_posting(url)
    form = fixture_schema(posting).model_copy(update={
        'ats': posting.ats, 'fields': list(fields), 'locations': ['United States']})
    job = dict(company='Example Studio', title='Engineer', url=url, employer_url=url, ats=posting.ats, location='United States')
    store.put(SCOPE, 'apply_card', 'finder-1', dict(finder_id=1, status='needs_you', version=1, job=job,
        form=form.model_dump(), answers={f.id: (answers or {}).get(f.id, Answer()).model_dump() for f in fields},
        files={}, hashes={}, letter=''))
    card, = deck(store, SCOPE)['cards']
    return card


def review(card):
    return dict(version=card['version'], reviewed_snapshot=card['review_snapshot'],
                reviewed_answers={k: card['answers'][k]['value'] for k in card['review_question_ids']})


@pytest.mark.parametrize('url,question', [(URL, AUTH), (ASHBY, SCORE)])
@pytest.mark.parametrize('echo', [False, True])
def test_whole_card_cannot_approve_sensitive_choice(store, url, question, echo):
    card = prepare(store, url, question)
    payload = review(card)
    with pytest.raises(ValueError):
        decide(store, SCOPE, 1, action='accept', anyway=True, **payload,
               edits=payload['reviewed_answers'] if echo else {})
    assert not store.claim()
    assert not store.all(SCOPE, 'apply_answer')
    assert card['status'] == 'needs_you'
    assert card['missing'] == [[question.id]]
    assert payload['reviewed_answers'][question.id] is None


@pytest.mark.parametrize('source', ['choice proposal', 'model draft'])
@pytest.mark.parametrize('action', ['save', 'accept'])
def test_stored_score_echo_is_not_a_decision(store, source, action):
    card = prepare(store, ASHBY, SCORE, answers={SCORE.id: Answer(source=source, value='a')})
    payload = review(card)
    assert payload['reviewed_answers'] == {SCORE.id: 'a'}
    assert card['confirmation_ids'] == [SCORE.id]
    if action == 'accept':
        with pytest.raises(ValueError):
            decide(store, SCOPE, 1, action=action, **payload, edits={SCORE.id: 'a'})
    else:
        saved = decide(store, SCOPE, 1, action=action, version=1, remember=True, edits={SCORE.id: 'a'})
        assert saved['status'] == 'needs_you'
    assert not store.claim()
    assert not store.all(SCOPE, 'apply_answer')


@pytest.mark.parametrize('value,confirmed', [('a', [SCORE.id]), ('b', [])])
def test_confirm_or_change_score_then_approve(store, value, confirmed):
    card = prepare(store, ASHBY, SCORE, answers={SCORE.id: Answer(source='choice proposal', value='a')})
    saved = decide(store, SCOPE, 1, action='save', version=1, edits={SCORE.id: value}, confirmed_fields=confirmed)
    assert saved['status'] == 'ready'
    assert not store.all(SCOPE, 'apply_answer')
    card, = deck(store, SCOPE)['cards']
    assert not card['confirmation_ids']
    accepted = decide(store, SCOPE, 1, action='accept', **review(card))
    assert accepted['status'] == 'filling'
    assert accepted['answers'][SCORE.id]['value'] == value
    assert store.claim()
    entry, = store.all(SCOPE, 'apply_answer')
    assert entry['answer'] == ('1200–1399' if value == 'a' else '1400–1600')


def test_optional_guess_omitted_but_ordinary_choice_approved(store):
    optional = SCORE.model_copy(update={'required': False})
    ordinary = field('Would you prefer a morning interview?', 'boolean')
    card = prepare(store, URL, optional, ordinary, answers={SCORE.id: Answer(source='model draft', value='a'), ordinary.id: Answer(value='No', source='choice proposal')})
    assert card['status'] == 'ready'
    accepted = decide(store, SCOPE, 1, action='accept', **review(card))
    assert accepted['answers'][SCORE.id]['value'] is None
    assert accepted['answers'][ordinary.id]['value'] == 'No'
    assert [entry['question'] for entry in store.all(SCOPE, 'apply_answer')] == [ordinary.label]

    received = {}

    def fill(form, draft, *args, **kwargs):
        received.update({key: answer.value for key, answer in draft.answers.items() if answer.value})
        return {'status': 'dry_run_filled'}

    result = execute_deck(store, store.claim(), filler=fill)
    assert result['status'] == 'dry_run_filled'
    assert received == {ordinary.id: 'No'}


def test_one_field_cannot_confirm_another_and_skip_never_remembers(store):
    card = prepare(store, URL, AUTH, SCORE, answers={SCORE.id: Answer(source='model draft', value='a')})
    edits = {AUTH.id: 'Yes', SCORE.id: 'a'}
    with pytest.raises(ValueError):
        decide(store, SCOPE, 1, action='accept', **review(card), edits=edits, confirmed_fields=[AUTH.id])
    assert not store.claim()
    assert not store.all(SCOPE, 'apply_answer')
    result = decide(store, SCOPE, 1, action='reject', **review(card), edits=edits, note='Pass')
    assert result['status'] == 'rejected_by_user'
    assert not store.claim()
    assert not store.all(SCOPE, 'apply_answer')


def test_authorization_profile_fact_needs_no_extra_confirmation(store):
    prepare(store, URL, AUTH)
    store.app_path.parent.joinpath('apply-profile.json').write_text('{"work_authorized_us":true}')
    card, = deck(store, SCOPE)['cards']
    assert card['status'] == 'ready'
    assert not card['confirmation_ids']
    accepted = decide(store, SCOPE, 1, action='accept', **review(card))
    assert accepted['answers'][AUTH.id]['value'] == 'Yes'


def test_stored_text_score_cannot_be_echoed_or_bypass_snapshot(store):
    score = field('Standardized test score')
    card = prepare(store, ASHBY, score, answers={score.id: Answer(source='model draft', value='1500')})
    with pytest.raises(ValueError):
        decide(store, SCOPE, 1, action='accept', version=1, edits={score.id: ' 1500 '}, anyway=True)
    with pytest.raises(ValueError):
        decide(store, SCOPE, 1, action='accept', **{**review(card), 'reviewed_snapshot': '0' * 64},
               edits={score.id: '1500'}, confirmed_fields=[score.id])
    assert not store.claim()
    assert not store.all(SCOPE, 'apply_answer')
    accepted = decide(store, SCOPE, 1, action='accept', **review(card), edits={score.id: '1420'})
    assert accepted['answers'][score.id]['value'] == '1420'
    assert [row['answer'] for row in store.all(SCOPE, 'apply_answer')] == ['1420']


def test_work_authorization_does_not_prove_specific_citizenship(store):
    status = field('What is your current Right to Work status?', 'single_select', options=[
        dict(value='us', label='US Citizen'), dict(value='none', label='No Current Work Authorization')])
    prepare(store, URL, status)
    store.app_path.parent.joinpath('apply-profile.json').write_text(
        '{"work_authorized_us":true,"needs_sponsorship":false}')
    card, = deck(store, SCOPE)['cards']
    assert card['answers'][status.id]['value'] == 'us'
    assert card['status'] == 'needs_you'
    with pytest.raises(ValueError):
        decide(store, SCOPE, 1, action='accept', **review(card))
    assert not store.claim()
    assert not store.all(SCOPE, 'apply_answer')
    accepted = decide(store, SCOPE, 1, action='accept', **review(card),
                      edits={status.id: 'us'}, confirmed_fields=[status.id])
    assert accepted['status'] == 'filling'


@pytest.mark.parametrize('question,source,value', [
    (field('Current or most recent job title'), 'work history proposal', 'Engineer'),
    (field('Role'), 'work history proposal', 'Engineer'),
    (field('Have you previously worked for Example Studio?', 'boolean'), 'choice proposal', 'No'),
    (field('Expected annual compensation'), 'salary proposal', '95000'),
    (field('Your selection', 'boolean', description='Are you a citizen?'), 'model draft', 'No'),
    (field('Do you have any criminal convictions?', 'boolean'), 'choice proposal', 'No'),
    (field('Identity', 'single_select', survey=True, options=[dict(label='Decline', value='d')]),
     'job_answer', 'd'),
])
def test_unconfirmed_provenance_cannot_be_echoed_as_fact(store, question, source, value):
    reason = 'Required survey decline option.' if question.survey else 'Proposed answer'
    answer = Answer(value=value, source=source, reason=reason, needs_review=False)
    card = prepare(store, URL, question, answers={question.id: answer})
    edits = {question.id: value}
    with pytest.raises(ValueError, match='Complete required fields'):
        decide(store, SCOPE, 1, action='accept', anyway=True, edits=edits, **review(card))
    assert not store.claim()
    assert not store.all(SCOPE, 'apply_answer')
    assert card['confirmation_ids'] == [question.id]
    accepted = decide(store, SCOPE, 1, action='accept', edits=edits, confirmed_fields=[question.id], **review(card))
    assert accepted['answers'][question.id]['source'] == 'job_answer'


@pytest.mark.parametrize('question', [
    field('Employment history: Company name'),
    field('Start date', section='Work Experience'),
    field('Details').model_copy(update={'name': 'previousEmployer'}),
    field('Have you ever been employed by us?', 'boolean'),
    field('Are you a former employee?', 'boolean'),
    field('Choose', 'boolean', section='Equal Employment Opportunity'),
    field('Gender', 'boolean'),
    field('Do you require sponsorship?', 'boolean'),
    field('Are you subject to a non-compete?', 'boolean'),
    field('Desired hourly pay'),
    field('Result', 'single_select', options=[dict(value='a', label='Permanent resident')]),
    field('ACT composite'),
])
def test_required_personal_fact_never_allows_missing_override(store, question):
    card = prepare(store, URL, question)
    with pytest.raises(ValueError, match='Complete required fields'):
        decide(store, SCOPE, 1, action='accept', anyway=True, **review(card))
    assert card['answers'][question.id]['value'] is None
    assert card['missing'] == [[question.id]]
    assert not store.claim()
    assert not store.all(SCOPE, 'apply_answer')


def test_conflicting_sponsorship_requires_a_decision_then_replays(store):
    from career_agent.deck_answers import remember_answer
    from career_agent.deck_api import Decision
    from career_agent.store import now

    sponsor = field('Will you now or in the future require visa sponsorship?', 'boolean')
    prepare(store, URL, sponsor)
    job = store.get(SCOPE, 'apply_card', 'finder-1')['job']
    store.app_path.parent.joinpath('apply-profile.json').write_text('{"needs_sponsorship":true}')
    with store.db() as db:
        remember_answer(db, SCOPE, sponsor, job, 'No', finder_id=1, stamp=now(), country='United States')
    card, = deck(store, SCOPE)['cards']
    assert card['answers'][sponsor.id]['source'] == 'eligibility proposal'
    payload = Decision(action='accept', anyway=True, **review(card))
    with pytest.raises(ValueError, match='Complete required fields'):
        decide(store, SCOPE, 1, **payload.model_dump())
    assert not store.claim()
    payload.edits = {sponsor.id: 'No'}
    payload.confirmed_fields = [sponsor.id]
    assert decide(store, SCOPE, 1, **payload.model_dump())['status'] == 'filling'
    replay = prepare(store, URL, sponsor)
    assert replay['answers'][sponsor.id]['value'] == 'No'
    assert not replay['confirmation_ids']


def test_workday_resume_requires_explicit_experience_range(store):
    question = field('Years of industry experience', 'single_select', options=[dict(value='a', label='1–3 years')])
    prepare(store, URL, question, answers={question.id: Answer(value='a', source='profile.experience_years')})
    stored = store.get(SCOPE, 'apply_card', 'finder-1')
    stored['form']['ats'] = 'workday'
    stored['status'] = 'awaiting_answer'
    store.put(SCOPE, 'apply_card', 'finder-1', stored)
    card, = deck(store, SCOPE)['cards']
    with pytest.raises(ValueError, match='experience range'):
        decide(store, SCOPE, 1, action='save', **review(card))
    assert store.get(SCOPE, 'apply_card', 'finder-1')['status'] == 'awaiting_answer'
    resumed = decide(store, SCOPE, 1, action='save', **review(card),
                     edits={question.id: 'a'}, confirmed_fields=[question.id])
    assert resumed['status'] == 'filling'


def test_advertised_range_is_not_a_confirmed_salary_expectation(store):
    salary = field('What annual compensation range are you hoping for in this role?')
    prepare(store, URL, salary)
    stored = store.get(SCOPE, 'apply_card', 'finder-1')
    stored['job']['salary'] = 'USD 120000–160000/year'
    store.put(SCOPE, 'apply_card', 'finder-1', stored)
    card, = deck(store, SCOPE)['cards']
    assert card['answers'][salary.id]['value']
    assert card['confirmation_ids'] == [salary.id]
    with pytest.raises(ValueError, match='Complete required fields'):
        decide(store, SCOPE, 1, action='accept', anyway=True, **review(card))
    assert not store.claim()


def test_ordinary_blank_override_after_sensitive_decisions(store):
    title = field('Most recent job title')
    past = field('Have you worked here before?', 'boolean')
    city = field('City')
    card = prepare(store, URL, title, past, city, answers={title.id: Answer(
        source='work history proposal', value='Engineer')})
    payload = dict(action='accept', anyway=True, confirmed_fields=[title.id],
                   edits={title.id: ' Engineer '}, **review(card))
    with pytest.raises(ValueError, match='Complete required fields'):
        decide(store, SCOPE, 1, **payload)
    assert not store.claim()
    payload['edits'][past.id] = 'No'
    accepted = decide(store, SCOPE, 1, **payload)
    assert accepted['status'] == 'filling'
    assert accepted['missing'] == [[city.id]]


TOOLS = field('Have you used automated test tools?', 'boolean')
CURRENT_AGE = field('Are you currently 18 years old or older?', 'boolean')
REMOTE = field('Have you worked remotely before?', 'boolean')
AGE = field('Are you at least 18 years old?', 'boolean')


@pytest.mark.parametrize('question', [
    TOOLS,
    CURRENT_AGE,
    REMOTE,
    field('Are you now at least eighteen years old?', 'boolean'),
    field('Will you be at least 21 years old by your start date?', 'boolean'),
    field('Will you be 18 or older on your first day?', 'boolean'),
    field('Can you confirm that you are currently over 18?', 'boolean'),
    field('Are you, as of today, at least 18 years old?', 'boolean'),
    field('Will you, on your start date, be 18 years old?', 'boolean'),
    field('Are you already 18?', 'boolean'),
    field('Are you aged 18 or above?', 'boolean'),
    field('Have you already turned 18?', 'boolean'),
    field('Are you currently a minor?', 'boolean'),
    field('Have you ever worked remotely?', 'boolean'),
    field('Did you work nights in your last job?', 'boolean'),
    field('Have you been working remotely?', 'boolean'),
    field('Do you have prior remote experience?', 'boolean'),
    field('Do you have experience working remotely?', 'boolean'),
    field('Have you led distributed teams?', 'boolean'),
    field('Choose', 'boolean', control_id='haveYouWorkedRemotely'),
    field('Have you used Python for at least 18 years?', 'boolean'),
    field('Do you have 18+ years building software?', 'boolean'),
    field('Have you managed teams of over 18?', 'boolean'),
    field('Have you ever used Selenium?', 'boolean'),
    field('Have you previously used Playwright?', 'boolean'),
    field('Ever used Excel?', 'boolean'),
    field('Tell us about the tools you used', 'text'),
    field('Prior use of Jira?', 'boolean'),
    field('Did you use SQL in production?', 'boolean'),
    field('Do you have experience using Jira?', 'boolean'),
    field('Choose', 'boolean', control_id='haveYouUsedPython'),
    AGE,
    field('Are you 18+ years old?', 'boolean'),
    field('Are you 18+years old?', 'boolean'),
    field('Are you≥18?', 'boolean'),
    field('18 + yrs old?', 'boolean'),
    field('Are you >=18?', 'boolean'),
    field('≥ 21?', 'boolean'),
    field('Are you at least eighteen years?', 'boolean'),
    field('21 or older?', 'boolean'),
    field('Will you be 18 yrs by your start date?', 'boolean'),
    field('Are you eighteen plus years old?', 'boolean'),
    field('Will you be sixteen by your start date?', 'boolean'),
    field('Are you twenty-one or older?', 'boolean'),
    field('Are you under 18?', 'boolean'),
    field('Are you 18+?', 'boolean'),
    field('Are you 18 years or older?', 'boolean'),
    field('Choose', 'boolean', control_id='18Plus'),
    field('Have you reached the age of majority?', 'boolean'),
    field('Are you old enough to work here?', 'boolean'),
    field('Can you legally be hired in this location?', 'boolean'),
    field('Do you have legal permission to take this job?', 'boolean'),
    field('Please confirm', 'boolean', section='Minimum working age'),
    field('Please confirm', 'boolean', description='<p>Applicants must be at least eighteen.</p>'),
    field('Choose', 'boolean').model_copy(update={'name': 'isOver18'}),
    field('Choose', 'boolean', data_qa='minimumAgeRequirement'),
])
def test_age_or_work_history_requires_a_personal_decision(store, question):
    card = prepare(store, URL, question)
    payload = review(card)
    with pytest.raises(ValueError):
        decide(store, SCOPE, 1, action='accept', anyway=True, **payload)
    assert payload['reviewed_answers'] == {question.id: None}
    assert card['missing'] == [[question.id]]
    current, = deck(store, SCOPE)['cards']
    assert current['status'] == 'needs_you'
    assert not store.claim()
    assert not store.all(SCOPE, 'apply_answer')


@pytest.mark.parametrize('value', ['Yes', 'No'])
@pytest.mark.parametrize('question', [AGE, TOOLS, CURRENT_AGE, REMOTE])
def test_human_can_answer_age_or_work_history(store, value, question):
    card = prepare(store, URL, question)
    accepted = decide(store, SCOPE, 1, action='accept', edits={question.id: value}, **review(card))
    assert accepted['answers'][question.id]['value'] == value
    assert store.claim()


@pytest.mark.parametrize('value', ['Yes', 'No'])
@pytest.mark.parametrize('question', [TOOLS, AGE, CURRENT_AGE, REMOTE, field('Are you 18+ years old?', 'boolean')])
def test_age_or_work_history_proposal_requires_confirmation(store, value, question):
    proposal = Answer(source='choice proposal', value=value)
    card = prepare(store, URL, question, answers={question.id: proposal})
    payload = review(card)
    assert payload['reviewed_answers'] == {question.id: value}
    assert card['confirmation_ids'] == [question.id]
    payload['edits'] = {question.id: value}
    with pytest.raises(ValueError):
        decide(store, SCOPE, 1, action='accept', anyway=True, **payload)
    current, = deck(store, SCOPE)['cards']
    assert current['status'] == 'needs_you'
    assert not store.claim()
    assert not store.all(SCOPE, 'apply_answer')
    accepted = decide(store, SCOPE, 1, action='accept', confirmed_fields=[question.id], **payload)
    assert accepted['status'] == 'filling'
    assert store.claim()


@pytest.mark.parametrize('label', [
    'Would you use automated test tools?',
    'Would you prefer to work remotely?',
    'Are you currently willing to work with children under 18?',
    'Are you comfortable working with children age 18 or younger?',
    'Are you willing to work with children under 18 years of age?',
    'Is your equipment currently 18 years old or older?',
    'Are you currently available for 18 months?',
    'Are you willing to commit to at least 18 years?',
    'Is Python used by your team?',
    'Are you available at least 18 hours per week?',
    'Is your computer 18 years old?',
    'Do you teach students 18 or older?',
    'Is your child at least eighteen?',
])
def test_unanswered_choice_does_not_invent_a_negative(store, label):
    card = prepare(store, URL, field(label, 'boolean', control_id='18'))
    assert card['answers'][label]['value'] is None
    assert card['missing'] == [[label]]
    decide(store, SCOPE, 1, action='accept', edits={label: 'Yes'}, **review(card))
    assert store.claim()


def test_workflow_draft_requires_personal_confirmation(store):
    question = field('Describe a workflow you built.', 'textarea')
    draft = Answer(source='model draft', value='I built a reporting workflow.')
    card = prepare(store, URL, question, answers={question.id: draft})
    assert card['confirmation_ids'] == [question.id]
    payload = review(card)
    with pytest.raises(ValueError):
        decide(store, SCOPE, 1, action='accept', edits=payload['reviewed_answers'], **payload)
    assert not store.claim()
    decide(store, SCOPE, 1, action='accept', edits=payload['reviewed_answers'],
           confirmed_fields=[question.id], **payload)
    assert store.claim()


@pytest.mark.parametrize('label', [
    'Please select your overall grade point average (GPA).',
    'Please select your field of study.',
    'What time zone are you in?',
    'Do you currently live in the metro area?',
    'Are you willing to relocate for this position?',
    'Are you willing to travel 25% of the time?',
    'Can you perform the essential functions of this role?',
    'Are you comfortable working in a hybrid format?',
    'Are you comfortable working with engineering teams?',
])
def test_unverified_personal_choices_cannot_default_to_an_employer_option(store, label):
    question = field(label, 'single_select', options=[
        dict(value='a', label='Yes'), dict(value='b', label='No')])
    card = prepare(store, URL, question)
    assert card['answers'][label]['value'] is None
    assert card['missing'] == [[label]]
    with pytest.raises(ValueError, match='choosing or confirming'):
        decide(store, SCOPE, 1, action='accept', anyway=True, **review(card))
    assert not store.claim()


def test_unknown_menu_does_not_default_to_first_option(store):
    question = field('When could you start?', 'single_select', options=[
        dict(value='a', label='Tomorrow'), dict(value='b', label='Next week')])
    card = prepare(store, URL, question)
    assert card['answers'][question.id]['value'] is None
    assert card['missing'] == [[question.id]]


def test_interview_rules_and_drafts_are_editable_and_distinct(store):
    import json

    path = store.app_path.parent / 'apply-profile.json'
    path.write_text(json.dumps({'answer_preferences': {'willing_any_location': True, 'draft_unverified': True},
                                'eeo': {'gender': 'Female'}}))
    gender = field('Gender', 'single_select', survey=True, options=[
        dict(label='Woman', value='w'), dict(label='Man', value='m'), dict(label='Decline', value='d')])
    office = field('Are you willing to work in the office?', 'boolean')
    skill = field('Have you worked for Example Studio?', 'boolean')
    card = prepare(store, URL, gender, office, skill)
    assert not card['missing']
    assert set(card['review_question_ids']) == {gender.id, office.id, skill.id}
    answers = card['answers']
    assert answers[gender.id]['source'] == 'profile.interview'
    assert answers[gender.id]['value'] == 'w'
    assert answers[office.id]['source'] == 'standing rule'
    assert answers[office.id]['value'] == 'Yes'
    assert answers[skill.id]['source'] == 'review draft'
    assert answers[skill.id]['needs_review'] and answers[skill.id]['reason']
    decide(store, SCOPE, 1, action='save', version=1, edits={gender.id: 'm', office.id: 'No'})
    saved, = deck(store, SCOPE)['cards']
    assert saved['answers'][office.id]['value'] == 'No'
    assert saved['answers'][gender.id]['source'] == 'job_answer'
    other = prepare(store, ASHBY, gender, office)
    assert other['answers'][gender.id]['value'] == 'm'
    assert other['answers'][office.id]['value'] == 'No'


def test_review_recomputes_preferences_and_preserves_explicit_edits(store):
    path = store.app_path.parent / 'apply-profile.json'
    path.write_text('{"answer_preferences":{"draft_unverified":true,"agree_acknowledgements":true}}')
    project = field('Have you worked for Example Studio?', 'boolean')
    consent = field('Do you consent to a background check?', 'boolean')
    card = prepare(store, URL, project, consent)
    assert not card['missing']
    path.write_text('{"answer_preferences":{"draft_unverified":false,"agree_acknowledgements":false}}')
    updated, = deck(store, SCOPE)['cards']
    assert not updated['answers'][project.id]['value']
    assert not updated['answers'][consent.id]['value']
    with pytest.raises(ValueError, match='changed'):
        decide(store, SCOPE, 1, action='accept', **review(card))
    assert not store.claim()


def test_review_approval_does_not_teach_guesses_as_facts(store):
    path = store.app_path.parent / 'apply-profile.json'
    path.write_text('{"answer_preferences":{"draft_unverified":true}}')
    question = field('Have you ever worked for Example Studio?', 'boolean')
    card = prepare(store, URL, question)
    assert card['answers'][question.id]['value'] == 'No'
    assert card['answers'][question.id]['source'] == 'review draft'
    approved = decide(store, SCOPE, 1, action='accept', **review(card))
    assert approved['answers'][question.id]['needs_review']
    assert not store.all(SCOPE, 'apply_answer')


def test_standing_travel_preference_overrides_inference_but_not_residence_or_edits(store):
    from career_agent.apply_deck import apply_answer_rules, review_profile

    path = store.app_path.parent / 'apply-profile.json'
    path.write_text('{"answer_preferences":{"willing_any_location":true}}')
    travel = field('Are you willing to travel up to 50%?', 'boolean')
    residence = field('Are you located nearby and able to commute?', 'boolean')
    weekend = field('Can you work weekends?', 'boolean')
    form = fixture_schema(parse_posting(URL)).model_copy(update={'fields': [travel, residence, weekend]})
    answers = {f.id: Answer(value='No', source='profile.ai', needs_review=False).model_dump() for f in form.fields}
    answers[weekend.id]['source'] = 'job_answer'
    apply_answer_rules(form, dict(company='Example'), answers, review_profile(store, SCOPE), False)
    assert answers[travel.id]['value'] == 'Yes'
    assert answers[travel.id]['source'] == 'standing rule'
    assert answers[residence.id]['value'] == answers[weekend.id]['value'] == 'No'


def test_specific_experience_evidence_beats_the_general_draft(store):
    from career_agent.apply_deck import apply_answer_rules, review_profile

    path = store.app_path.parent / 'apply-profile.json'
    path.write_text('{"answer_preferences":{"draft_unverified":true}}')
    language = field('Are you proficient in Spanish?', 'boolean')
    form = fixture_schema(parse_posting(URL)).model_copy(update={'fields': [language]})
    prior = Answer(source='experience draft', value='Yes', reason='Check your fluency.',
                   evidence=[{'quote': 'Presented to clients in Spanish.'}])
    answers = {language.id: prior.model_dump()}
    apply_answer_rules(form, dict(company='Example'), answers, review_profile(store, SCOPE), False)
    assert answers[language.id] == dict(prior.model_dump(), source='review draft', needs_review=True)
