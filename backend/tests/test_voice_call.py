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


def test_recruiter_replay_from_keyless_upload_through_confirmation(client, monkeypatch):
    from datetime import date, timedelta
    from career_agent import voice_resume, voice_call
    from career_agent.finder.options import search_terms

    source = dict(
        legal_name='Robin Example', email='robin@example.test', phone='312-555-0119',
        city='Chicago', state='IL', location='Chicago, IL', github_url='github.com/synthetic-example',
        skills=['Python', 'SQL', 'FHIR'],
        jobs=[
            dict(previous_company='Example AI Lab', previous_title='Founder', previous_start='January 2024',
                 previous_end='Present', previous_duties='Built AI assistants in Python.'),
            dict(previous_company='Example Health IT', previous_title='Implementation PM', previous_start='January 2020',
                 previous_end='December 2023', previous_duties='Led onboarding for healthcare software using SQL.'),
        ],
        education=[dict(school='Sample University', credential='BS', major='Computer Science', school_dates='2015 - 2019')],
    )
    document = '\n'.join([v for v in source.values() if isinstance(v, str)] +
                         ['Skills: ' + ', '.join(source['skills']), 'Experience'] +
                         [' | '.join(row.values()) for row in source['jobs'] + source['education']])
    client.post('/profile/voice/resume?provider=local', files={'file': ('sample.txt', document)}).raise_for_status()
    client.patch('/settings', json={'gemini_api_key': 'synthetic'}).raise_for_status()

    async def extract(provider, key, text):
        assert 'Implementation PM' in text
        return source, {'model': 'fixture'}

    async def connect(provider, key, prompt, tool):
        assert 'What roles are you going after?' in prompt
        assert 'Sample University' in prompt and 'Implementation PM' in prompt
        return {'token': 'fixture'}

    monkeypatch.setattr(voice_resume, '_extract', extract)
    monkeypatch.setattr(voice_provider, 'create_session', connect)
    client.post('/profile/voice/session', json={'provider': 'gemini'}).raise_for_status()
    draft = client.get('/profile/intake').json()
    prefilled = set(draft['values'])
    imported = set(draft['resume_fields'])
    assert {'previous_company', 'previous_title', 'previous_duties', 'school', 'credential', 'degree.held',
            'years.experience', 'github_url', 'current_company', 'skills'} <= imported
    assert draft['values']['years.stretch'] == 2
    assert draft['values']['degree.held'] == 'bachelor'
    answers = {
        'families.wanted': ['solutions_technical_consulting'], 'skills': ['TypeScript'],
        'families.nearby': ['solutions_architect', 'technical_account_manager'],
        'levels.keep': ['associate'], 'employment_types': ['full_time'],
        'locations.tiers': [['chicago_il'], ['san_francisco_bay_area', 'new_york_ny'], ['remote_us']],
        'work_modes': ['remote', 'hybrid'], 'willing_to_relocate': True,
        'pay.minimum_annual_usd': 70000, 'salary_expectation': 'posting',
        'travel.cut_above': '25%', 'travel.rank_lower_above': '10%', 'posting_age': 'd7',
        'picks': 10, 'period': 'week', 'work_authorization.status': 'us_citizen', 'authorized': True,
        'work_authorization.needs_sponsorship': False, 'clearance.held': 'none', 'clearance.will_obtain': True,
        'start_date': 'two weeks from now', 'notice_period': 'two weeks', 'has_restrictive_agreement': False,
        'cover_letters': True, 'cover_letter_voice': 'warm', 'street_address': '100 Example Street',
        'postal_code': '60601', 'country': 'United States', 'work_countries': 'United States',
        'linkedin_url': 'https://linkedin.com/in/synthetic-example', 'website': 'https://example.test',
        'management_experience': 'informal_lead', 'domains': ['Health IT', 'AI'],
    }
    fragments = {'families.wanted': 'Technical consultant, implementation, onboarding and forward deployed engineer.',
                 'locations.tiers': 'Chicago, then remote, then SF and NYC.'}
    skipped = {'reference', 'portfolio_url', *(k for k in draft['fields'] if k.startswith('eeo_'))}
    status = json.loads(voice_call.guidance(draft))
    assert status['next'] == 'What roles are you going after?'
    asked = set()
    while status['remaining']:
        ids = status['ask_ids']
        assert ids and not asked.intersection(ids), status
        assert not (set(ids) & imported - {'skills'})
        if 'families.nearby' in ids:
            assert 'adjacent' in status['next'] and not draft['values']['families.nearby']
        if 'clearance.will_obtain' in ids:
            assert status['next'] == 'Would you get a security clearance if required?'
        if 'linkedin_url' in ids:
            assert 'Paste your LinkedIn URL now' in status['next']
        if 'eeo_gender' in ids:
            assert 'voluntary' in status['next'] and 'skip' in status['next']
        asked.update(ids)
        notes = [dict(field=k, value=answers[k]) for k in ids if k not in skipped]
        body = dict(answers=notes, asked=ids, manual=sorted(skipped.intersection(ids)), transcript=fragments.get(ids[0], ''))
        result = client.post('/profile/voice/turn', json=body).raise_for_status().json()
        draft, status = result['draft'], json.loads(result['guidance'])
        assert not status['invalid'] and not draft['issues']
    assert asked == answers.keys() | skipped
    assert draft['call_complete'] and not draft['missing'] and set(draft['manual']) == skipped
    assert set(draft['fields']) == draft['values'].keys() | skipped
    print('Fields, imported, prefilled, asked, filled, deferred:', len(draft['fields']), len(imported),
          len(prefilled), len(asked), len(draft['values']), len(skipped))
    client.post('/profile/intake', json={'confirm': True}).raise_for_status()
    saved = client.get('/profile/intake').json()
    values = saved['values']
    assert saved['confirmed'] and not saved['missing']
    assert values['skills'] == ['Python', 'SQL', 'FHIR', 'TypeScript']
    from career_agent.profile_facts import profile_facts
    facts = profile_facts(client.app.state.store, LOCAL_SCOPE)
    assert {f['value'] for f in facts if f['category'] == 'skills'} == set(values['skills'])
    assert values['start_date'] == (date.today() + timedelta(days=14)).isoformat()
    assert values['locations.tiers'] == [['chicago_il'], ['remote_us'], ['san_francisco_bay_area', 'new_york_ny']]
    assert values['skip'] == ['declined', 'applied']
    assert values['school'] == 'Sample University' and values['previous_company'] == 'Example Health IT'
    for key in answers.keys() - fragments.keys() - {'skills', 'start_date', 'travel.cut_above', 'travel.rank_lower_above'}:
        assert values[key] == answers[key], key
    profile = saved_settings(client.app.state.store, LOCAL_SCOPE).rule_profile
    assert {'technical consultant', 'implementation', 'onboarding', 'forward deployed engineer'} <= set(search_terms(profile))
    assert client.get('/apply-deck/cover-letters').json() == {'cover_letters': True, 'cover_letter_voice': 'warm'}


