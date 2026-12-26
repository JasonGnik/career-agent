import json

import pytest

from career_agent.api import LOCAL_SCOPE
from career_agent.applications import save_application_profile
from career_agent.apply_deck import review_profile
from career_agent.ats_drafting import Answer, draft_form
from career_agent.ats_schema import ApplicationForm, FormField, Option
from career_agent.deck_answers import draft_answers, load_profile, refresh_profile_answers
from career_agent.memory_maintenance import maintain_due, maintained_answers
from career_agent.profile_facts import candidate_profile, edit_fact, profile_facts
from career_agent.store import Store

JOB = dict(company='Example Studio', url='https://example.org/jobs/1')


def form_for(label, kind='text', **kwargs):
    field = FormField(id='q', name='q', label=label, type=kind, raw_type=kind, required=True, **kwargs)
    return ApplicationForm(ats='greenhouse', board='fixture', job_id='1', title='Engineer',
                           apply_url=JOB['url'], source_url='', fields=[field])


def new_answer(store, scope, form):
    profile, files, cfg = load_profile(store, scope)
    return draft_answers(store, scope, form, JOB, profile, files, cfg)[0]['q']


def test_scoped_compound_residence_tracks_pending_and_future_edits(tmp_path):
    store = Store(tmp_path)
    form = form_for('In which city and country do you currently reside?')
    pending = {'q': Answer().model_dump()}

    def refresh(scope):
        refresh_profile_answers(form, JOB, pending, lambda: review_profile(store, scope))
        return pending['q']['value']

    for scope, city in [('one', 'Toronto'), ('two', 'Montréal')]:
        save_application_profile(store, scope, dict(city=city, country='Canada'))
    assert refresh('one') == 'Toronto, Canada'
    old = next(r for r in profile_facts(store, 'one') if r['key'] == 'identity.city')
    updated = edit_fact(store, 'one', old['id'], 'Ottawa')
    assert refresh('one') == 'Ottawa, Canada'
    assert new_answer(store, 'one', form).value == 'Ottawa, Canada'
    assert refresh('two') == 'Montréal, Canada'
    assert refresh('one') == 'Ottawa, Canada'
    city, country = pending['q']['evidence']
    assert city['id'] == updated['id'] and country['key'] == 'identity.country'
    assert any(r['value'] == 'Toronto' and r['status'] == 'superseded' for r in profile_facts(store, 'one'))
    edit_fact(store, 'one', updated['id'])
    assert refresh('one') is None
    assert refresh('two') == 'Montréal, Canada'


@pytest.mark.parametrize('label,kind,extra,expected', [
    ('Where do you currently reside? Please enter City, State/Province/Region (if applicable), Country.',
     'text', {'section': 'Questions'}, 'Boston, MA, United States'),
    ('In what city and state do you currently reside? If your state is not on the list above, '
     'then it is not a state we currently hire in.', 'text', {}, 'Boston, MA'),
    ('Current City/State of residence?', 'text', {}, 'Boston, MA'),
    ('City and State', 'location', {'section': 'Basic Contact Information'}, 'Boston, MA'),
    ('Which state, province, or region do you currently live in?', 'text', {}, 'MA'),
    ('Current State & Country', 'location', {'section': 'Basic Contact Information'}, 'MA, United States'),
    ('Which state do you reside in?', 'single_select', {'description': 'Select...', 'options': [
        Option(label='Massachusetts', value='mass'), Option(label='Michigan', value='mich')]}, 'mass'),
    ('Address Line 1', 'textarea', {'section': 'Questions'}, '42 Example Road'),
    ('Where do you currently reside? Please enter your manager’s city, state, country.', 'text', {}, None),
])
def test_prepared_cards_reuse_profile_residence_in_the_requested_format(tmp_path, label, kind, extra, expected):
    store = Store(tmp_path)
    save_application_profile(store, LOCAL_SCOPE, dict(city='Boston', state='MA', country='United States',
                                                       street_address='42 Example Road'))
    form = form_for(label, kind, **extra)
    answers = {'q': Answer(value='mich' if kind == 'single_select' else None,
                           source='choice proposal' if kind == 'single_select' else '').model_dump()}
    refresh_profile_answers(form, JOB, answers, lambda: review_profile(store, LOCAL_SCOPE))
    assert answers['q']['value'] == new_answer(store, LOCAL_SCOPE, form).value == expected
    if expected:
        assert answers['q']['evidence'] and not answers['q']['needs_review']


