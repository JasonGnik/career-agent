from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from career_agent.api import LOCAL_SCOPE, create_app
from career_agent.ats_schema import FormField
from career_agent.deck_answers import deck_evidence, from_candidate_facts
from career_agent.finder.queue import engine_criteria, saved_settings
from career_agent.finder.rule_profile import SCHEMA, Profile
from career_agent.interview_schema import VALIDATOR, criterion
from career_agent.onboarding import PROMPTS

URL = '/profile/intake'
RESUME = Path(__file__).parent / 'fixtures' / 'profile' / 'resume.txt'


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        yield client


def edit(client, **values):
    return client.post(URL, json={'edits': values}).raise_for_status().json()


def test_reload_restores_raw_replies_feedback_and_only_current_chips(client):
    assert client.get(URL).json()['turns'] == []
    first = {'prompt': 'Where do you live now?', 'focus': 'city', 'text': 'Well, I live in Denver.'}
    result = client.post(URL, json=first).raise_for_status().json()
    assert 'city' in result['turns'][0]['changes']
    correction = {'prompt': 'Edit home city', 'edits': {'city': 'Boulder'}, 'message': 'Home city updated'}
    client.post(URL, json=correction).raise_for_status()
    missed = {'prompt': 'Which roles?', 'text': 'Hmm, I’m thinking.'}
    client.post(URL, json=missed).raise_for_status()
    assert client.post(URL, json={'edits': {'picks': -5}, 'message': 'Invalid edit'}).status_code == 422
    saved = client.get(URL).json()
    assert saved['values']['city'] == 'Boulder'
    original, edit_turn, attempt = saved['turns']
    assert original == dict(prompt=first['prompt'], message=first['text'], changes=[], feedback='')
    assert edit_turn == dict(prompt=correction['prompt'], message=correction['message'], changes=['city'], feedback='')
    assert attempt['message'] == missed['text']
    assert 'didn’t catch' in attempt['feedback']


