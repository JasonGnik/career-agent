import json
from io import BytesIO
from uuid import UUID
from zipfile import ZipFile, is_zipfile

import httpx
import pytest
from fastapi.testclient import TestClient

from career_agent import credentials
from career_agent.accounts import verify
from career_agent.cloud import MANIFESTS, OBJECTS, Supabase
from career_agent.hosted import create_hosted
from career_agent.store import Store
from career_agent.workday_accounts import WorkdayAccount, WorkdayVault


PKCE = {'auth_code': 'one-use', 'code_verifier': 'a' * 43}
GOOGLE = {'id_token': 'google-id-token', 'nonce': 'b' * 43}


@pytest.mark.parametrize('provider', ['email', 'google'])
def test_desktop_signup_migration_backup_and_fresh_install(tmp_path, monkeypatch, provider):
    origin = 'http://127.0.0.1:43453'
    legacy = tmp_path / 'legacy'
    local = legacy / 'daisy'
    body = {'name': 'daisy@example.test', 'password': 'sample password'}
    verify(local, 'legacy password', True)
    Store(local / 'data').put('local-candidate', 'apply_answer', 'sample', {'answer': 'private profile'})
    (local / 'data/provider.json').write_text('{"GEMINI_API_KEY":"fixture"}')
    owner = str(UUID(int=1))
    manifests, objects = [], {}
    fail_delete = False
    backup = {'passphrase': 'synthetic backup phrase'}
    wrong = {'passphrase': 'wrong backup phrase'}

    def upstream(request):
        path = request.url.path
        if path in ('/auth/v1/signup', '/auth/v1/token'):
            return httpx.Response(200, json=dict(access_token='fixture', expires_in=3600, refresh_token='token'))
        assert request.headers['authorization'] == 'Bearer fixture'
        if path == '/auth/v1/user':
            return httpx.Response(200, json={'id': owner, 'email': body['name'], 'app_metadata': {'provider': provider},
                                             'identities': [{'provider': provider}]})
        if path == '/auth/v1/logout':
            return httpx.Response(204)
        if path == MANIFESTS:
            if request.method == 'GET':
                return httpx.Response(200, json=manifests)
            record = json.loads(request.content)
            assert record['user_id'] == owner
            if manifests:
                assert request.method == 'PATCH'
                assert request.url.params['sha256'] == 'eq.' + manifests[0]['sha256']
                assert request.url.params['user_id'] == 'eq.' + owner
            else:
                assert request.method == 'POST'
            manifests[:] = [record]
            return httpx.Response(201, json=manifests)
        if path == '/storage/v1/object/list/career-profiles':
            assert json.loads(request.content)['prefix'] == owner + '/'
            query = json.loads(request.content)
            offset = query.get('offset', 0)
            names = sorted(objects)[offset:offset + query['limit']]
            return httpx.Response(200, json=[dict(name=name) for name in names])
        if path == OBJECTS and request.method == 'DELETE':
            if fail_delete:
                return httpx.Response(503)
            for old in json.loads(request.content)['prefixes']:
                assert old.startswith(owner + '/')
                objects.pop(old.split('/')[-1])
            return httpx.Response(200)
        assert f'/career-profiles/{owner}/' in path
        key = path.split('/')[-1]
        if request.method == 'GET':
            return httpx.Response(200, content=objects[key])
        objects[key] = request.content
        return httpx.Response(200)

    cloud = Supabase('https://example.test', 'fixture', httpx.MockTransport(upstream))
    monkeypatch.setenv('CAREER_ISOLATED_PROFILE', '1')
    monkeypatch.setenv('CAREER_DATA_DIR', str(tmp_path / 'test'))
    for machine in ('original', 'restored'):
        accounts = tmp_path / machine
        gateway = create_hosted(accounts, origin, None, cloud, legacy=legacy, worker=False)
        with TestClient(gateway, base_url=origin) as client:
            assert client.get('/settings').status_code == 401
            action = 'register' if machine == 'original' else 'login'
            if provider == 'google':
                response = client.post('/account/google', json=PKCE if machine == 'original' else GOOGLE)
            else:
                response = client.post('/account/' + action, json=body)
            response.raise_for_status()
            account = response.json()
            client.headers['X-Career-Account'] = account['binding']
            if machine == 'original':
                assert account['needs_profile'] and account['local_accounts'] == ['daisy']
                assert client.get('/profile').status_code == 409
                assert client.post('/account/migrate', json={'name': 'daisy', 'password': 'wrong password'}).status_code == 400
                assert not client.post('/account/migrate', json={'name': 'daisy', 'password': 'legacy password'}).json()['needs_profile']
                workday = WorkdayAccount(accounts / owner / 'data', 'example.test', body['name'])
                workday.fill_password([], creating=True)
                initial = WorkdayVault(accounts / owner / 'data').snapshot()
                assert client.post('/account/backup').status_code == 400
                assert not objects
                assert client.post('/account/backup', json=backup).json()['backup_enabled']
                assert not is_zipfile(BytesIO(next(iter(objects.values()))))
                assert manifests[0]['counts'] == {'encrypted': True}
                assert client.post('/account/backup', json=wrong).status_code == 409
            else:
                assert account['needs_profile'] and account['backup_locked']
                assert client.post('/account/start').status_code == 409
                assert client.post('/account/restore', json=wrong).status_code == 409
                assert not (accounts / owner / 'data').exists()
                assert not client.post('/account/restore', json=backup).json()['needs_profile']
                matches = WorkdayVault(accounts / owner / 'data').snapshot() == initial
                assert matches
            assert client.get('/profile').is_success
            settings = client.get('/settings').json()
            assert settings['gemini_key_set'] == (machine == 'original')
            assert settings['submit_enabled'] is False
            data = accounts / owner / 'data'
            assert Store(data).get('local-candidate', 'apply_answer', 'sample')['answer'] == 'private profile'
            if machine == 'original':
                (data / 'letter-template.md').write_text('Changed before sign out')
            else:
                assert (data / 'letter-template.md').read_text() == 'Changed before sign out'
                download = client.post('/account/export')
                assert download.headers['Cache-Control'] == 'no-store'
                with ZipFile(BytesIO(download.content)) as archive:
                    assert 'application.db' in archive.namelist()
                    assert 'provider.json' not in archive.namelist()
                for action in ('erase', 'delete-backup'):
                    assert client.post('/account/' + action, json={'confirm': 'other@example.test'}).status_code == 400
                assert data.exists() and objects
                confirm = {'confirm': body['name']}
                objects.update({f'{index:064x}.careerprofile': b'orphan' for index in range(1001)})
                fail_delete = True
                incomplete = client.post('/account/delete-backup', json=confirm)
                assert incomplete.status_code == 409 and 'Automatic backup is off' in incomplete.json()['detail']
                assert objects and not client.get('/account').json()['backup_enabled']
                fail_delete = False
                assert client.post('/account/delete-backup', json=confirm).is_success
                assert not objects and data.exists()
                assert manifests[0]['counts'] == {'deleted': True}

                def locked(data):
                    raise OSError

                with monkeypatch.context() as patch:
                    patch.setattr(credentials, 'erase', locked)
                    assert client.post('/account/erase', json=confirm).status_code == 409
                    assert client.get('/account').json()['erase_pending']
                    assert client.get('/profile').status_code == 409
                assert client.post('/account/erase', json=confirm).is_success
                assert not objects and not data.exists()
                assert (local / 'data/application.db').exists()
            if machine == 'original':
                assert client.post('/account/logout').is_success
            assert client.get('/settings').status_code == 401