def test_state_picker_only_expands_abbreviations_for_us_residents(tmp_path):
    store = Store(tmp_path)
    form = form_for('Which state, province, or region do you currently live in?', 'location')
    save_application_profile(store, LOCAL_SCOPE, dict(state='MA', country='United States'))
    answer = new_answer(store, LOCAL_SCOPE, form)
    assert answer.value == 'Massachusetts, United States'
    assert {row['key'] for row in answer.evidence} == {'identity.state', 'identity.country'}
    save_application_profile(store, LOCAL_SCOPE, dict(state='MA', country='Brazil'))
    assert new_answer(store, LOCAL_SCOPE, form).value == 'MA'


def test_private_setting_version_and_displayed_options(tmp_path):
    store = Store(tmp_path)
    path = tmp_path / 'apply-profile.json'
    form = form_for('Which city are you currently based in?', 'single_select', options=[
        Option(label='Oslo', value='Tokyo'), Option(label='Tokyo', value='jp')])
    versions = set()
    for city, expected in [('Tokyo', 'jp'), ('Oslo', 'Tokyo')]:
        path.write_text(json.dumps({'location': {'city': city}}))
        answer = new_answer(store, LOCAL_SCOPE, form)
        assert answer.value == expected
        citation, = answer.evidence
        assert citation['source_ref'] == 'apply-profile.json#location.city'
        versions.add(citation['id'])
    assert len(versions) == 2
    assert new_answer(store, 'other', form).value is None
    form.fields[0].options.append(Option(label='Oslo', value='duplicate'))
    assert new_answer(store, LOCAL_SCOPE, form).value is None


@pytest.mark.parametrize('label,kind,extra', [
    ('Which city are you currently based in?', 'text', {'section': 'References'}),
    ('Which city are you currently based in?', 'text', {'description': 'Answer for your manager'}),
    ('Which city will you be based in?', 'text', {}),
    ('What city and state is your employer based in?', 'text', {}),
    ('Which city are you currently based in?', 'number', {}),
    ('Do you live in Canada?', 'boolean', {}),
    ('Will you relocate to the United States?', 'boolean', {}),
    ('Are you currently located in the US or Canada?', 'boolean', {}),
    ('What was your last job title?', 'text', {}),
])
def test_unproven_dimensions_stay_blank(tmp_path, label, kind, extra):
    store = Store(tmp_path)
    save_application_profile(store, 'candidate', dict(city='Boston', state='MA', country='US', current_title='Writer'))
    assert new_answer(store, 'candidate', form_for(label, kind, **extra)).value is None


def test_daily_maintenance_and_conflicting_confirmation(tmp_path):
    store = Store(tmp_path)
    profile = dict(github_url='https://github.com/example', postal_code='12345')
    save_application_profile(store, 'a', profile)
    forms = [form_for('Please insert a link to your GitHub profile'), form_for('Your postal code')]

    def replay():
        return [draft_form(form, {'answers': maintained_answers(store, 'a')}, {}).answers['q'].value
                for form in forms]

    assert replay() == [None, None]
    maintain_due(store)
    assert replay() == list(profile.values())
    assert not maintained_answers(store, 'b')
    save_application_profile(store, 'a', dict(**profile, answers={'Zip code': '67890'}))
    assert candidate_profile(store, 'a')['conflicts']
    assert not maintained_answers(store, 'a')
    assert new_answer(store, 'a', form_for('Postal code')).source == 'memory conflict'


@pytest.mark.parametrize('original,target', [
    ('What is your undergraduate GPA?', 'Undergraduate grade point average'),
    ('Current employer', 'Who do you currently work for?'),
    ('What is your current job title?', 'Title at your current employer'),
    ('Are you familiar with C++?', 'Do you have familiarity with C++?'),
    ('What is the duration of your notice period?', 'Notice period'),
    ('Current city and state', 'In what city and state are you currently living?'),
])
def test_direct_equivalence(original, target):
    saved = 'Boston, MA' if original == 'Current city and state' else 'Confirmed'
    answer = draft_form(form_for(target), {'answers': {original: saved}}, {}).answers['q']
    assert answer.value == saved
    assert answer.evidence[0]['original_question'] == original


