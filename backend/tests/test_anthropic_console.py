import os
import sys
from time import monotonic, sleep

import httpx
import httpx2
import pytest
from fastapi.testclient import TestClient

from career_agent import config
from career_agent.api import create_app
from career_agent.providers import BudgetStop, create_provider


def test_console_oauth_is_local_and_uses_metered_anthropic_requests(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'ROOT', tmp_path)
    for key in (*config.KEYS, 'CAREER_CONFIG_ENV_ONLY', 'CAREER_ISOLATED_PROFILE', 'ANTHROPIC_AUTH_TOKEN'):
        monkeypatch.delenv(key, raising=False)
    cli = tmp_path / 'ant'
    cli.write_text(f'#!{sys.executable}\n' + '''
import os, sys
from pathlib import Path

assert not {'ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN'} & os.environ.keys()
root = Path(os.environ['ANTHROPIC_CONFIG_DIR'])
assert root.parent.name == 'anthropic-console' and root == Path.cwd()
mode, *flags = sys.argv[2:]
assert sys.argv[1] == 'auth' and flags[:2] == ['--profile', 'career-agent']
if mode == 'login':
    assert '--no-browser' in flags and '--callback-port=0' in flags
    assert flags[-2:] == ['--scope', 'user:profile user:inference']
    print('https://platform.claude.com/oauth/authorize?state=fixture', file=sys.stderr, flush=True)
    (root / 'authorized').touch()
else:
    assert mode == 'print-credentials' and flags[-1] == '--access-token'
    assert (root / 'authorized').exists()
    print('synthetic-console-token')
''')
    cli.chmod(0o700)
    monkeypatch.setenv('PATH', f'{tmp_path}{os.pathsep}{os.environ["PATH"]}')
    root = tmp_path / 'workspace'
    app = create_app(root)
    client = TestClient(app)
    start = client.post('/settings/anthropic/sign-in')
    assert start.status_code == 200
    attempt = start.json()
    assert attempt['status'] == 'pending'
    assert attempt['url'] == 'https://platform.claude.com/oauth/authorize?state=fixture'
    path = f"/settings/anthropic/sign-in/{attempt['id']}"
    deadline = monotonic() + 3
    while monotonic() < deadline:
        status = client.get(path).json()['status']
        if status != 'pending':
            break
        sleep(.01)
    assert status == 'signed_in'
    assert client.get('/settings').json()['anthropic_console_connected'] is False

    def check(url, *, headers, timeout):
        assert url == 'https://api.anthropic.com/v1/models/claude-haiku-5-5'
        assert headers == {'Authorization': 'Bearer synthetic-console-token', 'anthropic-version': '2023-06-01',
                           'anthropic-beta': 'oauth-2025-04-20'}
        return httpx.Response(200)

    monkeypatch.setattr('httpx.get', check)
    result = client.post(path + '/activate')
    assert result.status_code == 200 and 'synthetic-console-token' not in result.text
    assert result.json()['anthropic_console_connected'] and config.readiness(config.settings(root))['ready']
    assert 'synthetic-console-token' not in (root / 'provider.json').read_text()
    assert client.post('/settings/anthropic/sign-in/unknown/activate').status_code == 409

    generated = []

    def anthropic(transport, request):
        assert request.url.host == 'api.anthropic.com'
        assert 'x-api-key' not in request.headers
        assert request.headers['authorization'] == 'Bearer synthetic-console-token'
        assert request.headers['anthropic-beta'] == 'oauth-2025-04-20'
        if request.url.path == '/v1/messages/count_tokens':
            return httpx2.Response(200, json={'input_tokens': 100})
        assert request.url.path == '/v1/messages'
        generated.append(request.content)
        return httpx2.Response(200, json=dict(id='msg_fixture', type='message', role='assistant',
            model='claude-haiku-5-5', content=[dict(type='text', text='Drafted locally')], stop_reason='end_turn',
            usage=dict(input_tokens=100, output_tokens=15)))

    monkeypatch.setattr(httpx2.HTTPTransport, 'handle_request', anthropic)
    store = app.state.store
    provider = create_provider(store, 'local', 'draft')
    reply = provider.generate([{'role': 'user', 'content': 'Draft a fixture.'}], [], 'Write one sentence.')
    assert reply.blocks == [dict(type='text', text='Drafted locally')]
    assert store.run_cost('local', 'draft')['estimated_usd'] > 0
    assert client.patch('/settings', json={'run_cap_usd': 0.00001}).status_code == 200
    with pytest.raises(BudgetStop):
        create_provider(store, 'local', 'limited').generate([{'role': 'user', 'content': 'Block this.'}], [], 'One sentence.')
    assert len(generated) == 1