def test_offline_refresh_keeps_worker_and_logout_waits_for_active_request(tmp_path, monkeypatch):
    import asyncio
    import time
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from fastapi import HTTPException, Response

    from career_agent import hosted
    from career_agent.cloud import Login

    started, release, offline, closed = (Event() for _ in range(4))
    saves = []

    class Workspace:
        def __init__(self, *args):
            self.lock = asyncio.Lock()

        async def start(self, worker):
            assert worker and not closed.is_set()

        async def forward(self, request, worker):
            started.set()
            assert await asyncio.to_thread(release.wait, 10)
            return Response('done')

        async def close(self):
            closed.set()

    class Cloud:
        async def authenticate(self, *args):
            return Login(str(UUID(int=1)), 'test@example.test', 'bearer', 'binding', time.monotonic() + 1, 'token',
                         backup=object())

        async def recover(self, *args):
            return False

        async def renew(self, *args):
            offline.set()
            raise HTTPException(503, 'offline')

        async def save(self, *args):
            saves.append(closed.is_set())
            raise HTTPException(503, "offline")

        async def request(self, *args):
            pass

    monkeypatch.setattr(hosted, 'Workspace', Workspace)
    monkeypatch.setattr(hosted, 'BACKUP_INTERVAL', .02)
    origin = 'http://127.0.0.1:43454'
    app = create_hosted(tmp_path / 'accounts', origin, None, Cloud(), legacy=tmp_path / 'legacy')
    with TestClient(app, base_url=origin) as client, ThreadPoolExecutor(2) as pool:
        client.post('/account/login', json={}).raise_for_status()
        client.headers['X-Career-Account'] = 'binding'
        assert offline.wait(5)
        request = pool.submit(client.get, '/profile')
        assert started.wait(5) and not closed.is_set()
        logout = pool.submit(client.post, '/account/logout')
        try:
            for _ in range(100):
                if client.get('/account').status_code == 401:
                    break
                time.sleep(.01)
            assert client.get('/account').status_code == 401
            assert not logout.done() and not closed.is_set()
        finally:
            release.set()
        assert request.result().text == 'done'
        assert logout.result().is_success and closed.is_set()
        assert saves[-1]
        assert logout.result().json()["checkpoint_pending"] is True


