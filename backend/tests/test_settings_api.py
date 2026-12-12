import json
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from career_agent import config
from career_agent.api import create_app
from career_agent.google_tools import GMAIL_SCOPE, GoogleTools, private_write


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'ROOT', tmp_path)
    for key in (*config.KEYS, 'CAREER_CONFIG_ENV_ONLY'):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv('CAREER_DATA_DIR', str(tmp_path))
    return TestClient(create_app(tmp_path))


def test_write_only_settings_survive_reload_and_reach_provider(tmp_path, client):
    path = tmp_path / 'provider.json'
    path.write_text(json.dumps({'CAREER_TAILOR_MODEL': 'existing'}))
    before = client.get('/settings').json()
    assert before['model_provider'] == 'anthropic'
    assert not before['anthropic_key_set'] and not before['tavily_key_set']

    changes = dict(model_provider='codex', anthropic_api_key='synthetic-model-key',
                   tavily_api_key='synthetic-search-key', run_cap_usd=0.5, total_cap_usd=4,
                   input_rate=0.3, output_rate=1.5)
    saved = client.patch('/settings', json=changes)
    assert saved.status_code == 200
    assert saved.json()['anthropic_key_set'] and saved.json()['tavily_key_set']
    assert saved.json()['model_provider'] == 'codex'
    assert path.stat().st_mode & 0o777 == 0o600
    assert config.model_provider(config.settings()) == 'codex'
    assert config.settings()['CAREER_TAILOR_MODEL'] == 'existing'
    edited = client.patch('/settings', json={'anthropic_api_key': '  ', 'model_provider': 'anthropic'})
    assert edited.status_code == 200
    values = config.settings()
    assert values['ANTHROPIC_API_KEY'] == changes['anthropic_api_key']
    assert values['TAVILY_API_KEY'] == changes['tavily_api_key']
    status = config.readiness(values)
    assert status['configured'] and not status['ready']
    assert (status['run_cap'], status['total_cap']) == (0.5, 4)
    reloaded = TestClient(create_app(tmp_path))
    assert reloaded.get('/settings').json() == edited.json()
    for response in (saved, edited, reloaded.get('/settings'), reloaded.get('/state?developer=true')):
        assert 'synthetic-' not in response.text


@pytest.mark.parametrize('invalid', [
    {'model_provider': 'unsupported'}, {'CAREER_ALLOW_LIVE': '1'}, {'run_cap_usd': -1},
    {'total_cap_usd': 2, 'run_cap_usd': 3}, {'tavily_api_key': ['synthetic-private']},
    {'input_rate': True}, {'output_rate': 'inf'}, {'anthropic_api_key': 'synthetic-private\ninvalid'},
])
def test_settings_validation_never_reflects_request(client, tmp_path, invalid):
    response = client.patch('/settings', json={'anthropic_api_key': 'synthetic-private', **invalid})
    assert response.status_code == 422
    assert 'synthetic-private' not in response.text
    assert not (tmp_path / 'provider.json').exists()


def test_settings_respect_environment_and_never_persist_it(client, tmp_path, monkeypatch):
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'synthetic-env')
    (tmp_path / '.env').write_text('CAREER_TOTAL_CAP_USD=3\n')
    current = client.get('/settings').json()
    assert current['anthropic_key_set'] and current['total_cap_usd'] == 3
    assert set(current['locked']) == {'anthropic_api_key', 'total_cap_usd'}
    assert client.patch('/settings', json={'total_cap_usd': 4}).status_code == 409
    assert client.patch('/settings', json={'run_cap_usd': 4}).status_code == 422
    assert client.patch('/settings', json={'run_cap_usd': 2}).status_code == 200
    assert json.loads((tmp_path / 'provider.json').read_text()) == {'CAREER_RUN_CAP_USD': '2.0'}
    monkeypatch.setenv('CAREER_CONFIG_ENV_ONLY', '1')
    assert client.patch('/settings', json={'model_provider': 'codex'}).status_code == 409
    assert client.get('/settings').json()['run_cap_usd'] is None


def test_gmail_setup_reuses_local_read_only_oauth(client, tmp_path, monkeypatch):
    from google_auth_oauthlib.flow import InstalledAppFlow

    assert not client.get('/settings').json()['gmail_connected']
    assert client.post('/settings/gmail/connect').status_code == 409
    private_write(tmp_path / 'google/client_secret.json', json.dumps({'installed': {
        'client_id': 'fixture.apps.googleusercontent.com', 'client_secret': 'synthetic-private',
        'auth_uri': 'https://accounts.google.com/o/oauth2/auth', 'token_uri': 'https://oauth2.googleapis.com/token',
        'redirect_uris': ['http://localhost']}}))

    def simulate_consent(flow, **kwargs):
        assert not kwargs['open_browser'] and not kwargs['authorization_prompt_message']
        flow.redirect_uri = 'http://127.0.0.1:8765/'
        flow.authorization_url(access_type='offline', prompt='consent')
        raise TimeoutError('synthetic-private')

    monkeypatch.setattr(InstalledAppFlow, 'run_local_server', simulate_consent)
    start = client.post('/settings/gmail/connect')
    assert start.status_code == 200 and 'synthetic-private' not in start.text
    params = parse_qs(urlsplit(start.json()['url']).query)
    assert params['scope'] == [GMAIL_SCOPE] and params['code_challenge_method'] == ['S256']

    def failed_check(self):
        raise ValueError('synthetic-private')

    monkeypatch.setattr(GoogleTools, 'check_connection', failed_check)
    failure = client.post('/settings/gmail/check')
    assert failure.status_code == 409 and 'synthetic-private' not in failure.text
    monkeypatch.setattr(GoogleTools, 'check_connection', lambda self: {'connected': True, 'email': 'private'})
    assert client.post('/settings/gmail/check').json() == {'connected': True}