def test_list_notes_accumulate_until_an_explicit_correction(client):
    record(client, {'skills': ['SQL']})
    notes = [dict(field='skills', value=[name]) for name in ['Python', 'sql', 'FHIR']]
    draft = client.post('/profile/voice/turn', json={'answers': notes}).json()['draft']
    assert draft['values']['skills'] == ['SQL', 'Python', 'FHIR']
    draft = client.post('/profile/voice/turn', json={'answers': notes[:1], 'replace': ['skills']}).json()['draft']
    assert draft['values']['skills'] == ['Python']


def test_disclosures_offer_then_individual_answers_and_scoped_skip(client):
    data, _ = record(client)
    eeo = [k for k in data['optional'] if k.startswith('eeo_')]
    other = [k for k in data['missing'] + data['optional'] if k not in eeo]
    _, offer = record(client, manual=other)
    assert offer['ask_ids'] == eeo
    opted = client.post('/profile/voice/turn', json=dict(asked=eeo, disclosures=True)).json()
    assert json.loads(opted['guidance'])['ask_ids'] == eeo[:1]
    _, status = record(client, {eeo[0]: 'Decline to answer'}, asked=eeo[:1])
    assert status['ask_ids'] == eeo[1:2]
    skipped = client.post('/profile/voice/turn', json=dict(disclosures=False)).json()['draft']
    assert skipped['call_complete'] and set(skipped['manual']) == set(other + eeo[1:])


def test_disabled_letters_cannot_leave_an_invisible_issue(client):
    record(client, dict(cover_letters=True, cover_letter_voice='friendly'))
    data, _ = record(client, dict(cover_letters=False))
    assert 'cover_letter_voice' not in data['issues'] and 'cover_letter_voice' not in data['optional']


def test_nearby_confirmation_cannot_promote_suggestions_to_primary_targets(client):
    primary = ['implementation_onboarding']
    record(client, {'families.wanted': primary})
    data, _ = record(client, {'families.wanted': primary + ['solutions_architect']}, asked=['families.nearby'])
    assert data['values']['families.wanted'] == primary
    assert data['values']['families.nearby'] == ['solutions_architect']


def test_earlier_skills_survive_upload_and_still_invite_additions(client):
    record(client, {'skills': ['SQL']})
    result = client.post('/profile/voice/resume?provider=local', files={'file': ('sample.txt', 'Robin Example\nrobin@example.test\nSkills: Python')})
    assert result.json()['values']['skills'] == ['SQL', 'Python']
    assert 'skills' in client.get('/profile/intake').json()['optional']
    data, _ = record(client, asked=['skills'])
    assert 'skills' not in data['optional']