@pytest.mark.parametrize('original, providers', [
    ('email', ['email', 'google']),
    ('email', ['google']),
    ('google', ['google', 'email']),
    ('google', []),
    ('google', None),
])
def test_google_rejects_linked_or_missing_identities_before_profile_access(tmp_path, original, providers):
    email = 'daisy@example.test'

    def upstream(request):
        if request.url.path == '/auth/v1/token':
            return httpx.Response(200, json=dict(access_token='fixture', expires_in=3600, refresh_token='token'))
        assert request.url.path == '/auth/v1/user'
        user = dict(id=str(UUID(int=1)), email=email, app_metadata={'provider': original})
        if providers is not None:
            user['identities'] = [{'provider': name} for name in providers]
        return httpx.Response(200, json=user)

    cloud = Supabase('https://example.test', 'fixture', httpx.MockTransport(upstream))
    origin = 'http://127.0.0.1:43453'
    app = create_hosted(tmp_path / 'accounts', origin, None, cloud, legacy=tmp_path / 'legacy', worker=False)
    with TestClient(app, base_url=origin) as client:
        response = client.post('/account/google', json=GOOGLE)
        assert response.status_code == 403
        assert 'original sign-in method' in response.json()['detail']
        assert client.get('/account').status_code == 401


def test_password_signup_after_google_does_not_open_existing_account(tmp_path):
    def upstream(request):
        assert request.url.path == '/auth/v1/signup'
        return httpx.Response(422, json={'error_code': 'user_already_exists'})

    cloud = Supabase('https://example.test', 'fixture', httpx.MockTransport(upstream))
    origin = 'http://127.0.0.1:43453'
    app = create_hosted(tmp_path / 'accounts', origin, None, cloud, legacy=tmp_path / 'legacy', worker=False)
    with TestClient(app, base_url=origin) as client:
        response = client.post('/account/register', json={'name': 'daisy@example.test', 'password': 'sample password'})
        assert response.status_code == 400
        assert 'sign in' in response.json()['detail']
        assert client.get('/account').status_code == 401


def test_desktop_password_recovery_opens_only_the_verified_workspace(tmp_path, monkeypatch):
    origin = 'http://127.0.0.1:43453'
    owner = str(UUID(int=1))
    email = 'daisy@example.test'
    password = 'new password'
    codes = iter(['012345', '23456789'])

    def upstream(request):
        path = request.url.path
        body = json.loads(request.content)
        if path == '/auth/v1/recover':
            assert body == {'email': email}
            return httpx.Response(200, json={})
        if path == '/auth/v1/verify':
            assert request.method == 'POST'
            assert body == dict(email=email, type='recovery', token=body['token'])
            if body['token'] == '000000':
                return httpx.Response(403, json={'error_code': 'otp_expired'})
            assert body['token'] == next(codes)
            return httpx.Response(200, json=dict(access_token='secret', refresh_token='private', expires_in=3600))
        assert request.method == 'PUT' and path == '/auth/v1/user'
        assert request.headers['authorization'] == 'Bearer secret'
        if body == {'password': 'old password'}:
            return httpx.Response(422, json={'error_code': 'same_password'})
        assert body == {'password': password}
        return httpx.Response(200, json={'id': owner, 'email': email})

    monkeypatch.setenv('CAREER_ISOLATED_PROFILE', '1')
    monkeypatch.setenv('CAREER_DATA_DIR', str(tmp_path / 'test'))
    accounts = tmp_path / 'accounts'
    Store(accounts / owner / 'data')
    cloud = Supabase('https://example.test', 'fixture', httpx.MockTransport(upstream))
    app = create_hosted(accounts, origin, None, cloud, legacy=tmp_path / 'legacy', worker=False)
    with TestClient(app, base_url=origin) as client:
        assert client.post('/account/forgot', json={'name': email}).json() == {}
        assert client.get('/account').status_code == 401
        for code, attempt, message in [('000000', password, 'expired'), ('012345', 'old password', 'new code')]:
            response = client.post('/account/reset', json=dict(name=email, code=code, password=attempt))
            assert response.is_client_error and message in response.json()['detail']
            assert client.get('/account').status_code == 401
        result = client.post('/account/reset', json=dict(name=email, code='23456789', password=password))
        result.raise_for_status()
        assert 'secret' not in result.text and 'private' not in result.text
        assert result.json()['name'] == email
        assert client.get('/account').json() == result.json()
        assert client.get('/profile', headers={'X-Career-Account': result.json()['binding']}).is_success