def test_confirm_required_for_finder_deck_and_application_answers(client):
    store = client.app.state.store
    client.post('/profile/import/resume', files={'file': ('resume.txt', RESUME.read_bytes(), 'text/plain')}).raise_for_status()
    data = client.get(URL).json()
    assert not set(data['missing']).intersection({'legal_name', 'city', 'experience_summary', 'phone', 'email', 'degree.held'})
    assert data['values']['degree.held'] == 'bachelor'
    assert data['values']['current_company'] == 'Sample Tool Company'
    assert data['values']['current_start'] == 'August 2021'
    assert data['values']['school'] == 'Sample University'
    assert data['values']['credential'] == 'BS in Computer Science'
    assert data['values']['school_dates'] == '2017 - 2021'
    edit(client, major='Computer Science')
    assert 'authorized' in data['missing']
    assert data['fields']['years.read_range_as']['reason']
    assert client.post(URL, json={'confirm': True}).status_code == 422
    for message in [
        'I want QA engineer roles. Locations Chicago and Austin then Remote (US). Work modes hybrid and remote. I have five years of experience and need at least $90k.',
        'I can travel up to 25%, but prefer 10%. Extra years two. Levels Associate. Employment types Full time.',
        'I am a US citizen. I do not need sponsorship. No clearance. Willing to get clearance yes.',
        'I worked as a tester at Example Instruments from May 2016 to June 2019.',
        'Start date 2030-06-12. Notice period two weeks. Willing to relocate no. 12 per day.',
    ]:
        data = client.post(URL, json={'text': message, 'focus': data['missing'][0]}).raise_for_status().json()
    example = 'I mapped the rollout with SQL checks and taught the support team to validate the reports.'
    edit(client, application_story=example)
    data = client.get(URL).json()
    assert data['values']['application_story'] == example
    assert not data['missing'] and not data['issues']
    assert store.get(LOCAL_SCOPE, 'settings', 'finder_profile') is None
    assert not client.get('/profile').json()['application_profile']['work_authorization']
    confirm = {'confirm': True}
    client.post(URL, json=confirm).raise_for_status()
    saved = client.get(URL).json()
    assert saved['confirmed'] and not saved['missing']
    assert saved['values']['major'] == 'Computer Science'
    education = {row['key']: row['value'] for row in client.get('/profile').json()['facts']
                 if row['key'].startswith('education.') and row['status'] == 'active'}
    assert education['education.sample-university.discipline'] == 'Computer Science'
    assert len(education) == 4
    assert saved['turns'] == data['turns']
    assert saved['turns'][-1]['message'] == message
    VALIDATOR.validate(saved['profile'])
    assert saved['profile']['profile_version'] == '1.0.0'
    assert saved['values']['period'] == 'day' and saved['values']['picks'] == 12
    settings = saved_settings(store, LOCAL_SCOPE)
    assert settings.rule_profile.model_dump() == saved['profile']['criteria']
    engine = engine_criteria(settings)
    engine.validate_for_run()
    assert engine.salary_min == 90000 and engine.remote_ok
    assert engine.profile.locations.tiers == [['chicago_il', 'austin_tx'], ['remote_us']]
    app = client.get('/profile').json()['application_profile']
    assert app['work_authorization'] == {'United States': True}
    assert app['visa_sponsorship'] == {'United States': False}
    assert app['salary_expectation'] is None and app['willing_to_relocate'] is False
    saved_example, = [r for r in client.get('/profile').json()['facts'] if r['key'] == 'stories.application.example']
    assert saved_example['quote'] == example and saved_example['source_kind'] == 'interview'
    deck = client.get('/apply-deck').json()
    assert not deck['submit_enabled'] and deck['weekly']['limit'] == 84 and deck['weekly']['daily_limit'] == 12
    evidence = deck_evidence([], app, store, LOCAL_SCOPE)
    field = FormField(id='degree', name='degree', label='What is your highest degree?', type='text', raw_type='text', required=True)
    answer = from_candidate_facts(field, {}, app, None, evidence, {}, 'greenhouse', 'United States')
    assert answer.value == 'Bachelor’s'
    assert not from_candidate_facts(field.model_copy(update={'label': 'What is your highest STEM degree?'}),
                                    {}, app, None, evidence, {}, 'greenhouse', 'United States')
    edit(client, **{'years.stretch': 1, 'picks': 1000, 'period': 'week', 'salary_expectation': 112345})
    edit(client, management_experience='managed_1_4', skills=['Regression testing'], domains=['Healthcare IT'])
    client.post(URL, json=confirm).raise_for_status()
    assert client.get(URL).json()['values']['salary_expectation'] == 112345
    rules = saved_settings(store, LOCAL_SCOPE).rule_profile
    assert rules.management_experience == 'managed_1_4'
    assert rules.skills == ['Regression testing'] and rules.domains == ['Healthcare IT']
    assert client.get('/apply-deck').json()['weekly']['limit'] == 1000
    assert client.post(URL, json=confirm).json()['profile']['profile_version'] == '1.0.1'


def test_ranking_questions_are_optional_and_share_finder_choices(client):
    state = client.get(URL).raise_for_status().json()
    for key in ('management_experience', 'skills', 'domains'):
        assert key in state['optional'] and key not in state['values']
        assert criterion(key) == SCHEMA['properties']['criteria']['properties'][key]
        assert PROMPTS[key]['question'] == state['fields'][key]['description']
    options = state['fields']['management_experience']['options']
    assert list(options) == PROMPTS['management_experience']['options']
    assert all(Profile(management_experience=option).management_experience == option for option in options)
    for key, reply, expected in [('management_experience', 'Informal lead', 'informal_lead'),
                                 ('skills', 'Python, SQL', ['Python', 'SQL']),
                                 ('domains', 'Health IT', ['Health IT'])]:
        data = client.post(URL, json={'focus': key, 'text': reply}).raise_for_status().json()
        assert data['values'][key] == expected


@pytest.mark.parametrize('edits', [
    {'management_experience': 'director'}, {'skills': ['  ']}, {'domains': ['Retail', 'Retail']},
    {'years.experience': 3.25}, {'picks': True}, {'period': 'month'}, {'clearance.held': 'unknown'},
    {'work_authorization.needs_sponsorship': 'maybe'}, {'pay.minimum_annual_usd': 1234567},
    {'start_date': '2027-02-30'}, {'unknown': 1}, {'email': 'no-at-sign'},
])
def test_invalid_edits_are_atomic(client, edits):
    assert client.post(URL, json={'edits': {'city': 'Chicago', **edits}}).status_code == 422
    assert 'city' not in client.get(URL).json()['values']