@pytest.mark.parametrize('original,target,kind', [
    ('Undergraduate GPA', 'Graduate GPA', 'text'),
    ('Undergraduate GPA', 'Undergraduate GPA on a 4.0 scale', 'text'),
    ('Current job title', 'Most recent job title', 'text'),
    ('Are you familiar with C++?', 'Are you familiar with C#?', 'boolean'),
    ('Notice period', 'Length of notice required', 'number'),
    ('Preferred name', 'Which name do you go by?', 'url'),
    ('Current city and state', 'In what city and country do you reside?', 'text'),
])
def test_distinct_claims_or_incompatible_types(original, target, kind):
    answer = draft_form(form_for(target, kind), {'answers': {original: 'Yes'}}, {}).answers['q']
    assert answer.value is None


def test_skill_inventory_supports_familiarity_only(tmp_path):
    from career_agent.profile_facts import _replace
    from career_agent.store import now

    store = Store(tmp_path)
    with store.db() as db:
        source = _replace(db, 'one', dict(category='skills', key='skills.python', value='Python',
                          quote='Skills: Python', source_kind='resume', source_ref='resume-1', confidence=1.0), now())
    form = form_for('Are you familiar with Python?', 'boolean')
    answer = new_answer(store, 'one', form)
    assert answer.value == 'Yes' and answer.evidence[0]['id'] == source['id']
    assert new_answer(store, 'two', form).value is None
    for question in ('Are you familiar with Python and Rust?', 'Do you have three years of Python experience?',
                     'Have you used Python professionally?', 'Are you familiar with Python 2?'):
        assert new_answer(store, 'one', form_for(question, 'boolean')).value is None
    edit_fact(store, 'one', source['id'])
    assert new_answer(store, 'one', form).value is None


@pytest.mark.parametrize('label,value', [('Current city', 'Berlin'), ('Current city and country', 'Berlin, Germany')])
def test_aggregate_cannot_bypass_conflict(tmp_path, label, value):
    store = Store(tmp_path)
    save_application_profile(store, 'one', dict(city='Boston', country='US', answers={label: value}))
    form = form_for('In which city and country do you currently reside?')
    answer = new_answer(store, 'one', form)
    assert not answer.value and answer.source == 'memory conflict'
    assert new_answer(store, 'one', form_for('City')).source == 'memory conflict'
    pending = {'q': Answer(value='Boston, US', source='candidate memory').model_dump()}
    refresh_profile_answers(form, JOB, pending, lambda: review_profile(store, 'one'))
    assert pending['q']['value'] is None


def test_private_intake_is_per_scope(tmp_path):
    from career_agent.deck_intake import save_intake

    store = Store(tmp_path)
    path = tmp_path / 'apply-profile.json'
    path.write_text(json.dumps({'answers': {'Current employer': 'Example'}, 'email': 'local@example.org'}))
    form = form_for('Who do you currently work for?')
    assert new_answer(store, LOCAL_SCOPE, form).value == 'Example'
    for scope in ('one', 'two'):
        assert not new_answer(store, scope, form).value
        assert not new_answer(store, scope, form_for('Email')).value
        save_intake(store, scope, 'email', scope + '@example.org')
    for scope, name in [(LOCAL_SCOPE, 'local'), ('one', 'one'), ('two', 'two')]:
        assert new_answer(store, scope, form_for('Email')).value == name + '@example.org'


def test_seeded_private_file_has_one_persistent_owner(tmp_path):
    from career_agent.deck_offline import seed
    from career_agent.finder.backlog import Backlog

    root = tmp_path / 'deck-offline'
    store = Store(root)
    Backlog(store, 'demo')
    seed(store, 'demo')
    seed(store, 'another')
    reopened = Store(root)
    assert load_profile(reopened, 'demo')[0]['email'] == 'candidate@example.invalid'
    for other in ('another', LOCAL_SCOPE):
        assert not load_profile(reopened, other)[0]['email']


