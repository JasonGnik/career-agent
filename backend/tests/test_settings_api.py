import json
from urllib.parse import parse_qs, urlsplit

import httpx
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
    path.write_text(json.dumps({'CAREER_TAILOR_MODEL': 'existing', 'RETIRED_API_KEY': 'obsolete'}))
    before = client.get('/settings').json()
    assert before['submit_enabled'] is False
    assert before['model_provider'] == 'anthropic'
    assert not before['anthropic_key_set']

    changes = dict(model_provider='codex', anthropic_api_key='synthetic-model-key',
                   run_cap_usd=0.5, total_cap_usd=4,
                   input_rate=0.3, output_rate=1.5)
    saved = client.patch('/settings', json=changes)
    assert saved.status_code == 200
    assert 'RETIRED_API_KEY' not in json.loads(path.read_text())
    assert saved.json()['anthropic_key_set']
    assert saved.json()['model_provider'] == 'codex'
    assert path.stat().st_mode & 0o777 == 0o600
    assert config.model_provider(config.settings()) == 'codex'
    assert config.settings()['CAREER_TAILOR_MODEL'] == 'existing'
    edited = client.patch('/settings', json={'anthropic_api_key': '  ', 'model_provider': 'anthropic'})
    assert edited.status_code == 200
    values = config.settings()
    assert values['ANTHROPIC_API_KEY'] == changes['anthropic_api_key']
    status = config.readiness(values)
    assert status['configured'] and status['ready']
    assert (status['run_cap'], status['total_cap']) == (0.5, 4)
    reloaded = TestClient(create_app(tmp_path))
    assert reloaded.get('/settings').json() == edited.json()
    for response in (saved, edited, reloaded.get('/settings'), reloaded.get('/state?developer=true')):
        assert 'synthetic-' not in response.text


