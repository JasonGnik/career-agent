import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from career_agent.api import LOCAL_SCOPE, create_app
from career_agent.profile_facts import refresh_imports

BASE = Path(__file__).parent / 'fixtures' / 'profile' / 'resume.txt'
INTAKE = '/profile/intake'


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv('CAREER_CONFIG_ENV_ONLY', '1')
    with TestClient(create_app(tmp_path)) as client:
        monkeypatch.setenv('CAREER_ALLOW_LIVE', '1')
        for provider in ['GEMINI', 'OPENAI']:
            monkeypatch.setenv(provider + '_API_KEY', 'sample-credential')
        yield client


@pytest.mark.parametrize(('provider', 'domain', 'model'), [
    ('openai', 'api.openai.com', 'gpt-5.4-mini'),
    ('gemini', 'generativelanguage.googleapis.com', 'gemini-3.5-flash-lite'),
])
def test_only_reviewed_resume_reaches_finder_and_applications(client, monkeypatch, provider, domain, model):
    store = client.app.state.store
    document = BASE.read_text() + """
    2 years of experience in healthcare software
    QA Analyst at Sample Labs | 2019 - 2021
    Built API tests with Postman.
    Analyst at Demo Partners | 2017 - 2019
    """
    extracted = dict(
        years_quote='2 years of experience', legal_name='Imagined Person', email='misread@example.org',
        skills=['SQL', 'Postman', 'Fabricated tool'], domains=['healthcare', 'invented sector'],
        authorized=True, eeo_gender='unspecified', **{'families.wanted': ['qa_test_engineer']},
        jobs=[
            dict(previous_company='Sample Tool Company', previous_title='QA Engineer', previous_start='August 2021',
                 previous_end='Present', previous_duties='Used Python to test 12 synthetic devices.'),
            dict(previous_company='Sample Labs', previous_title='QA Analyst', previous_start='2019',
                 previous_end='2021', previous_duties='Built API tests with Postman.'),
            dict(previous_company='Demo Partners', previous_title='Analyst', previous_start='2017', previous_end='2019'),
        ],
        education=[dict(school='Sample University', credential='BS', major='Computer Science', school_dates='2017 - 2021')],
    )

    async def post(self, url, headers, **kwargs):
        payload = kwargs['json']
        assert httpx.URL(url).host == domain and headers['Authorization'] == 'Bearer sample-credential'
        assert payload['model'] == model
        assert 'Taylor Placeholder' in payload['messages'][1]['content']
        return httpx.Response(200, request=httpx.Request('POST', url), json={
            'choices': [{'message': {'content': json.dumps(extracted)}}],
            'usage': dict(prompt_tokens=1100, completion_tokens=90, prompt_tokens_details=dict(cached_tokens=500)),
        })

    monkeypatch.setattr(httpx.AsyncClient, 'post', post)
    client.post(INTAKE, json={'edits': {'city': 'Denver'}}).raise_for_status()
    upload = client.post('/profile/voice/resume?provider=' + provider, files={'file': ('test.txt', document)})
    upload.raise_for_status()
    assert 'sample-credential' not in upload.text
    assert upload.json()['resume_usage'] == dict(model=model, input_tokens=1100, output_tokens=90, cached_tokens=500)
    draft = client.get(INTAKE).json()
    assert draft['resume_name'] == 'test.txt'
    values = draft['values']
    truth = {
        'legal_name': 'Taylor Placeholder', 'email': 'taylor@example.test', 'city': 'Denver',
        'current_title': 'QA Engineer', 'current_company': 'Sample Tool Company',
        'previous_company': 'Sample Labs', 'previous_title': 'QA Analyst',
        'previous_duties': 'Built API tests with Postman.', 'experience.interview2.company': 'Demo Partners',
        'school': 'Sample University', 'major': 'Computer Science', 'degree.held': 'bachelor',
        'years.experience': 2, 'domains': ['healthcare'],
    }
    assert {k: values[k] for k in truth} == truth
    assert set(values['skills']) == {'Postman', 'SQL', 'Python'}
    assert 'previous_duties' in client.get(INTAKE).json()['resume_fields']
    client.post(INTAKE, json={'edits': {'previous_duties': None}}).raise_for_status()
    assert 'previous_duties' not in client.get(INTAKE).json()['values']
    truth.pop('previous_duties')
    assert not set(values).intersection({'authorized', 'eeo_gender', 'families.wanted'})
    assert not store.all(LOCAL_SCOPE, 'document')
    assert not store.get(LOCAL_SCOPE, 'settings', 'finder_resume')
    assert not client.get('/profile').json()['application_profile']['email']
    assert client.post(INTAKE, json={'confirm': True}).status_code == 422
    edits = {
        'email': 'corrected@example.org', 'families.wanted': ['qa_test_engineer'], 'levels.keep': ['associate'],
        'employment_types': ['full_time'], 'years.stretch': 3, 'locations.tiers': [['remote_us']],
        'work_modes': ['remote'], 'pay.minimum_annual_usd': 90000, 'travel.cut_above': 't11_25',
        'travel.rank_lower_above': 't0_10', 'work_authorization.status': 'us_citizen',
        'work_authorization.needs_sponsorship': False, 'clearance.held': 'none', 'clearance.will_obtain': True,
        'start_date': '2030-06-12', 'notice_period': 'two weeks', 'willing_to_relocate': False,
        'picks': 10, 'period': 'week',
    }
    client.post(INTAKE, json={'edits': edits}).raise_for_status()
    client.post(INTAKE, json={'confirm': True}).raise_for_status()
    refresh_imports(store, LOCAL_SCOPE)
    saved = client.get(INTAKE).json()
    assert saved['confirmed'] and saved['resume_name'] == 'test.txt'
    truth.update(edits)
    assert {k: saved['values'][k] for k in truth} == truth
    assert client.get('/profile').json()['application_profile']['email'] == edits['email']
    selected = store.get(LOCAL_SCOPE, 'settings', 'finder_resume')['document_id']
    assert client.get('/documents/' + selected + '/original').content == document.encode()


def test_resume_failure_is_private_and_preserves_existing_draft(client, monkeypatch):
    client.post(INTAKE, json={'edits': {'city': 'Denver'}}).raise_for_status()

    async def fail(self, url, **kwargs):
        return httpx.Response(401, request=httpx.Request('POST', url), text='sample-credential')

    monkeypatch.setattr(httpx.AsyncClient, 'post', fail)
    path = '/profile/voice/resume?provider=openai'
    assert client.post(path, files={'file': ('bad.pdf', b'bad')}).status_code == 422
    response = client.post(path, files={'file': ('test.txt', BASE.read_bytes())})
    assert response.status_code == 502 and 'sample-credential' not in response.text
    draft = client.get(INTAKE).json()
    assert not draft['resume_name'] and draft['values']['city'] == 'Denver'
