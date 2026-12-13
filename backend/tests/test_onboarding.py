import json
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from career_agent.api import LOCAL_SCOPE, create_app
from career_agent.deck_answers import load_profile
from career_agent.deck_intake import save_intake
from career_agent.profile_import import document_skills, skill_entries
from career_agent.store import now


def setup_answers(client):
    return {q['id']: q for q in client.get('/profile/onboarding').json()['questions']}


def test_first_run_feeds_finder_and_apply_and_can_be_edited(tmp_path):
    app = create_app(tmp_path)
    client = TestClient(app)
    assert list(setup_answers(client)) == [
        'legal_name', 'email', 'phone', 'city', 'target_roles', 'locations', 'workplace_types', 'salary_floor',
        'work_authorization', 'sponsorship', 'start_date', 'daily_apply_cap', 'autonomy_level',
    ]
    path = Path(__file__).parent / 'fixtures/profile/resume.pdf'
    uploaded = client.post('/profile/import/resume', files={'file': (path.name, path.read_bytes(), 'application/pdf')})
    assert uploaded.is_success
    assert setup_answers(client)['legal_name']['answer'] == 'Avery Example'
    answers = {
        'legal_name': 'Taylor Example', 'city': 'Chicago', 'target_roles': 'Data Analyst; Service Designer',
        'locations': 'Chicago, IL; Remote', 'salary_floor': '82500', 'work_authorization': 'no',
        'sponsorship': 'yes', 'start_date': '2027-04-09', 'phone': '312-555-0123', 'email': 'sample@example.test',
    }
    for key, text in answers.items():
        response = client.post('/profile/onboarding/answers', json={'question_id': key, 'answer': text})
        assert response.is_success, response.text
    client = TestClient(create_app(tmp_path))
    fields = setup_answers(client)
    assert {key: fields[key]['answer'] for key in answers} == answers
    profile, files, cfg = load_profile(app.state.store, LOCAL_SCOPE)
    assert Path(files['resume']).read_bytes() == path.read_bytes()
    assert profile['first_name'] == 'Taylor' and profile['last_name'] == 'Example'
    assert profile['city'] == 'Chicago' and profile['start_date'] == '2027-04-09'
    assert profile['work_authorization']['United States'] is False
    assert profile['visa_sponsorship']['United States'] is True
    assert not cfg.standard_answers and profile['salary_expectation'] is None
    criteria = client.get('/finder/criteria').json()
    assert criteria['target_roles'] == ['Data Analyst', 'Service Designer']
    assert criteria['locations'] == ['Chicago'] and criteria['remote_ok']
    assert criteria['salary_min'] == 82500
    for key, text in [('salary_floor', '88000'), ('locations', 'Remote'), ('sponsorship', 'no')]:
        assert client.patch('/profile/facts/' + fields[key]['fact_id'], json={'answer': text}).is_success
    assert setup_answers(client)['sponsorship']['answer'] == 'no'
    assert load_profile(app.state.store, LOCAL_SCOPE)[0]['visa_sponsorship']['United States'] is False
    criteria = client.get('/finder/criteria').json()
    assert criteria['salary_min'] == 88000 and criteria['locations'] == [] and criteria['remote_ok']
    pending = client.get('/profile/onboarding/optional').json()['pending']
    assert any(q['id'].startswith(('skill_evidence.', 'stories.')) for q in pending)
    assert all(q['id'] not in ('criteria.locations', 'criteria.salary_floor') for q in pending)


def test_skipped_legal_answers_never_inherit_example_profile(tmp_path):
    store = create_app(tmp_path).state.store
    save_intake(store, LOCAL_SCOPE, 'email', 'sample@example.test')
    profile, _, cfg = load_profile(store, LOCAL_SCOPE)
    assert profile['email'] == 'sample@example.test'
    assert not profile['work_authorization'] and not profile['visa_sponsorship']
    assert not cfg.previous_employers and not cfg.standard_answers and not profile['start_date']


@pytest.mark.parametrize('key,text', [('legal_name', 'FirstOnly'), ('sponsorship', 'maybe'), ('start_date', 'soon'),
                                     ('salary_floor', '300001'), ('application.approval', 'yes')])
def test_invalid_answers_leave_setup_unchanged(tmp_path, key, text):
    client = TestClient(create_app(tmp_path))
    before = setup_answers(client)
    assert client.post('/profile/onboarding/answers', json={'question_id': key, 'answer': text}).status_code == 422
    assert setup_answers(client) == before


def test_skills_discard_entities_and_punctuation_in_imports_and_old_facts(tmp_path):
    text = 'Skills: &amp; | &#38; | &nbsp; | +++ | . | — | R | C++ | C# | .NET | R&amp;D'
    expected = ['R', 'C++', 'C#', '.NET', 'R&D']
    assert skill_entries(text) == expected
    assert [s['value'] for s in document_skills(text, 'resume')] == expected
    app = create_app(tmp_path)
    with app.state.store.db() as db:
        for i, value in enumerate(['&amp', '&amp;', '&mdash', '...', '++']):
            db.execute("""INSERT INTO profile_facts VALUES (?,?,'skills',?,json_quote(?),'resume','fixture',
                          ?,1,'active',?,?)""", (str(i), LOCAL_SCOPE, f'skills.junk{i}', value, value, now(), now()))
    client = TestClient(app)
    assert not client.get('/profile').json()['facts']
    assert not client.get('/finder/profile').json()['facts']
    assert not any(q['id'].startswith('skill_evidence.') for q in client.get('/profile/onboarding/optional').json()['pending'])