def test_desktop_backup_rejects_tampering_and_cross_account_restore():
    from career_agent.backup import Backup

    phrase = 'synthetic backup phrase'
    backup = Backup('one', phrase)
    payload = backup.seal(b'private profile', {})
    assert payload != backup.seal(b'private profile', {})
    assert Backup.open('one', phrase, payload) == (b'private profile', {})
    with pytest.raises(ValueError):
        Backup.open('two', phrase, payload)
    with pytest.raises(ValueError):
        Backup.open('one', phrase, payload[:-1] + bytes([payload[-1] ^ 1]))


def test_close_account_requires_a_receipt_before_erasing_local_data(tmp_path, monkeypatch):
    origin = 'http://127.0.0.1:43453'
    owner = str(UUID(int=1))
    email = 'candidate@example.invalid'
    data = tmp_path / owner / 'data'
    Store(data)
    replies = iter([None, 'delete_backup', 'reauthenticate', 'denied', 'deleted'])

    def upstream(request):
        if request.url.path == '/auth/v1/token':
            return httpx.Response(200, json=dict(access_token='fixture', expires_in=3600))
        if request.url.path == '/auth/v1/user':
            return httpx.Response(200, json={'id': owner, 'email': email})
        assert request.url.path == '/rest/v1/rpc/delete_my_account'
        assert json.loads(request.content) == {'confirm_email': email}
        result = next(replies)
        return httpx.Response(200 if result else 404, json=result)

    monkeypatch.setenv('CAREER_ISOLATED_PROFILE', '1')
    monkeypatch.setenv('CAREER_DATA_DIR', str(tmp_path / 'test'))
    cloud = Supabase('https://example.test', 'fixture', httpx.MockTransport(upstream))
    app = create_hosted(tmp_path, origin, None, cloud, legacy=tmp_path / 'legacy', worker=False)
    confirm = {'confirm': email}
    with TestClient(app, base_url=origin) as client:
        account = client.post('/account/login', json=dict(name=email, password='sample password')).json()
        close = '/account/delete-account'
        assert client.post(close, json=confirm).status_code == 409
        client.headers['X-Career-Account'] = account['binding']
        assert client.post(close, json={'confirm': 'another@example.invalid'}).status_code == 400
        for status in [503, 409, 409, 409]:
            assert client.post(close, json=confirm).status_code == status
            assert (data / 'application.db').is_file()
            assert not client.get('/account').json()['erase_pending']

        def locked(_):
            raise OSError

        with monkeypatch.context() as patch:
            patch.setattr(credentials, 'erase', locked)
            assert client.post(close, json=confirm).status_code == 409
        assert client.post('/account/logout').status_code == 409
        assert client.get('/account').json()['account_deleted']
        assert client.post('/account/erase', json=confirm).json()['account_deleted']
        assert not data.exists()
        assert client.get('/account').status_code == 401


def test_lost_passphrase_requires_confirmed_cloud_deletion_to_start_fresh(tmp_path):
    import time
    from unittest.mock import AsyncMock

    from career_agent.cloud import Login

    origin = 'http://127.0.0.1:43453'
    email = 'candidate@example.invalid'
    cloud = AsyncMock()
    cloud.authenticate.return_value = Login(str(UUID(int=1)), email, 'fixture', 'binding', time.monotonic() + 3600, None)
    cloud.recover.return_value = None
    cloud.delete_backup.side_effect = [ValueError(), None]
    app = create_hosted(tmp_path, origin, None, cloud, legacy=tmp_path / 'legacy', worker=False)
    with TestClient(app, base_url=origin) as client:
        assert client.post('/account/login', json={}).json()['backup_locked']
        client.headers['X-Career-Account'] = 'binding'
        path = '/account/delete-backup'
        assert client.post(path, json={'confirm': 'other@example.invalid'}).status_code == 400
        cloud.delete_backup.assert_not_called()
        assert client.post(path, json={'confirm': email}).status_code == 409
        assert client.post('/account/start').status_code == 409
        account = client.post(path, json={'confirm': email}).json()
        assert account['needs_profile'] and not account['backup_locked']
