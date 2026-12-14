"""Real gateway, private API subprocesses and archives. Only Supabase HTTP is simulated."""
import json
from uuid import UUID

import httpx
from fastapi.testclient import TestClient

from career_agent.cloud import MANIFESTS, Supabase
from career_agent.hosted import create_hosted
from career_agent.portable import export_profile
from career_agent.store import Store

ORIGIN = 'https://app.example.test'
RENDER = 'https://worker.example.test'


def test_private_transfer_recovery_and_expired_tickets(tmp_path):
    users = {name: str(UUID(int=i)) for i, name in enumerate(('rose', 'fern'), 1)}
    manifests, objects = {}, {}

    def upstream(request):
        path = request.url.path
        if path in ('/auth/v1/signup', '/auth/v1/token'):
            name = json.loads(request.content)['email'].split('@')[0]
            return httpx.Response(200, json=dict(access_token=name, expires_in=300))
        owner = users[request.headers['authorization'].split()[-1]]
        if path == '/auth/v1/user':
            return httpx.Response(200, json={'id': owner})
        if path.startswith('/auth/v1/logout'):
            return httpx.Response(204)
        if path == MANIFESTS:
            if request.method == 'GET':
                assert request.url.params['user_id'] == 'eq.' + owner
                return httpx.Response(200, json=[manifests[owner]] if owner in manifests else [])
            manifests[owner] = json.loads(request.content)
            assert manifests[owner]['user_id'] == owner
            return httpx.Response(201)
        assert '/career-profiles/' + owner + '/' in path
        key = path.split('/')[-1]
        if request.method == 'GET':
            return httpx.Response(200, content=objects[owner, key])
        objects[owner, key] = request.content
        return httpx.Response(200)

    cloud = Supabase('https://example.test', 'fixture', httpx.MockTransport(upstream))
    for action in ('register', 'login'):
        gateway = create_hosted(tmp_path / action, ORIGIN, RENDER, cloud, worker=False)
        with TestClient(gateway, base_url=ORIGIN) as client:
            assert client.get('/profile').status_code == 401
            assert client.get('/account', headers={'origin': 'https://other.example.test'}).status_code == 403
            for name in users:
                response = client.post('/account/' + action, json={'name': name + '@example.test',
                                                                  'password': 'sample password'})
                response.raise_for_status()
                account = response.json()
                assert account['needs_profile'] == (action == 'register')
                assert client.get('/profile').status_code == 409
                client.headers['X-Career-Account'] = account['binding']
                if action == 'register':
                    root = tmp_path / name
                    Store(root).put('local-candidate', 'apply_answer', 'test', {'answer': name})
                    archive = tmp_path / (name + '.careerprofile')
                    export_profile(root, archive)
                    issue = client.post('/workspace/import').json()
                    assert issue['url'] == RENDER + '/transfer'
                    auth = {'Authorization': 'Bearer ' + issue['ticket'], 'Origin': ORIGIN}
                    result = client.post('/transfer', content=archive.read_bytes(), headers=auth)
                    result.raise_for_status()
                    assert not result.json()['needs_profile']
                    assert client.post('/transfer', headers=auth).status_code == 401
                    second = client.post('/workspace/import').json()
                    assert client.post('/transfer', headers={'Authorization': 'Bearer ' + second['ticket']}).status_code == 409
                assert client.get('/profile').is_success
                store = Store(tmp_path / action / users[name] / 'data')
                assert store.get('local-candidate', 'apply_answer', 'test')['answer'] == name
                ticket = client.post('/workspace/export').json()['ticket']
                assert client.post('/account/logout').is_success
                assert client.post('/transfer', headers={'Authorization': 'Bearer ' + ticket}).status_code == 401
    assert len(manifests) == len(objects) == 2
