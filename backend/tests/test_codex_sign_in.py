import os
import sys
from time import monotonic, sleep

from fastapi.testclient import TestClient

from career_agent import config
from career_agent.api import create_app


def test_local_browser_sign_in_and_activation_use_codex_owned_credentials(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'ROOT', tmp_path)
    for key in (*config.KEYS, 'CAREER_CONFIG_ENV_ONLY', 'CAREER_ISOLATED_PROFILE'):
        monkeypatch.delenv(key, raising=False)
    cli = tmp_path / 'codex'
    cli.write_text(f'#!{sys.executable}\n' + '''
import json, sys
from pathlib import Path

login = Path(__file__).with_name('authorized')
if sys.argv[1:] == ['login', 'status']:
    if login.exists():
        print('Logged in using ChatGPT')
        sys.exit(0)
    sys.exit(1)
assert sys.argv[1:] == ['app-server', '--listen', 'stdio://']
assert json.loads(input())['method'] == 'initialize'
print(json.dumps({'id': 0, 'result': {}}), flush=True)
assert json.loads(input()) == {'method': 'initialized'}
assert json.loads(input()) == {'id': 1, 'method': 'account/login/start', 'params': {'type': 'chatgpt'}}
print(json.dumps({'id': 1, 'result': {'type': 'chatgpt', 'loginId': 'fixture',
    'authUrl': 'https://auth.openai.com/oauth/authorize?state=fixture'}}), flush=True)
login.touch()
print(json.dumps({'method': 'account/login/completed',
    'params': {'loginId': 'fixture', 'success': True}}), flush=True)
''')
    cli.chmod(0o700)
    monkeypatch.setenv('PATH', f'{tmp_path}{os.pathsep}{os.environ["PATH"]}')
    client = TestClient(create_app(tmp_path / 'workspace'))
    start = client.post('/settings/codex/sign-in')
    assert start.status_code == 200
    attempt = start.json()
    assert attempt['status'] == 'pending'
    assert attempt['url'] == 'https://auth.openai.com/oauth/authorize?state=fixture'
    deadline = monotonic() + 3
    while monotonic() < deadline:
        status = client.get(f"/settings/codex/sign-in/{attempt['id']}").json()['status']
        if status != 'pending':
            break
        sleep(.01)
    assert status == 'signed_in'
    assert client.get('/settings/codex/sign-in/unrelated').json()['status'] == 'failed'
    assert client.post('/settings/codex/sign-in').json() == {'status': 'signed_in'}
    assert client.get('/settings').json()['model_provider'] == 'anthropic'
    connected = client.post('/settings/connect', json={'model_provider': 'codex'}).json()
    assert connected['model_provider'] == 'codex'
    assert config.provider_settings(tmp_path / 'workspace')['CAREER_MODEL_PROVIDER'] == 'codex'