def test_inconsistent_answers_remain_editable(client):
    data = edit(client, **{'locations.tiers': [['austin_tx'], ['austin_tx']],
                           'families.nearby': ['qa_test_engineer'], 'families.wanted': ['qa_test_engineer'],
                           'travel.rank_lower_above': 't26_40', 'travel.cut_above': 't0_10',
                           'authorized': False, 'work_authorization.status': 'us_citizen'})
    assert set(data['issues']) == {'locations.tiers', 'families.nearby', 'travel.rank_lower_above', 'authorized'}
    data = edit(client, **{'locations.tiers': [['austin_tx']], 'families.nearby': None,
                           'travel.rank_lower_above': 't0_10', 'authorized': True})
    assert not data['issues'] and data['values']['families.nearby'] == []
    assert data['profile'] is None


def test_incompatible_salary_policy_is_not_a_salary_answer(client):
    path = client.app.state.store.app_path.parent / 'apply-profile.json'
    path.write_text('{"salary_policy":"posting_range"}')
    assert 'salary_expectation' in client.get(URL).raise_for_status().json()['optional']


def test_exact_salary_floor_needs_no_rounding(client):
    body = {'text': 'I want QA engineer roles. Minimum pay $87,000.'}
    turn = client.post(URL, json=body).raise_for_status().json()
    assert turn['values']['pay.minimum_annual_usd'] == 87000
    assert not turn['issues']
    assert not edit(client, **{'pay.minimum_annual_usd': 90000})['issues']


def test_defer_and_clarify_without_losing_other_details(client):
    client.post(URL, json={'focus': 'legal_name', 'text': 'Skip that for now.'}).raise_for_status()
    state = client.get(URL).json()
    assert state['missing'][0] == 'email' and 'legal_name' in state['missing']
    assert 'legal_name' not in state['values']
    client.post(URL, json={'text': "I can relocate. I can't relocate. I live in Austin."}).raise_for_status()
    state = client.get(URL).json()
    assert 'willing_to_relocate' in state['issues']
    assert state['values']['city'] == 'Austin'
    result = client.post(URL, json={'focus': 'willing_to_relocate', 'text': 'Nope'}).raise_for_status().json()
    assert not result['issues'] and result['values']['willing_to_relocate'] is False


def test_spoken_correction_after_question_advances(client):
    for original, correction, key, expected in (
        ('I live in Seattle.', 'Actually, make that Portland.', 'city', 'Portland'),
        ('Minimum salary $90,000.', 'Actually make that $105,000.', 'pay.minimum_annual_usd', 105000),
    ):
        client.post(URL, json={'text': original}).raise_for_status()
        result = client.post(URL, json={'text': correction, 'focus': 'legal_name'}).raise_for_status().json()
        assert result['values'][key] == expected
        assert 'legal_name' not in result['edited']


