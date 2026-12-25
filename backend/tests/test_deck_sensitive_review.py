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


@pytest.mark.parametrize('url,question,value', [(URL, AUTH, 'Yes'), (ASHBY, SCORE, 'a')])
def test_missing_evidence_requires_an_explicit_answer(store, url, question, value):
    card = prepare(store, url, question)
    payload = review(card)
    assert card['missing'] == [[question.id]]
    assert payload['reviewed_answers'][question.id] is None
    with pytest.raises(ValueError, match='Complete required fields'):
        decide(store, SCOPE, 1, action='accept', **payload)
    assert not store.claim()
    accepted = decide(store, SCOPE, 1, action='accept', edits={question.id: value}, **payload)
    assert accepted['answers'][question.id]['value'] == value


def test_optional_guesses_do_not_reach_fill(store):
    optional = SCORE.model_copy(update={'required': False})
    ordinary = field('Would you prefer a morning interview?', 'boolean')
    card = prepare(store, URL, optional, ordinary, answers={
        SCORE.id: Answer(source='model draft', value='a'), ordinary.id: Answer(value='No', source='choice proposal')})
    assert card['missing'] == [[ordinary.id]]
    accepted = decide(store, SCOPE, 1, action='accept', **review(card), edits={ordinary.id: 'Yes'})
    assert accepted['answers'][SCORE.id]['value'] is None
    assert accepted['answers'][ordinary.id]['value'] == 'Yes'

    received = {}

    def fill(form, draft, *args, **kwargs):
        received.update({key: answer.value for key, answer in draft.answers.items() if answer.value})
        return {'status': 'dry_run_filled'}

    result = execute_deck(store, store.claim(), filler=fill)
    assert result['status'] == 'dry_run_filled'
    assert received == {ordinary.id: 'Yes'}


def test_skip_never_remembers(store):
    card = prepare(store, URL, AUTH, SCORE, answers={SCORE.id: Answer(source='model draft', value='a')})
    edits = {AUTH.id: 'Yes', SCORE.id: 'a'}
    result = decide(store, SCOPE, 1, action='reject', **review(card), edits=edits, note='Pass')
    assert result['status'] == 'rejected_by_user'
    assert not store.claim()
    assert not store.all(SCOPE, 'apply_answer')


def test_authorization_profile_fact_needs_no_extra_confirmation(store):
    prepare(store, URL, AUTH)
    store.app_path.parent.joinpath('apply-profile.json').write_text('{"work_authorized_us":true}')
    card, = deck(store, SCOPE)['cards']
    assert card['status'] == 'ready'
    accepted = decide(store, SCOPE, 1, action='accept', **review(card))
    assert accepted['answers'][AUTH.id]['value'] == 'Yes'


def test_stored_text_score_is_removed_and_user_edits_need_a_current_snapshot(store):
    score = field('Standardized test score')
    card = prepare(store, ASHBY, score, answers={score.id: Answer(source='model draft', value='1500')})
    assert card['answers'][score.id]['value'] is None
    assert card['missing'] == [[score.id]]
    with pytest.raises(ValueError):
        decide(store, SCOPE, 1, action='accept', **{**review(card), 'reviewed_snapshot': '0' * 64},
               edits={score.id: '1500'})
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
    assert card['answers'][status.id]['needs_review']
    assert card['missing'] == [[status.id]]
    assert card['answers'][status.id]['value'] is None
    accepted = decide(store, SCOPE, 1, action='accept', **review(card), edits={status.id: 'us'})
    assert accepted['answers'][status.id]['value'] == 'us'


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
    edits = {question.id: card['answers'][question.id]['value']}
    assert card['answers'][question.id]['needs_review']
    if question.description or 'convictions' in question.label:
        assert edits[question.id] is None
        with pytest.raises(ValueError, match='Complete required fields'):
            decide(store, SCOPE, 1, action='accept', **review(card))
        assert not store.claim()
        return
    accepted = decide(store, SCOPE, 1, action='accept', edits=edits, **review(card))
    assert accepted['answers'][question.id]['needs_review']
    assert not store.all(SCOPE, 'apply_answer')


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
def test_unverified_facts_are_flagged(store, question):
    card = prepare(store, URL, question)
    assert card['answers'][question.id]['needs_review']
    assert question.id in card['review_question_ids']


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
    payload.edits = {sponsor.id: 'No'}
    assert decide(store, SCOPE, 1, **payload.model_dump())['status'] == 'filling'
    replay = prepare(store, URL, sponsor)
    assert replay['answers'][sponsor.id]['value'] == 'No'


