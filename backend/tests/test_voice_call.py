import json

import pytest
from fastapi.testclient import TestClient

from career_agent.api import LOCAL_SCOPE, create_app
from career_agent import voice_provider, config
from career_agent.finder.queue import saved_settings


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'ROOT', tmp_path)
    for key in (*config.KEYS, 'CAREER_CONFIG_ENV_ONLY'):
        monkeypatch.delenv(key, raising=False)
    with TestClient(create_app(tmp_path)) as client:
        yield client


def record(client, answers=None, asked=(), manual=()):
    rows = [{'field': k, 'value': v if isinstance(v, str) else json.dumps(v)} for k, v in (answers or {}).items()]
    result = client.post('/profile/voice/turn', json=dict(answers=rows, asked=asked, manual=manual))
    result.raise_for_status()
    data = result.json()
    return data['draft'], json.loads(data['guidance'])


def test_server_only_key_and_resume_prompt(client, monkeypatch):
    route = '/profile/voice/session'
    payload = dict(provider='gemini')
    assert client.post(route, json=payload).status_code == 409
    result = client.patch('/settings', json=dict(gemini_api_key='fixture-private'))
    assert result.status_code == 200 and 'fixture-private' not in result.text
    assert client.get('/profile/voice').json() == dict(live_enabled=True, gemini=True, openai=False)
    assert client.post(route, json=dict(provider='openai')).status_code == 409
    record(client, {'years.experience': 2}, manual=['phone'])

    async def connect(provider, key, prompt, tool):
        assert provider == 'gemini' and key == 'fixture-private'
        assert tool['name'] == 'record_turn'
        assert '"years.experience": 2' in prompt and '"manual_do_not_ask": ["phone"]' in prompt
        return dict(token='short-lived')

    monkeypatch.setattr(voice_provider, 'create_session', connect)
    assert client.post(route, json=payload).json() == dict(token='short-lived')
    assert client.post(route, json=payload, headers={'Origin': 'https://example.org'}).status_code == 403


def test_handoff_survives_pause_and_accepts_late_answer(client):
    data, status = record(client, {'years.experience': 2, 'years.stretch': 3, 'picks': -1}, asked=['picks'])
    assert status['saved'] == {'years.experience': 2, 'years.stretch': 3}
    assert status['invalid'] == ['picks'] and not data['manual']
    data, status = record(client, asked=['picks'], manual=['phone'])
    assert 'picks' not in status['remaining']
    assert set(client.get('/profile/intake').json()['manual']) == {'phone', 'picks'}
    data, status = record(client, {'picks': 5, 'years.experience': 2.5, 'years.stretch': 2.5})
    assert data['manual'] == ['phone']
    assert data['values']['years.experience'] == 2.5
    assert not data['turns'] and not data['confirmed']
    assert client.post('/profile/intake', json={'confirm': True}).status_code == 422


def test_conflicting_answers_require_review_even_after_handoff(client):
    values = {'travel.cut_above': 't0_10', 'travel.rank_lower_above': 't26_40'}
    for _ in range(2):
        data, status = record(client, values, asked=list(values))
    assert 'travel.rank_lower_above' in data['issues']
    assert 'travel.rank_lower_above' in status['manual_do_not_ask']
    corrected = client.post('/profile/intake', json={'edits': {'travel.rank_lower_above': 't0_10'}}).json()
    assert not corrected['manual'] and not corrected['issues']


def test_review_is_the_only_publish_step(client):
    store = client.app.state.store
    truth = {
        'legal_name': 'River Example', 'email': 'river@example.org', 'phone': '3125550198',
        'city': 'Chicago', 'experience_summary': 'I test web applications.',
        'families.wanted': ['qa_test_engineer'], 'levels.keep': ['associate'],
        'employment_types': ['full_time'], 'years.experience': 2, 'years.stretch': 3,
        'degree.held': 'none', 'locations.tiers': [['remote_us'], ['chicago_il']],
        'work_modes': ['remote', 'hybrid'], 'pay.minimum_annual_usd': 90000,
        'travel.cut_above': 't11_25', 'travel.rank_lower_above': 't0_10',
        'work_authorization.status': 'us_citizen', 'work_authorization.needs_sponsorship': False,
        'clearance.held': 'none', 'clearance.will_obtain': True, 'start_date': '2030-06-12',
        'notice_period': 'two weeks', 'willing_to_relocate': False, 'picks': 10, 'period': 'week',
        'salary_expectation': 110000, 'management_experience': 'none', 'skills': ['SQL'], 'domains': ['Retail'],
    }
    data, status = record(client, truth)
    assert not data['missing'] and not data['issues'] and not data['rejected']
    assert not data['call_complete'] and status['remaining']
    data, status = record(client, manual=status['remaining'])
    assert data['call_complete'] and not status['remaining']
    assert not store.get(LOCAL_SCOPE, 'settings', 'finder_profile')
    assert not client.get('/profile').json()['application_profile']['salary_expectation']
    client.post('/profile/intake', json={'edits': {'salary_expectation': 115000}}).raise_for_status()
    client.post('/profile/intake', json={'confirm': True}).raise_for_status()
    result = client.get('/profile/intake').json()
    truth['salary_expectation'] = 115000
    assert {k: result['values'].get(k) for k in truth} == truth
    profile = saved_settings(store, LOCAL_SCOPE).rule_profile
    assert profile.years.experience == 2 and profile.years.stretch == 3
    assert profile.pay.minimum_annual_usd == 90000
    assert client.get('/profile').json()['application_profile']['salary_expectation']['amount'] == 115000


