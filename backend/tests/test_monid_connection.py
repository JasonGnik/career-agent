import base64
import hashlib
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from career_agent import credentials
from fastapi.testclient import TestClient

from career_agent import monid_connection as monid
from career_agent.api import create_app

PATH = '/settings/monid'
KEY = 'monid_live_fixture'
ACCESS = 'fixture-access'
REFRESH = 'fixture-refresh'
REDIRECT = 'http://127.0.0.1:3323/api/settings/monid/callback'


@pytest.fixture
def client(tmp_path, monkeypatch):
    for name in ('MONID_API_KEY', 'MONID_OAUTH_CLIENT_ID', 'MONID_OAUTH_CLIENT_SECRET', 'MONID_OAUTH_REDIRECT_URI',
                 'CAREER_ISOLATED_PROFILE', 'CAREER_CONFIG_ENV_ONLY'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('CAREER_WEB_PORT', '3323')
    return TestClient(create_app(tmp_path))


def test_manual_connection_is_checked_and_write_only(client, tmp_path, monkeypatch):
    requests = []

    async def inspect(self, url, *, headers, json):
        requests.append((url, headers, json))
        code = 200 if headers['Authorization'] == 'Bearer ' + KEY else 401
        return httpx.Response(code)

    monkeypatch.setattr(httpx.AsyncClient, 'post', inspect)
    rejected = client.post(PATH + '/code', json={'code': 'monid_live_invalid'})
    assert rejected.status_code == 422 and 'monid_live_invalid' not in rejected.text
    assert not client.get(PATH).json()['connected']
    saved = client.post(PATH + '/code', json={'code': KEY})
    assert saved.json()['connected'] and KEY not in saved.text
    assert requests[-1] == (
        monid.RESOURCE + '/inspect', {'Authorization': 'Bearer ' + KEY},
        {'provider': 'sft', 'endpoint': '/free/linkedin/search'},
    )
    assert monid.monid_headers(tmp_path) == {'Authorization': 'Bearer ' + KEY}
    path = monid.credential_path(tmp_path)
    assert path.exists() == (not credentials.NATIVE)
    if path.exists():
        assert path.stat().st_mode & 0o777 == 0o600
    assert client.delete(PATH).json()['connected'] is False
    assert monid.monid_headers(tmp_path) is None


def test_desktop_uses_only_the_current_accounts_monid_key(client, tmp_path, monkeypatch):
    monkeypatch.setenv('CAREER_ISOLATED_PROFILE', '1')
    monkeypatch.setenv('MONID_API_KEY', 'inherited')
    monkeypatch.setenv('CAREER_DESKTOP', '1')
    assert not client.get(PATH).json()['connected']
    assert monid.monid_headers(tmp_path) is None

    async def inspect(self, url, *, headers, json):
        assert headers == {'Authorization': 'Bearer ' + KEY}
        return httpx.Response(200)

    monkeypatch.setattr(httpx.AsyncClient, 'post', inspect)
    assert client.post(PATH + '/code', json={'code': KEY}).json()['connected']
    assert monid.monid_headers(tmp_path) == {'Authorization': 'Bearer ' + KEY}
    assert not monid.monid_connected(tmp_path / 'other')
    assert client.get('/recruiters/preferences').json()['available']
    job = {'company': 'Example Studio', 'company_url': 'https://www.example.test/', 'title': 'Engineer'}
    client.app.state.store.put('local-candidate', 'application', 'example', {'job': job})
    assert client.post('/recruiters/example', json={'enabled': True}).json()['status'] == 'queued'

    monkeypatch.delenv('CAREER_DESKTOP')
    assert not client.get(PATH).json()['connected']
    assert not client.get('/recruiters/preferences').json()['available']
    assert client.post('/recruiters/example', json={'enabled': True}).status_code == 409


def test_oauth_checks_state_uses_pkce_selects_workspace_and_refreshes(client, tmp_path, monkeypatch):
    monkeypatch.setenv('MONID_OAUTH_CLIENT_ID', 'fixture-client')
    monkeypatch.setenv('MONID_OAUTH_REDIRECT_URI', REDIRECT)
    clock = 1_000
    monkeypatch.setattr(monid, 'time', lambda: clock)
    calls = []

    def token(url, *, data, timeout):
        calls.append(data)
        assert url == monid.TOKEN
        return httpx.Response(200, request=httpx.Request('POST', url), json={
            'access_token': ACCESS, 'refresh_token': REFRESH, 'token_type': 'Bearer', 'expires_in': 120,
        })

    def workspaces(url, *, headers, timeout):
        assert url == monid.RESOURCE + '/auth/workspaces'
        assert headers == {'Authorization': 'Bearer ' + ACCESS}
        return httpx.Response(200, request=httpx.Request('GET', url), json={
            'workspaces': [{'workspaceId': 'org_1', 'slug': 'first'}, {'workspaceId': 'org_2', 'name': 'Second'}],
        })

    monkeypatch.setattr(httpx, 'post', token)
    monkeypatch.setattr(httpx, 'get', workspaces)
    assert client.get(PATH).json()['can_sign_in']
    auth = urlsplit(client.post(PATH + '/authorize').json()['url'])
    params = parse_qs(auth.query)
    assert auth.netloc == 'clerk.app.monid.ai'
    assert params['redirect_uri'] == [REDIRECT]
    assert params['code_challenge_method'] == ['S256']
    callback = PATH + '/callback'
    invalid = client.get(callback, params={'code': 'fixture-code', 'state': 'wrong'}, follow_redirects=False)
    assert 'monid=failed' in invalid.headers['location'] and not calls
    consent = {'code': 'fixture-code', 'state': params['state'][0]}
    response = client.get(callback, params=consent, follow_redirects=False)
    assert response.status_code == 303 and 'monid=workspace' in response.headers['location']
    assert 'fixture-code' not in response.headers['location']
    assert calls[0]['code'] == 'fixture-code'
    challenge = base64.urlsafe_b64encode(hashlib.sha256(calls[0]['code_verifier'].encode()).digest()).decode().rstrip('=')
    assert params['code_challenge'] == [challenge]
    replay = client.get(callback, params=consent, follow_redirects=False)
    assert 'monid=failed' in replay.headers['location'] and len(calls) == 1
    choices = client.get(PATH)
    assert choices.json()['workspaces'][1]['name'] == 'Second'
    assert all(token not in choices.text for token in (ACCESS, REFRESH))
    assert client.post(PATH + '/workspace', json={'workspace_id': 'different-org'}).status_code == 409
    saved = client.post(PATH + '/workspace', json={'workspace_id': 'org_2'})
    assert saved.json()['connected'] and saved.json()['workspaces'] == []
    assert monid.monid_headers(tmp_path) == {'Authorization': 'Bearer ' + ACCESS, 'x-workspace-id': 'org_2'}
    clock += 100
    assert monid.monid_headers(tmp_path)['x-workspace-id'] == 'org_2'
    assert calls[1] == {'client_id': 'fixture-client', 'grant_type': 'refresh_token', 'refresh_token': REFRESH}


def test_environment_credential_cannot_be_overwritten(client, tmp_path, monkeypatch):
    monkeypatch.setenv('MONID_API_KEY', KEY)
    assert client.get(PATH).json() == {'connected': True, 'managed': True, 'can_sign_in': False, 'workspaces': []}
    assert client.delete(PATH).status_code == 409
    assert client.post(PATH + '/code', json={'code': KEY}).status_code == 409
    assert not monid.credential_path(tmp_path).exists()


def test_disconnect_wins_over_pending_verification(client, tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    verifying, finish = Event(), Event()

    async def inspect(self, url, **kwargs):
        verifying.set()
        assert finish.wait(5)
        return httpx.Response(200)

    monkeypatch.setattr(httpx.AsyncClient, 'post', inspect)
    with ThreadPoolExecutor() as executor:
        check = executor.submit(client.post, PATH + '/code', json={'code': KEY})
        assert verifying.wait(5)
        disconnected = client.delete(PATH)
        finish.set()
        assert disconnected.status_code == 200
        assert check.result().status_code == 409
    assert monid.monid_headers(tmp_path) is None


def test_worker_cannot_restore_disconnected_oauth_token(client, tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    monkeypatch.setenv('MONID_OAUTH_CLIENT_ID', 'fixture-client')
    monkeypatch.setenv('MONID_OAUTH_REDIRECT_URI', REDIRECT)
    monid.store_credential(tmp_path, {'access_token': ACCESS, 'refresh_token': REFRESH,
                                      'workspace_id': 'org_1', 'expires_at': 0})
    refreshing, finish = Event(), Event()

    def refresh(*args):
        refreshing.set()
        assert finish.wait(5)
        return {'access_token': 'replacement-fixture', 'refresh_token': REFRESH, 'expires_at': 100_000}

    monkeypatch.setattr(monid, 'exchange', refresh)
    with ThreadPoolExecutor() as executor:
        refresh_call = executor.submit(monid.monid_headers, tmp_path)
        assert refreshing.wait(5)
        disconnected = client.delete(PATH)
        finish.set()
        assert disconnected.status_code == 200
        assert refresh_call.result() is None
    assert not monid.credential_path(tmp_path).exists()