@pytest.mark.parametrize('invalid', [
    {'model_provider': 'unsupported'}, {'CAREER_ALLOW_LIVE': '1'}, {'run_cap_usd': -1},
    {'total_cap_usd': 2, 'run_cap_usd': 3}, {'openai_api_key': ['synthetic-private']},
    {'input_rate': True}, {'output_rate': 'inf'}, {'anthropic_api_key': 'synthetic-private\ninvalid'},
    {'codex_model': '--unsafe'}, {'codex_model': 'two names'}, {'codex_model': ''},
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


def test_key_alone_enables_model_with_spending_limits(client, tmp_path):
    saved = client.patch('/settings', json={'anthropic_api_key': 'synthetic-model-key'}).json()
    assert saved['model'] == 'claude-haiku-5-5'
    assert (saved['input_rate'], saved['output_rate']) == (.10, .50)
    assert (saved['run_cap_usd'], saved['total_cap_usd']) == (1, 10)
    assert saved['live_enabled'] and config.readiness()['ready']
    assert 'CAREER_ALLOW_LIVE' not in json.loads((tmp_path / 'provider.json').read_text())
    state = TestClient(create_app(tmp_path)).get('/state').json()
    assert state['live_enabled'] and state['provider']['model_ready']
    assert state['provider']['ready'] and state['provider']['missing'] == []


def test_environment_controls_live_mode_and_model_pricing(client, monkeypatch):
    monkeypatch.setenv('CAREER_ALLOW_LIVE', '0')
    monkeypatch.setenv('CAREER_OPPORTUNITY_MODEL', 'claude-sonnet-4-6')
    response = client.patch('/settings', json={'anthropic_api_key': 'test'}).json()
    assert (response['input_rate'], response['output_rate']) == (3, 15)
    assert not response['live_enabled'] and not config.readiness()['ready']


@pytest.mark.parametrize(('status', 'expected'), [
    (200, 'ok'), (401, 'invalid_key'), (403, 'model_access'), (429, 'rate_limit'), (None, 'network'),
])
def test_check_unsaved_key_has_no_side_effects(client, monkeypatch, tmp_path, status, expected):
    def check(url, *, headers, timeout):
        assert url == 'https://api.anthropic.com/v1/models'
        assert headers == {'x-api-key': 'synthetic-private', 'anthropic-version': '2023-06-01'}
        if status == 200:
            return httpx.Response(200, json={'data': [{'id': 'claude-haiku-5-5'}]})
        if not status:
            raise httpx.ConnectTimeout('synthetic-private')
        return httpx.Response(status, text='synthetic-private')

    monkeypatch.setattr(httpx, 'get', check)
    response = client.post('/settings/test', json={'anthropic_api_key': 'synthetic-private'})
    assert response.json()['code'] == expected and response.json()['ok'] == (status == 200)
    assert 'synthetic-private' not in response.text and not (tmp_path / 'provider.json').exists()


@pytest.mark.parametrize(('provider', 'status', 'error', 'expected'), [
    ('anthropic', 200, {}, 'provider_error'),
    ('anthropic', 401, {}, 'invalid_key'),
    ('anthropic', 402, {'type': 'billing_error'}, 'no_credits'),
    ('anthropic', 400, {'message': 'Your credit balance is too low'}, 'no_credits'),
    ('openai', 429, {'code': 'insufficient_quota'}, 'no_credits'),
    ('openai', 429, {'code': 'rate_limit_exceeded'}, 'rate_limit'),
    ('gemini', 400, {'status': 'INVALID_ARGUMENT'}, 'invalid_key'),
    ('gemini', 403, {'details': [{'reason': 'BILLING_DISABLED'}]}, 'no_credits'),
    ('gemini', 503, {}, 'provider_error'),
    ('openai', None, {}, 'network'),
])
def test_rejected_replacement_preserves_settings(client, monkeypatch, tmp_path, caplog,
                                                provider, status, error, expected):
    def check(url, *, headers, timeout):
        if status is None:
            raise httpx.ConnectTimeout('synthetic-private')
        return httpx.Response(status, json={'error': error, 'debug': 'synthetic-private'})

    monkeypatch.setattr(httpx, 'get', check)
    key = f'{provider}_api_key'
    assert client.patch('/settings', json={key: 'old-key', 'model_provider': provider}).is_success
    path = tmp_path / 'provider.json'
    before = path.read_bytes()
    changes = {key: 'synthetic-private', 'model_provider': provider}
    result = client.post('/settings/test', json=changes)
    assert result.json()['code'] == expected
    rejected = client.post('/settings/connect', json=changes)
    assert rejected.status_code == 409
    assert rejected.json()['detail'] == result.json()['message']
    assert 'synthetic-private' not in result.text + rejected.text + caplog.text
    assert path.read_bytes() == before


@pytest.mark.parametrize(('status', 'expected'), [(200, 'ok'), (404, 'model_access')])
def test_model_missing_from_first_page_is_checked_directly(client, monkeypatch, status, expected):
    def check(url, *, headers, timeout):
        if url == 'https://api.anthropic.com/v1/models':
            return httpx.Response(200, json={'data': [{'id': 'another-model'}], 'has_more': True})
        assert url == 'https://api.anthropic.com/v1/models/claude-haiku-5-5'
        return httpx.Response(status)

    monkeypatch.setattr(httpx, 'get', check)
    response = client.post('/settings/test', json={'anthropic_api_key': 'synthetic-key'})
    assert response.json()['code'] == expected


def test_codex_detection_authentication_and_switching(client, monkeypatch):
    import subprocess
    from career_agent.grounded_writing import grounded_run

    choice = {'model_provider': 'codex'}
    monkeypatch.setattr(config.shutil, 'which', lambda _: None)
    assert not client.get('/settings').json()['codex_available']
    assert client.post('/settings/test', json=choice).json()['code'] == 'missing_cli'
    monkeypatch.setattr(config.shutil, 'which', lambda _: '/fake/codex')
    assert client.get('/settings').json()['codex_available']

    def login(command, **options):
        assert command == ['/fake/codex', 'login', 'status']
        return subprocess.CompletedProcess(command, 0, '', output)

    monkeypatch.setattr(subprocess, 'run', login)
    output = 'Logged in using an API key synthetic-private'
    response = client.post('/settings/test', json=choice)
    assert response.json()['code'] == 'unauthenticated_cli' and 'synthetic-private' not in response.text
    output = 'Logged in using ChatGPT'
    assert client.post('/settings/test', json=choice).json()['ok']
    assert client.patch('/settings', json=choice).status_code == 200
    with grounded_run(client.app.state.store, 'local-candidate', {}, {}, 'draft', result_type='draft', summary='Draft'):
        pass
    state = client.get('/state').json()
    assert state['provider']['model_ready'] and state['runs'][0]['mode'] == 'codex'
    assert state['model'] == 'gpt-6.3-astra'
    assert client.patch('/settings', json={'model_provider': 'anthropic', 'anthropic_api_key': 'test'}).status_code == 200
    assert client.get('/state').json()['model'] == 'claude-haiku-5-5'


def test_codex_model_persists_and_environment_takes_precedence(client, tmp_path, monkeypatch):
    from career_agent.providers import BudgetStop, create_provider
    monkeypatch.setattr(config.shutil, 'which', lambda _: '/fake/codex')
    assert client.get('/settings').json()['codex_model'] == 'gpt-6.3-astra'
    choice = {'model_provider': 'codex', 'codex_model': 'gpt-test-2'}
    assert client.patch('/settings', json=choice).status_code == 200
    assert TestClient(create_app(tmp_path)).get('/settings').json()['codex_model'] == 'gpt-test-2'
    provider = create_provider(client.app.state.store, 'one', 'run')
    assert provider.model == 'gpt-test-2'
    monkeypatch.setenv('CAREER_CODEX_MODEL', 'gpt-test-3')
    assert 'codex_model' in client.get('/settings').json()['locked']
    assert client.patch('/settings', json=choice).status_code == 409
    with pytest.raises(BudgetStop, match='Model changed'):
        provider.generate([], [], 'Draft.')


def test_rotating_key_and_reducing_limits_stop_stale_calls(client, monkeypatch):
    from types import SimpleNamespace
    from career_agent.providers import BudgetStop, create_provider

    def count_tokens(**kwargs):
        assert client.patch('/settings', json={'run_cap_usd': .0001}).status_code == 200
        return SimpleNamespace(input_tokens=500)

    keys = []

    def sdk(api_key, **kwargs):
        keys.append(api_key)
        return SimpleNamespace(messages=SimpleNamespace(
            count_tokens=count_tokens,
            create=lambda **_: pytest.fail('Budget should prevent generation')))

    monkeypatch.setattr('anthropic.Anthropic', sdk)
    store = client.app.state.store
    client.patch('/settings', json={'anthropic_api_key': 'first'})
    stale = create_provider(store, 'one', 'run')
    client.patch('/settings', json={'anthropic_api_key': 'second'})
    with pytest.raises(BudgetStop, match='key changed'):
        stale.generate([], [], 'draft')
    model = create_provider(store, 'one', 'run')
    assert keys == ['first', 'second']
    with pytest.raises(BudgetStop, match='Spending cap'):
        model.generate([], [], 'draft')
    response = client.patch('/settings', json={'anthropic_api_key': 'third'})
    assert response.json()['run_cap_usd'] == .0001


def test_pause_during_backoff_prevents_paid_retry(client, monkeypatch):
    from types import SimpleNamespace
    from career_agent.providers import BudgetStop, create_provider

    class RateLimitError(Exception):
        pass

    attempts = []

    def generate(**kwargs):
        attempts.append(1)
        raise RateLimitError()

    messages = SimpleNamespace(count_tokens=lambda **_: SimpleNamespace(input_tokens=500), create=generate)
    monkeypatch.setattr('anthropic.Anthropic', lambda **_: SimpleNamespace(messages=messages))
    monkeypatch.setattr('career_agent.providers.time.sleep',
                        lambda _: monkeypatch.setenv('CAREER_ALLOW_LIVE', '0'))
    client.patch('/settings', json={'anthropic_api_key': 'first'})
    model = create_provider(client.app.state.store, 'one', 'run')
    with pytest.raises(BudgetStop, match='paused'):
        model.generate([], [], 'draft')
    assert len(attempts) == 1


def test_review_provider_has_independent_write_only_key_and_reasoning(client):
    assert client.get('/settings').json()['answer_provider'] == 'anthropic'
    changes = dict(answer_provider='meta', answer_effort='medium', meta_model_api_key='fixture-private')
    saved = client.patch('/settings', json=changes)
    assert saved.is_success and 'fixture-private' not in saved.text
    settings = client.get('/settings').json()
    assert settings['model_provider'] == 'anthropic' and settings['meta_model_key_set']
    assert config.answer_provider() == ('meta', 'medium')
    assert client.patch('/settings', json=dict(answer_effort='other')).status_code == 422
