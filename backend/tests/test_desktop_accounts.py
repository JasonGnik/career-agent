import json
from io import BytesIO
from uuid import UUID
from zipfile import ZipFile

import httpx
from fastapi.testclient import TestClient

from career_agent.accounts import verify
from career_agent.cloud import MANIFESTS, OBJECTS, Supabase
from career_agent.hosted import create_hosted
from career_agent.store import Store


def test_desktop_confirmation_migration_backup_and_fresh_install(tmp_path, monkeypatch):
    origin = 'http://127.0.0.1:43453'
    legacy = tmp_path / 'legacy'
    local = legacy / 'daisy'
    body = {'name': 'daisy@example.test', 'password': 'sample password'}
    verify(local, 'legacy password', True)
    Store(local / 'data').put('local-candidate', 'apply_answer', 'sample', {'answer': 'private profile'})
    (local / 'data/provider.json').write_text('{"GEMINI_API_KEY":"fixture"}')
    owner = str(UUID(int=1))
    manifests, objects = [], {}

    def upstream(request):
        path = request.url.path
        if path == '/auth/v1/signup':
            return httpx.Response(200, json={})
        if path in ('/auth/v1/verify', '/auth/v1/token'):
            return httpx.Response(200, json=dict(access_token='fixture', expires_in=3600, refresh_token='token'))
        assert request.headers['authorization'] == 'Bearer fixture'
        if path == '/auth/v1/user':
            return httpx.Response(200, json={'id': owner, 'email': body['name']})
        if path == '/auth/v1/logout':
            return httpx.Response(204)
        if path == MANIFESTS:
            if request.method == 'GET':
                return httpx.Response(200, json=manifests)
            record = json.loads(request.content)
            assert record['user_id'] == owner
            manifests[:] = [record]
            return httpx.Response(201)
        if path == OBJECTS and request.method == 'DELETE':
            old, = json.loads(request.content)['prefixes']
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
            if machine == 'original':
                assert client.post('/account/register', json=body).json() == {'confirmation_required': True}
                response = client.post('/account/verify', json={'name': body['name'], 'token': '123456'})
            else:
                response = client.post('/account/login', json=body)
            response.raise_for_status()
            account = response.json()
            client.headers['X-Career-Account'] = account['binding']
            if machine == 'original':
                assert account['needs_profile'] and account['local_accounts'] == ['daisy']
                assert client.get('/profile').status_code == 409
                assert client.post('/account/migrate', json={'name': 'daisy', 'password': 'wrong password'}).status_code == 400
                assert not client.post('/account/migrate', json={'name': 'daisy', 'password': 'legacy password'}).json()['needs_profile']
                assert not client.post('/account/backup').json()['checkpoint_pending']
                with ZipFile(BytesIO(next(iter(objects.values())))) as archive:
                    assert 'provider.json' not in archive.namelist()
            else:
                assert not account['needs_profile']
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
            return Login(str(UUID(int=1)), 'test@example.test', 'bearer', 'binding', time.monotonic() + 1, 'token')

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
