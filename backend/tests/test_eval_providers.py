"""New local profiles run the real structured writing steps with offline transports."""
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from career_agent import config
from career_agent.api import create_app
from career_agent.claim_checker import metered_calls
from career_agent.deck_writing import AUDIT, WRITE_ANSWERS
from career_agent.providers import BudgetStop
from career_agent.store import Store
from test_tracing import response


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'ROOT', tmp_path)
    for key in (*config.KEYS, 'CAREER_CONFIG_ENV_ONLY'):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv('CAREER_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('CAREER_ALLOW_LIVE', '1')
    return Store(tmp_path), TestClient(create_app(tmp_path))


@pytest.mark.parametrize('provider', ['codex', 'claude', 'anthropic', 'openai'])
def test_draft_and_audit_from_fresh_settings(workspace, monkeypatch, provider):
    store, client = workspace
    monkeypatch.setattr('shutil.which', lambda name: '/fake/' + name)
    changes = dict(model_provider=provider)
    paid = provider in config.API_KEYS
    if paid:
        changes.update(run_cap_usd=1, total_cap_usd=2, input_rate=1, output_rate=5)
        changes[provider + '_api_key'] = 'fixture-secret'
    saved = client.patch('/settings', json=changes)
    assert saved.status_code == 200 and 'fixture-secret' not in saved.text
    assert config.readiness()['ready']
    assert client.get('/settings').json()['model_provider'] == provider
    answer = dict(text='I tested the API. I reported issues.', fact_ids=['f1'])
    outputs = {WRITE_ANSWERS.name: dict(responses=[dict(field_id='q', answer=answer)]),
               AUDIT.name: dict(supported_indices=[0], repairs=[])}

    def run(command, **options):
        assert command[0] == '/fake/' + provider
        assert not {'OPENAI_API_KEY', 'ANTHROPIC_API_KEY'} & options['env'].keys()
        if command[1:] == ['login', 'status']:
            return subprocess.CompletedProcess(command, 0, '', 'Logged in using ChatGPT')
        if command[1:] == ['auth', 'status']:
            return subprocess.CompletedProcess(command, 0, '{"loggedIn":true,"authMethod":"claude.ai"}')
        assert 'API' in options['input']
        name = next(name for name in outputs if name in options['input'])
        payload = dict(tool=name, content=json.dumps(outputs[name]))
        if provider == 'claude':
            assert command[command.index('--tools') + 1] == ''
            assert '--strict-mcp-config' in command and '--no-session-persistence' in command
            return subprocess.CompletedProcess(command, 0, json.dumps(dict(is_error=False, structured_output=payload)))
        Path(command[command.index('-o') + 1]).write_text(json.dumps(payload))
        return subprocess.CompletedProcess(command, 0)

    def anthropic(api_key, **kwargs):
        assert provider == 'anthropic' and api_key == 'fixture-secret'
        def create(**args):
            name = args['tool_choice']['name']
            return response([dict(type='tool_use', id='tool', name=name, input=outputs[name])])
        return SimpleNamespace(messages=SimpleNamespace(count_tokens=lambda **_: SimpleNamespace(input_tokens=100),
                                                       create=create))

    def post(url, *, headers, **options):
        args = options['json']
        assert provider == 'openai' and headers['Authorization'] == 'Bearer fixture-secret'
        assert args['model'] == 'gpt-4.1-mini' and 'API' in args['input'][0]['content']
        data = dict(input_tokens=100)
        if url == 'https://api.openai.com/v1/responses':
            assert args['store'] is False and args['max_output_tokens'] > 0
            name = args['tool_choice']['name']
            call = dict(type='function_call', call_id='tool', name=name, arguments=json.dumps(outputs[name]))
            data = dict(status='completed', output=[call], usage=dict(input_tokens=100, output_tokens=20))
        else:
            assert url == 'https://api.openai.com/v1/responses/input_tokens'
        return httpx.Response(200, json=data, request=httpx.Request('POST', url))

    monkeypatch.setattr('subprocess.run', run)
    monkeypatch.setattr('anthropic.Anthropic', anthropic)
    monkeypatch.setattr('httpx.post', post)
    call = metered_calls(store, 'local', 'draft', job_id='job')
    draft = WRITE_ANSWERS.run(call, {'facts': {'f1': 'Tested the API and reported issues.'}})
    assert draft.responses[0].answer.model_dump() == answer
    assert AUDIT.run(call, {'units': [answer]}).supported_indices == [0]
    events = store.events('local', 'draft')
    assert 'fixture-secret' not in json.dumps(events)
    usage = [e['payload'] for e in events if e['kind'] == 'usage']
    assert [u['provider'] for u in usage] == [provider, provider]
    assert store.run_cost('local', 'draft')['estimated_usd'] == pytest.approx(0.0004 if paid else 0)


def test_openai_reserves_before_generation(workspace, monkeypatch):
    store, client = workspace
    saved = client.patch('/settings', json=dict(model_provider='openai', openai_api_key='fixture',
                                                input_rate=1, output_rate=5, run_cap_usd=.00001, total_cap_usd=1))
    assert saved.status_code == 200

    def count(url, **options):
        assert url.endswith('/input_tokens')
        return httpx.Response(200, json={'input_tokens': 100}, request=httpx.Request('POST', url))

    monkeypatch.setattr('httpx.post', count)
    with pytest.raises(BudgetStop):
        WRITE_ANSWERS.run(metered_calls(store, 'local', 'draft'), {})


@pytest.mark.parametrize('provider', ['codex', 'claude', 'openai'])
def test_anthropic_benchmarks_reject_other_billing_models(workspace, monkeypatch, provider):
    from career_agent.live_eval.runner import ConfigurationError, paid_readiness

    monkeypatch.setenv('CAREER_MODEL_PROVIDER', provider)
    with pytest.raises(ConfigurationError, match='USD-capped'):
        paid_readiness()


def test_claude_rejects_api_billing_before_sending_profile(workspace, monkeypatch):
    store, client = workspace
    monkeypatch.setattr('shutil.which', lambda _: '/fake/claude')
    assert client.patch('/settings', json={'model_provider': 'claude'}).status_code == 200

    def run(command, **options):
        assert command[1:] == ['auth', 'status'] and 'input' not in options
        return subprocess.CompletedProcess(command, 0, '{"loggedIn":true,"authMethod":"api_key"}')

    monkeypatch.setattr('subprocess.run', run)
    with pytest.raises(ValueError, match='claude auth login'):
        WRITE_ANSWERS.run(metered_calls(store, 'local', 'draft'), {'facts': ['private profile']})


def test_default_model_price_floor_and_key_redaction():
    from career_agent.providers import token_rates
    from career_agent.tracing import redact

    assert token_rates('gpt-4.1-mini', .1, .5, 100) == (.4, 1.6)
    assert redact('Rejected sk-proj-Example_1234') == 'Rejected [redacted]'


def test_connection_checks_leave_the_workspace_unchanged(workspace, monkeypatch):
    store, client = workspace
    monkeypatch.setattr('shutil.which', lambda _: '/fake/claude')

    def check_model(url, *, headers, timeout):
        assert url == 'https://api.openai.com/v1/models/gpt-4.1-mini'
        assert headers == {'Authorization': 'Bearer synthetic-key'}
        return httpx.Response(200)

    def check_cli(command, **options):
        assert command == ['/fake/claude', 'auth', 'status']
        return subprocess.CompletedProcess(command, 0, '{"loggedIn":true,"authMethod":"claude.ai"}')

    monkeypatch.setattr('httpx.get', check_model)
    monkeypatch.setattr('subprocess.run', check_cli)
    for changes in [dict(model_provider='openai', openai_api_key='synthetic-key'), dict(model_provider='claude')]:
        result = client.post('/settings/test', json=changes)
        assert result.json()['ok'] and 'synthetic-key' not in result.text
    assert not (store.app_path.parent / 'provider.json').exists()


def test_connect_only_saves_an_accepted_credential(workspace, monkeypatch):
    store, client = workspace

    def check_model(url, *, headers, timeout):
        assert url == 'https://api.openai.com/v1/models/gpt-4.1-mini'
        return httpx.Response(200 if headers['Authorization'] == 'Bearer synthetic-valid' else 401)

    monkeypatch.setattr('httpx.get', check_model)
    invalid = client.post('/settings/connect', json=dict(model_provider='openai', openai_api_key='synthetic-rejected'))
    assert invalid.status_code == 409 and 'synthetic-rejected' not in invalid.text
    assert not (store.app_path.parent / 'provider.json').exists()
    valid = client.post('/settings/connect', json=dict(model_provider='openai', openai_api_key='synthetic-valid'))
    assert valid.status_code == 200 and 'synthetic-valid' not in valid.text
    assert valid.json()['openai_key_set'] and valid.json()['model_provider'] == 'openai'
    assert config.readiness()['ready']
    assert config.provider_settings(store.app_path.parent)['OPENAI_API_KEY'] == 'synthetic-valid'