def test_workday_resume_accepts_reviewed_experience_range(store):
    question = field('Years of industry experience', 'single_select', options=[dict(value='a', label='1–3 years')])
    prepare(store, URL, question, answers={question.id: Answer(value='a', source='profile.experience_years')})
    stored = store.get(SCOPE, 'apply_card', 'finder-1')
    stored['form']['ats'] = 'workday'
    stored['status'] = 'awaiting_answer'
    store.put(SCOPE, 'apply_card', 'finder-1', stored)
    card, = deck(store, SCOPE)['cards']
    resumed = decide(store, SCOPE, 1, action='save', **review(card))
    assert resumed['status'] == 'filling'


@pytest.mark.parametrize('url, prompt, kind', [
    (URL, 'What are your salary requirements?', 'text'),
    (ASHBY, 'Expected compensation', 'number'),
])
def test_recalled_pay_is_reviewed_without_losing_the_saved_amount(store, url, prompt, kind):
    from career_agent.deck_answers import remember_answer
    from career_agent.store import now

    salary = field(prompt, kind)
    with store.db() as db:
        remember_answer(db, SCOPE, salary, dict(company='Example Studio', employer_url=url),
                        '95000', finder_id=1, stamp=now())
    card = prepare(store, url, salary)
    assert card['answers'][salary.id]['value'] == '95000'
    assert salary.id in card['review_question_ids']
    assert not card['missing']
    accepted = decide(store, SCOPE, 1, action='accept', **review(card))
    assert accepted['status'] == 'filling'
    assert accepted['answers'][salary.id]['value'] == '95000'


def test_reviewed_veteran_draft_survives_greenhouse_fill(store):
    from career_agent.greenhouse_guard import survey_value

    store.app_path.parent.joinpath('apply-profile.json').write_text(
        '{"eeo":{"veteran":"Not a protected veteran"},"answer_preferences":{"draft_unverified":true}}')
    veteran = field('Are you a veteran or active member of the United States Armed Forces?', 'single_select', options=[
        dict(value='yes', label='I am a veteran'), dict(value='no', label='I am not a veteran'),
        dict(value='decline', label="I don't wish to answer")])
    card = prepare(store, URL, veteran)
    assert card['answers'][veteran.id]['value'] == 'no'
    accepted = decide(store, SCOPE, 1, action='accept', **review(card))
    filled = survey_value(veteran, Answer(**accepted['answers'][veteran.id]), allow_private_eeo=True)
    assert filled == 'no'


def test_reviewed_veteran_survey_fills_the_no_service_answer(store):
    from career_agent.greenhouse_guard import survey_value

    store.app_path.parent.joinpath('apply-profile.json').write_text(
        '{"eeo":{"veteran":"Not a protected veteran"},"answer_preferences":{"draft_unverified":true}}')
    veteran = field('Veteran status', 'single_select', survey=True, options=[
        dict(value='yes', label='I am a veteran'), dict(value='no', label='I am not a veteran'),
        dict(value='decline', label="I don't wish to answer")])
    card = prepare(store, URL, veteran)
    assert card['answers'][veteran.id]['value'] == 'no'
    assert card['answers'][veteran.id]['needs_review']
    accepted = decide(store, SCOPE, 1, action='accept', **review(card))
    filled = survey_value(veteran, Answer(**accepted['answers'][veteran.id]), allow_private_eeo=True)
    assert filled == 'no'


def test_advertised_range_is_not_a_confirmed_salary_expectation(store):
    salary = field('What annual compensation range are you hoping for in this role?')
    prepare(store, URL, salary)
    stored = store.get(SCOPE, 'apply_card', 'finder-1')
    stored['job']['salary'] = 'USD 120000–160000/year'
    store.put(SCOPE, 'apply_card', 'finder-1', stored)
    card, = deck(store, SCOPE)['cards']
    assert card['answers'][salary.id]['value']
    assert salary.id in card['review_question_ids']
    assert not card['missing']
    assert decide(store, SCOPE, 1, action='accept', **review(card))['status'] == 'filling'
    assert not store.all(SCOPE, 'apply_answer')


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
def test_missing_age_or_work_history_stays_blank(store, question):
    card = prepare(store, URL, question)
    assert card['missing'] == [[question.id]]
    assert review(card)['reviewed_answers'][question.id] is None
    assert card['answers'][question.id]['needs_review']


@pytest.mark.parametrize('value', ['Yes', 'No'])
@pytest.mark.parametrize('question', [AGE, TOOLS, CURRENT_AGE, REMOTE])
def test_human_can_answer_age_or_work_history(store, value, question):
    card = prepare(store, URL, question)
    accepted = decide(store, SCOPE, 1, action='accept', edits={question.id: value}, **review(card))
    assert accepted['answers'][question.id]['value'] == value
    assert store.claim()