def test_rounds_preserve_answers_and_publish_only_reviewed_searches(client, monkeypatch):
    from career_agent import interview_model

    store = client.app.state.store
    calls = []

    def extract(store, scope, run_id, resume, answers, values, fields):
        calls.append((run_id, answers))
        assert 'Taylor Placeholder' in resume
        assert answers[0]['text'] == 'Welder'
        result = {
            'legal_name': 'Taylor Placeholder', 'city': 'Chicago', 'state': 'IL', 'street_address': '1 Example Rd',
            'country': 'United States', 'phone_country': 'United States', 'phone_country_code': '+1',
            'phone': '3125550100', 'email': 'taylor@example.test', 'experience_summary': 'I fabricate steel frames.',
            'target_roles': ['Welder'], 'adjacent_roles': ['Metal Fabricator', 'Business Analyst'],
            'levels.keep': ['associate'], 'employment_types': ['full_time'], 'years.experience': 2,
            'management_experience': 'none', 'degree.held': 'associate', 'work_modes': ['on_site', 'remote'],
            'locations.tiers': [['chicago_il'], ['remote_us'], ['san_francisco_bay_area', 'new_york_ny']],
            'pay.minimum_annual_usd': 87300, 'salary_depends': True, 'travel.cut_above': 't11_25',
            'travel.rank_lower_above': 't0_10', 'work_authorization.status': 'us_citizen',
            'work_authorization.needs_sponsorship': False, 'work_countries': 'United States',
            'clearance.held': 'none', 'clearance.will_obtain': True, 'start_date': '2030-02-01',
            'has_restrictive_agreement': False, 'willing_to_relocate': True, 'notice_period': '2 weeks',
            'cover_letters': False, 'cover_letter_voice': 'Plain', 'period': 'day', 'picks': 4,
        }
        if len(answers) == 9:
            result['postal_code'] = answers[-1]['text']
        return dict(values=result, skipped=list(fields.keys() - result.keys()), issues={})

    monkeypatch.setattr(interview_model, 'extract', extract)

    def send(text):
        return client.post(URL, json={'answer': text}).raise_for_status().json()

    assert client.get(URL).json()['question']['prompt'] == 'What roles are you going after?'
    send('First thought')
    client.post(URL, json={'back': True}).raise_for_status()
    send('Welder')
    draft = client.post(URL + '/resume', files={'file': ('example.txt', RESUME.read_bytes())}).raise_for_status().json()
    assert draft['question']['index'] == 2 and draft['answers'][0]['text'] == 'Welder'
    for reply in ['Chicago', 'MIG', 'Depends on posting', 'US citizen', '1 Example Rd', '4 per day', 'No disclosures']:
        assert not calls
        draft = send(reply)
    assert draft['question']['keys'] == ['postal_code']
    assert not store.all(LOCAL_SCOPE, 'document')
    restored = client.post(URL, json={'back': True}).raise_for_status().json()
    assert restored['question']['round'] == 1 and 'cover_letter_voice' not in restored['edited']
    send('No disclosures')
    assert client.get(URL).json()['question']['keys'] == ['postal_code']
    draft = send('60601')
    assert len({run for run, _ in calls}) == 1 and len(calls) == 3
    assert draft['question'] is None and not draft['missing']
    assert draft['values']['years.stretch'] == 2
    edit(client, adjacent_roles=['Metal Fabricator'])
    client.post(URL, json={'confirm': True}).raise_for_status()
    engine = engine_criteria(saved_settings(store, LOCAL_SCOPE))
    engine.validate_for_run()
    assert engine.target_roles == ['Welder', 'Metal Fabricator']
    assert 'business analyst' not in {s.casefold() for s in engine.seed_titles}
    assert engine.profile.locations.tiers == draft['values']['locations.tiers']
    assert engine.salary_min == 87300
    assert client.get('/profile').json()['application_profile']['postal_code'] == '60601'
    assert client.get(URL).json()['confirmed']
    letter = client.get('/profile/letter').json()
    assert letter == dict(cover_letters=False, cover_letter_voice='Plain')
    client.post('/profile/letter', json={**letter, 'cover_letters': True}).raise_for_status()
    assert client.get(URL).json()['values']['cover_letters']


def test_manual_resume_prefers_stated_experience_to_elapsed_dates(client):
    content = RESUME.read_bytes() + b'\n2 years of relevant experience.\n'
    data = client.post(URL + '/resume', files={'file': ('example.txt', content)}).raise_for_status().json()
    assert data['values']['years.experience'] == 2
    assert data['cost_usd'] == 0


def test_tap_resume_position_and_title_mode_survive_reload(client):
    client.post(URL, json={'tap_step': 'levels.keep', 'include_adjacent': False,
                           'edits': {'target_roles': ['Solutions Engineer'], 'adjacent_roles': []}}).raise_for_status()
    draft = client.get(URL).json()
    assert draft['tap_step'] == 'levels.keep'
    assert client.get(URL + '/status').json()['resume_step'] == 'levels.keep'
    assert not draft['include_adjacent']
    assert draft['values']['target_roles'] == ['Solutions Engineer']
    assert not draft['confirmed']