def test_unrecognized_correction_blocks_stale_answer_until_review(client):
    record(client, {'years.experience': 2})
    for _ in range(2):
        data, status = record(client, {'years.experience': 'two and a half'}, asked=['years.experience'])
    assert 'years.experience' in status['manual_do_not_ask']
    saved = client.get('/profile/intake').json()
    assert 'years.experience' in saved['issues']
    fixed = client.post('/profile/intake', json={'edits': {'years.experience': 2.5}}).json()
    assert fixed['values']['years.experience'] == 2.5
    assert not fixed['issues'] and not fixed['manual']


def test_voice_key_alone_does_not_enable_other_providers(client, monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY', 'synthetic')
    assert client.get('/profile/voice').json()['openai']
    assert not client.get('/state').json()['provider']['model_ready']


def test_sensitive_answers_stay_on_review_when_resuming(client):
    from career_agent.voice_call import instructions

    sensitive = {'eeo_gender': 'Decline to answer', 'reference': 'First synthetic contact',
                 'references.interview2.contact': 'Other synthetic contact'}
    draft, status = record(client, sensitive)
    assert set(status['private_saved']) == set(sensitive)
    resumed = client.get('/profile/intake').json()
    for key, value in sensitive.items():
        assert resumed['values'][key] == value
        assert value not in instructions(resumed)
        assert value not in json.dumps(status)


def test_job_requirement_is_a_ceiling_not_years_to_add(client):
    draft, status = record(client, {'years.maximum': 5, 'years.experience': 2})
    assert status['saved'] == {'years.experience': 2, 'years.stretch': 3}
    draft, _ = record(client, {'years.maximum': 4.5})
    assert draft['values']['years.stretch'] == 2.5
    draft, _ = record(client, {'years.maximum': 1})
    assert 'years.stretch' in draft['issues']


def test_ceiling_survives_corrections_until_candidate_specifies_extra_years(client):
    record(client, {'years.maximum': 5})
    draft, _ = record(client, {'years.experience': 2})
    assert draft['values']['years.stretch'] == 3
    draft, _ = record(client, {'years.experience': 3})
    assert draft['values']['years.stretch'] == 2
    corrected = client.post('/profile/intake', json={'edits': {'years.experience': 4}}).json()
    assert corrected['values']['years.stretch'] == 1
    record(client, {'years.stretch': 3})
    draft, _ = record(client, {'years.experience': 5})
    assert draft['values']['years.stretch'] == 3


def test_live_tool_encodings_keep_rank_and_exact_travel_limits(client):
    draft, status = record(client, {
        'locations.tiers': r'[[\"seattle_wa\"],[\"chicago_il\"]]',
        'work_modes': r'[\"hybrid\"]',
        'travel.cut_above': 't40',
        'travel.rank_lower_above': 't25',
    })
    assert status['saved'] == {
        'locations.tiers': [['seattle_wa'], ['chicago_il']],
        'work_modes': ['hybrid'],
        'travel.cut_above': 't26_40',
        'travel.rank_lower_above': 't11_25',
    }
    _, status = record(client, {'travel.cut_above': 60, 'travel.rank_lower_above': '10%'})
    assert status['saved'] == {'travel.cut_above': 't41_60', 'travel.rank_lower_above': 't0_10'}
    _, status = record(client, {'locations.tiers': ['seattle_wa']})
    assert status['saved'] == {'locations.tiers': [['seattle_wa']]}
    _, status = record(client, {'locations.tiers': ['seattle_wa', 'chicago_il'], 'travel.cut_above': 't33'})
    assert set(status['invalid']) == {'locations.tiers', 'travel.cut_above'}


def test_declining_optional_group_preserves_required_questions(client):
    draft, status = record(client, {'notice_period': 'two_weeks'}, manual=['all_optional'])
    assert status['saved'] == {'notice_period': 'two weeks'}
    assert draft['optional'] and set(draft['manual']) == set(draft['optional'])
    assert set(status['remaining']) == set(draft['missing'])
    resumed = client.get('/profile/intake').json()
    assert resumed['manual'] == draft['manual']


@pytest.mark.parametrize('legacy', [{}, {'CAREER_ALLOW_LIVE': '0'}])
def test_upgraded_profile_uses_saved_key_without_live_switch(client, tmp_path, legacy):
    (tmp_path / 'provider.json').write_text(json.dumps({**legacy, 'GEMINI_API_KEY': 'synthetic'}))
    assert client.get('/profile/voice').json() == dict(live_enabled=True, gemini=True, openai=False)


def test_keyless_resume_prefills_editable_draft(client):
    upload = client.post('/profile/voice/resume?provider=local',
                         files={'file': ('resume.txt', 'Taylor Placeholder\ntaylor@example.test\nSkills: Python')})
    upload.raise_for_status()
    draft = client.get('/profile/intake').json()
    assert draft['values']['email'] == 'taylor@example.test'
    assert 'email' in draft['resume_fields'] and not draft['confirmed']
    client.post('/profile/intake', json={'edits': {'email': 'edited@example.test'}}).raise_for_status()
    assert client.get('/profile/intake').json()['values']['email'] == 'edited@example.test'
    assert not client.app.state.store.get(LOCAL_SCOPE, 'settings', 'finder_profile')
