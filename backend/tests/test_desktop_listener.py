from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from career_agent.desktop import desktop


def test_private_listener(tmp_path):
    (tmp_path / 'index.html').write_text('Sign up')
    (tmp_path / 'finder.html').write_text('Find jobs')
    api = FastAPI()

    @api.post('/settings')
    async def settings(request: Request):
        return [request.scope['raw_path'].decode(), request.url.query]

    with TestClient(desktop(api, tmp_path, 'private')) as client:
        assert client.get('/').status_code == 403
        assert client.post('/api/settings').status_code == 403
        client.headers['x-career-desktop'] = 'private'
        assert client.get('/').text == 'Sign up'
        assert client.get('/finder').text == 'Find jobs'
        assert client.get('/missing').status_code == 404
        assert client.post('/api/settings?a=b').json() == ['/settings', 'a=b']