def test_tap_filters_reach_search_and_job_decisions():
    from datetime import datetime, timedelta, timezone

    from career_agent.finder.criteria import record, rejection
    from career_agent.finder.freehire import workplace_queries
    from career_agent.finder.options import Selections, derive

    profile = Profile(locations={'tiers': [['anywhere']]}, work_modes=['hybrid'], posting_age='d1',
                      travel={'cut_above': 't41_50', 'rank_lower_above': 't11_25'})
    criteria = derive(Selections(rule_profile=profile, role_categories=['Solutions Engineer'], include_adjacent=False))
    criteria.validate_for_run()
    assert criteria.seed_titles == ['Solutions Engineer']
    assert list(workplace_queries(criteria)) == [[('work_mode', 'hybrid')]]
    now = datetime(2030, 1, 5, 12, tzinfo=timezone.utc)
    job = dict(company='Example Instruments', title='Senior Solutions Engineer', location='Hybrid in Chicago, IL',
               description='Travel 50%', posted_at=(now - timedelta(hours=23)).isoformat())
    assert not rejection(record(job), criteria, now)
    assert rejection(record(dict(job, title='Solutions Consultant')), criteria, now) == 'outside selected titles'
    assert rejection(record(dict(job, description='Travel 51%')), criteria, now) == 'travel'
    assert rejection(record(dict(job, posted_at=(now - timedelta(hours=25)).isoformat())), criteria, now)


@pytest.mark.parametrize('key,value', [('skip', ['declined']), ('company_history_tags', [])])
def test_fixed_history_filters_are_not_editable(client, key, value):
    state = client.get(URL).json()
    assert key not in state['fields']
    assert 'posting_age' in state['fields']
    assert client.post(URL, json={'edits': {'city': 'Denver', key: value}}).status_code == 422
    assert client.get(URL).json()['values'] == state['values']


def test_drafting_allows_unrelated_writers(client, monkeypatch):
    import sqlite3
    from career_agent import onboarding

    store = client.app.state.store
    original = onboarding.interview_facts

    def read(*args):
        with sqlite3.connect(store.app_path, timeout=.1) as db:
            db.execute('BEGIN IMMEDIATE')
        return original(*args)

    monkeypatch.setattr(onboarding, 'interview_facts', read)
    assert edit(client, city='Denver')['values']['city'] == 'Denver'


def test_one_extraction_per_concurrent_round(client, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from career_agent import interview_model, interview_rounds

    calls = []
    entered, release = Event(), Event()

    def extract(*args):
        calls.append(1)
        entered.set()
        assert release.wait(20)
        return dict(values={}, skipped=[], issues={})

    monkeypatch.setattr(interview_model, 'extract', extract)
    monkeypatch.setattr(interview_rounds, 'opening', lambda _: [dict(keys=['city'], prompt='City?')])
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(client.post, URL, json={'answer': 'Denver'})
        assert entered.wait(15)
        second = pool.submit(client.post, URL, json={'answer': 'Denver'})
        try:
            second.result(timeout=5)
        except TimeoutError:
            pass
        finally:
            release.set()
        assert sorted([first.result().status_code, second.result().status_code]) == [200, 422]
    assert calls == [1]


def test_confirmation_tolerates_unrelated_writes(client, monkeypatch):
    from career_agent import onboarding

    store = client.app.state.store
    original = onboarding.interview_facts

    def read(*args):
        store.event(LOCAL_SCOPE, 'other', 'progress', {})
        return original(*args)

    monkeypatch.setattr(onboarding, 'interview_facts', read)
    response = client.post(URL, json={'confirm': True})
    assert response.status_code == 422
    assert 'Finish the missing answers' in response.text


def test_failed_round_can_be_retried(client, monkeypatch):
    from career_agent import interview_model, interview_rounds

    monkeypatch.setattr(interview_rounds, 'opening', lambda _: [dict(keys=['city'], prompt='City?')])
    def fail(*args):
        raise ValueError('Extraction unavailable')

    monkeypatch.setattr(interview_model, 'extract', fail)
    assert client.post(URL, json={'answer': 'Denver'}).status_code == 422
    assert edit(client, city='Denver')['values']['city'] == 'Denver'