@pytest.mark.parametrize('label,kind,description,expected', [
    ('Location', 'location', '<p>Where are you currently located?</p>', 'Boston, MA, United States'),
    ('Authorization', 'boolean', '<em>Are you legally authorized to work in the United States?</em>', 'Yes'),
    ('Sponsorship', 'boolean', '<p>Do you now, or will you in the future, require sponsorship for employment '
                               '(e.g., H-1B visa, work permit, etc.) in the United States?</p>', 'No'),
    ('LinkedIn Profile', 'text', '<p>Please include your LinkedIn profile</p>', 'https://linkedin.com/in/example'),
    ('Are you located in the United States?', 'boolean', 'Select...', 'Yes'),
    ('Do you live in one of the following states? Alabama, Massachusetts, Illinois', 'boolean', '', 'Yes'),
    ("Will you now or will you in the future require employment visa sponsorship to work in the country in which "
     "the job you're applying for is located?", 'boolean', 'Select...', 'No'),
    ('Do you have a PMP or equivalent project management certification?', 'boolean', '', 'No'),
    ('Authorization', 'boolean', '<p>Are you legally authorized to work in Canada?</p>', None),
    ('Sponsorship', 'boolean', 'Do you need sponsorship? Are you willing to relocate?', None),
])
def test_full_prompt_matches_new_and_prepared_forms(tmp_path, label, kind, description, expected):
    store = Store(tmp_path)
    (tmp_path / 'apply-profile.json').write_text(json.dumps(dict(
        location=dict(city='Boston', state='MA', country='United States'),
        linkedin_url='https://linkedin.com/in/example', work_authorized_us=True,
        needs_sponsorship=False, project_management_certified=False)))
    form = form_for(label, kind, description=description, section='Resume & Professional Links' if kind == 'text' else 'Application')
    form.locations = ['United States']
    pending = {'q': Answer().model_dump()}
    refresh_profile_answers(form, JOB, pending, lambda: review_profile(store, LOCAL_SCOPE))
    assert new_answer(store, LOCAL_SCOPE, form).value == pending['q']['value'] == expected
    if expected:
        assert pending['q']['source']


@pytest.mark.parametrize('question,expected', [
    ('Are you a citizen of the United States?', 'Yes'),
    ('Do you have an active security clearance?', 'No'),
    ('Do you have a bachelor’s degree?', 'Yes'),
    ('Do you have 3+ years experience?', 'No'),
    ('Do you have at least 2 years of experience?', 'Yes'),
    ('Do you have 2+ years of experience in Java?', None),
    ('Do you have a bachelor’s degree in engineering?', None),
])
def test_confirmation_is_scoped_to_the_claim(question, expected):
    from career_agent.deck_answers import ApplyProfile

    form = form_for(question, 'boolean', description='Select...')
    facts = {'interview': {'degree.held': 'bachelor', 'clearance.held': 'none',
                           'work_authorization.status': 'us_citizen', 'years.experience': 2}}
    pending = {'q': Answer().model_dump()}
    refresh_profile_answers(form, JOB, pending, lambda: ({}, ApplyProfile(), facts))
    assert pending['q']['value'] == expected


def test_resume_duration_excludes_gaps_and_concurrent_months():
    from career_agent.deck_answers import ApplyProfile

    rows = [{'key': f'experience.{job}.{part}', 'value': value}
            for job, dates in [('one', ('Jan. 2020', 'Dec. 2020')), ('two', ('Jul. 2020', 'Dec. 2020')),
                               ('three', ('Jan. 2023', 'Jun. 2023'))]
            for part, value in zip(('start', 'end'), dates)]
    for years, expected in [(1, 'Yes'), (2, 'No')]:
        form = form_for(f'Do you have {years}+ years experience?', 'boolean')
        pending = {'q': Answer().model_dump()}
        refresh_profile_answers(form, JOB, pending, lambda: ({}, ApplyProfile(), {'work_history': rows}))
        assert pending['q']['value'] == expected


@pytest.mark.parametrize('label,kind,old,new', [
    ('Website', 'url', {'website': 'https://old.example.test'}, {'website': 'https://example.test'}),
    ('Current location', 'text', {'location': 'Old City, MA'}, {'location': 'Boston, MA'}),
    ('Location', 'location', {'location': 'Old City, MA'}, {'location': 'Boston, MA'}),
    ('Email', 'email', {'email': 'old@example.test'}, {'email': 'current@example.test'}),
])
def test_profile_contacts_refresh_with_current_evidence_but_preserve_card_edits(tmp_path, label, kind, old, new):
    store = Store(tmp_path)
    form = form_for(label, kind)
    save_application_profile(store, LOCAL_SCOPE, old)
    initial = new_answer(store, LOCAL_SCOPE, form)
    assert initial.value == next(iter(old.values()))
    answers = {'q': initial.model_dump()}
    save_application_profile(store, LOCAL_SCOPE, new)
    refresh_profile_answers(form, JOB, answers, lambda: review_profile(store, LOCAL_SCOPE))
    current = new_answer(store, LOCAL_SCOPE, form)
    assert answers['q']['value'] == current.value == next(iter(new.values()))
    assert answers['q']['evidence'] == current.evidence
    answers['q'].update(source='job_answer', value=initial.value)
    refresh_profile_answers(form, JOB, answers, lambda: review_profile(store, LOCAL_SCOPE))
    assert answers['q']['value'] == initial.value