def test_workplace_choices_survive_location_edits(tmp_path):
    client = TestClient(create_app(tmp_path))
    for key, text in [('workplace_types', 'Remote; Hybrid'), ('locations', 'Chicago, IL')]:
        assert client.post('/profile/onboarding/answers', json={'question_id': key, 'answer': text}).is_success
    workplace = setup_answers(client)['workplace_types']
    assert workplace['answer'] == 'Remote; Hybrid'
    criteria = client.get('/finder/criteria').json()
    assert criteria['remote_ok'] and criteria['local_workplace'] == ['Hybrid']
    assert client.patch('/profile/facts/' + workplace['fact_id'], json={'answer': 'Onsite'}).is_success
    criteria = client.get('/finder/criteria').json()
    assert not criteria['remote_ok'] and criteria['local_workplace'] == ['On-site']
    assert criteria['locations'] == ['Chicago']


def test_legacy_finder_form_keeps_explicit_workplace():
    from career_agent.finder.criteria import Criteria
    from career_agent.finder.options import migrate

    assert migrate(Criteria(enabled_routes=['freehire_search'], local_workplace=['Hybrid'], remote_ok=False)).workplace == ['Hybrid']
    assert migrate(Criteria(enabled_routes=['freehire_search'], local_workplace=[], remote_ok=True)).workplace == ['Remote']


def test_interview_records_only_explicit_inputs_and_exposes_conflicts(tmp_path):
    client = TestClient(create_app(tmp_path))
    (tmp_path / 'apply-profile.json').write_text(json.dumps(dict(
        location={'city': 'Chicago'}, salary_floor=55000, start_date_offset_days=14,
        linkedin_url='https://linkedin.com/in/example', needs_sponsorship=False,
    )))
    (tmp_path / 'finder-preferences.json').write_text(json.dumps(dict(
        work_authorization={'US': {'authorized': True, 'needs_sponsorship': True}})))
    assert client.put('/finder/criteria', json=dict(role_categories=['Data Analyst'], custom_roles=['QA Lead'],
        cities=['Chicago, IL', 'San Francisco Bay Area'], workplace=['Hybrid'], salary_min=70000)).is_success
    fields = setup_answers(client)
    assert {key: fields[key]['answer'] for key in (
        'city', 'target_roles', 'locations', 'workplace_types', 'salary_floor',
        'work_authorization', 'sponsorship', 'start_date',
    )} == dict(city='Chicago', target_roles='Data Analyst; QA Lead', locations='Chicago, IL; San Francisco Bay Area',
              workplace_types='Hybrid', salary_floor='70000', work_authorization='yes', sponsorship='no',
              start_date=(date.today() + timedelta(days=14)).isoformat())
    assert fields['city']['source'] == 'Apply profile' and fields['city']['fact_id']
    assert fields['salary_floor']['resolution'] == 'conflict'
    assert {item['answer'] for item in fields['salary_floor']['conflicting_answers']} == {'55000', '70000'}
    assert fields['work_authorization']['resolution'] == 'confirm'
    assert fields['work_authorization']['source'] == 'Finder'
    pending = client.get('/profile/interview/next?limit=100').json()
    assert not {'criteria.target_roles', 'criteria.locations', 'criteria.salary_floor', 'identity.linkedin_url'} & {
        q['id'] for q in pending}
    facts = client.get('/profile').json()['facts']
    assert {row['source_kind'] for row in facts} == {'apply_profile', 'finder'}
    assert not any('work_authorization' in row['key'] for row in facts)
    assert setup_answers(client) == fields
    assert client.get('/profile').json()['facts'] == facts
    assert client.post('/profile/onboarding/answers', json={'question_id': 'city', 'answer': 'Boston'}).is_success
    edited = setup_answers(client)['city']
    assert edited['answer'] == 'Boston' and edited['fact_id']
    assert client.delete('/profile/facts/' + edited['fact_id']).is_success
    assert setup_answers(client)['city']['answer'] == ''


def test_interview_uses_only_explicit_choices_and_supports_legacy_criteria(tmp_path):
    client = TestClient(create_app(tmp_path))
    (tmp_path / 'apply-profile.json').write_text('{"use_example_answers": true}')
    (tmp_path / 'finder-preferences.json').write_text('{"work_authorization":{"Canada":{"authorized":true}}}')
    assert client.post('/profile/onboarding/answers', json={'question_id': 'target_roles', 'answer': 'QA'}).is_success
    fields = setup_answers(client)
    assert all(not fields[key]['answer'] for key in (
        'city', 'work_authorization', 'sponsorship', 'locations', 'workplace_types', 'salary_floor', 'start_date'))
    assert client.put('/finder/criteria', json=dict(enabled_routes=['freehire_search'], local_workplace=['On-site'],
        locations=['Boston'], remote_ok=False, salary_min=71234)).is_success
    legacy = setup_answers(client)
    assert legacy['workplace_types']['answer'] == 'Onsite'
    assert legacy['locations']['answer'] == 'Boston'
    assert legacy['salary_floor']['answer'] == '71234'