@pytest.mark.parametrize('value', ['Yes', 'No'])
@pytest.mark.parametrize('question', [TOOLS, AGE, CURRENT_AGE, REMOTE, field('Are you 18+ years old?', 'boolean')])
def test_unsubstantiated_age_or_work_history_is_removed(store, value, question):
    proposal = Answer(source='choice proposal', value=value)
    card = prepare(store, URL, question, answers={question.id: proposal})
    payload = review(card)
    assert payload['reviewed_answers'][question.id] is None
    with pytest.raises(ValueError, match='Complete required fields'):
        decide(store, SCOPE, 1, action='accept', **payload)
    assert not store.all(SCOPE, 'apply_answer')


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
def test_estimated_choice_is_editable(store, label):
    card = prepare(store, URL, field(label, 'boolean', control_id='18'))
    assert card['answers'][label]['needs_review']
    decide(store, SCOPE, 1, action='accept', edits={label: 'Yes'}, **review(card))
    assert store.claim()


def test_documented_work_history_keeps_its_evidence(store):
    question = field('Tell us about the tools you used')
    answer = prepare(store, URL, question)['answers'][question.id]
    assert answer['needs_review'] and answer['evidence']
    assert 'reporting tool' in answer['value']


def test_workflow_draft_accepts_card_approval(store):
    question = field('Describe a workflow you built.', 'textarea')
    draft = Answer(source='model draft', value='I built a reporting workflow.')
    card = prepare(store, URL, question, answers={question.id: draft})
    accepted = decide(store, SCOPE, 1, action='accept', **review(card))
    assert accepted['answers'][question.id]['value'] == draft.value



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
def test_unverified_personal_choices_are_flagged(store, label):
    question = field(label, 'single_select', options=[
        dict(value='a', label='Yes'), dict(value='b', label='No')])
    card = prepare(store, URL, question)
    preference = any(word in label for word in ('relocate', 'travel', 'hybrid'))
    assert card['answers'][label]['value'] == ('a' if preference else None)
    assert card['answers'][label]['needs_review']


def test_unknown_menu_waits_for_an_answer(store):
    question = field('When could you start?', 'single_select', options=[
        dict(value='a', label='Tomorrow'), dict(value='b', label='Next week')])
    card = prepare(store, URL, question)
    assert card['answers'][question.id]['value'] is None
    assert card['answers'][question.id]['needs_review']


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
    approved = decide(store, SCOPE, 1, action='accept', version=card['version'])
    assert approved['status'] == 'filling'
    assert approved['answers'][question.id]['value'] == 'No'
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


def test_writing_sample_preview_matches_approved_pdf(store):
    from pypdf import PdfReader

    sample = field('Writing sample', 'file', file_upload=True)
    card = prepare(store, URL, sample)
    answer = card['answers'][sample.id]
    assert answer['value'] == 'writing_sample' and answer['needs_review']
    assert not card['missing']
    accepted = decide(store, SCOPE, 1, action='accept', **review(card))
    pdf = PdfReader(accepted['files']['writing_sample'])
    assert ' '.join(pdf.pages[0].extract_text().split()) == ' '.join(answer['reason'].split())


def test_unavailable_attachments_and_unknown_authorization_block_review(store):
    video = field('Video introduction', 'file', file_upload=True)
    transcript = field('Official transcript', 'file', file_upload=True)
    card = prepare(store, URL, video, transcript, AUTH)
    assert sorted(card['missing']) == sorted([[video.id], [transcript.id], [AUTH.id]])
    for upload in (video, transcript):
        answer = card['answers'][upload.id]
        assert answer['needs_review'] and answer['reason'].startswith('Attach')
    with pytest.raises(ValueError, match='Complete required fields'):
        decide(store, SCOPE, 1, action='accept', **review(card))


@pytest.mark.parametrize('required', [True, False])
def test_unknown_clearance_is_visible_and_only_required_blanks_need_an_answer(store, required):
    question = field('Security clearance', 'single_select', options=[
        dict(value='secret', label='Secret'), dict(value='never', label='Never held a clearance')])
    question.required = required
    card = prepare(store, URL, question)
    answer = card['answers'][question.id]
    assert answer['value'] is None and answer['needs_review']
    assert 'eligibility' in answer['reason']
    assert bool(card['missing']) is required
    edits = {question.id: 'never'} if required else {}
    result = decide(store, SCOPE, 1, action='accept', edits=edits, **review(card))
    assert result['status'] == 'filling'
    assert result['answers'][question.id]['value'] == edits.get(question.id)