def test_imported_profile_survives_restart_and_unrelated_changes_after_correction(tmp_path):
    private = tmp_path / 'apply-profile.json'
    data = dict(location={'city': 'Chicago', 'state': 'IL'}, needs_sponsorship=True, start_date_offset_days=14)
    private.write_text(json.dumps(data))
    app = create_app(tmp_path)
    client = TestClient(app)
    before = setup_answers(client)
    assert before['city']['resolution'] == 'resolved'
    assert before['city']['fact_id'] in before['city']['evidence_ids']
    for name, answer in [('city', 'Boston'), ('sponsorship', 'no'), ('start_date', '2027-04-25')]:
        assert client.post('/profile/onboarding/answers', json=dict(question_id=name, answer=answer)).is_success
    private.write_text(json.dumps({**data, 'current_company': 'Example Co'}))
    store = create_app(tmp_path).state.store
    profile, _, cfg = load_profile(store, LOCAL_SCOPE)
    assert profile['city'] == 'Boston' and profile['current_company'] == 'Example Co'
    assert profile['visa_sponsorship']['United States'] is False and cfg.needs_sponsorship is False
    assert profile['start_date'] == '2027-04-25'
    rows = store.all(LOCAL_SCOPE, 'memory_source')
    assert rows == create_app(tmp_path).state.store.all(LOCAL_SCOPE, 'memory_source')
    another, _, cfg = load_profile(store, 'another-candidate')
    assert not another['city'] and not another['visa_sponsorship'] and cfg.needs_sponsorship is None
    with pytest.raises(ValueError, match='different candidate'):
        save_intake(store, 'another-candidate', 'email', 'another@example.test')
    save_intake(store, LOCAL_SCOPE, 'location.city', 'Seattle')
    assert load_profile(store, LOCAL_SCOPE)[0]['city'] == 'Seattle'


def test_relative_start_policy_is_not_a_frozen_date(tmp_path):
    (tmp_path / 'apply-profile.json').write_text('{"start_date_offset_days": 2}')
    store = create_app(tmp_path).state.store
    assert load_profile(store, LOCAL_SCOPE, date(2026, 12, 30))[0]['start_date'] == '2027-01-01'
    assert load_profile(store, LOCAL_SCOPE, date(2027, 1, 1))[0]['start_date'] == '2027-01-03'
    with store.db() as db:
        assert [(r['key'], json.loads(r['value'])) for r in db.execute('SELECT * FROM profile_facts')] == [
            ('criteria.start_date_offset_days', 2)]


def test_finder_settings_and_facts_commit_together_and_ignore_defaults(tmp_path):
    app = create_app(tmp_path)
    store, client = app.state.store, TestClient(app)
    assert client.put('/finder/criteria', json=dict(custom_roles=['Developer'], cities=['Chicago'])).is_success
    questions = setup_answers(client)
    assert questions['target_roles']['answer'] == 'Developer'
    assert questions['locations']['answer'] == 'Chicago'
    for key in ('city', 'salary_floor', 'workplace_types', 'work_authorization'):
        assert questions[key]['resolution'] == 'ask'
    assert setup_answers(TestClient(create_app(tmp_path))) == questions
    from career_agent.finder.options import Selections
    from career_agent.finder.queue import persist_settings
    with pytest.raises(InterruptedError), store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        persist_settings(db, LOCAL_SCOPE, Selections(cities=['Dallas'], salary_min=85000))
        raise InterruptedError()
    assert setup_answers(client) == questions
    assert client.get('/finder/criteria?view=selections').json()['cities'] == ['Chicago']


def test_approval_is_an_interview_suggestion_until_confirmed(tmp_path):
    from career_agent.ats_schema import FormField
    from career_agent.deck_answers import remember_answer

    app = create_app(tmp_path)
    client = TestClient(app)
    field = FormField(id='home', label='Home city', name='city', type='text', raw_type='text', required=True)
    with app.state.store.db() as db:
        remember_answer(db, LOCAL_SCOPE, field, {'company': 'Example'}, 'Denver', finder_id=1, stamp=now())
    suggestion = setup_answers(client)['city']
    assert suggestion['resolution'] == 'confirm'
    assert suggestion['suggested_answer'] == 'Denver' and suggestion['evidence_ids']
    assert not client.get('/profile').json()['facts']
    assert client.post('/profile/onboarding/answers', json={'question_id': 'city', 'answer': 'Denver'}).is_success
    assert setup_answers(client)['city']['resolution'] == 'resolved'
    assert client.get('/profile').json()['facts'][0]['source_ref'] == suggestion['evidence_ids'][0]
