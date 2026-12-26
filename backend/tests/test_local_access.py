import secrets

import pytest
from fastapi.testclient import TestClient

from career_agent.api import create_app
from career_agent.local_access import protect_local_api


@pytest.mark.parametrize('invalid', ['', 'x' * 32, 'x' * 64, 'a' * 63])
def test_standalone_without_a_valid_key_denies_even_health(tmp_path, monkeypatch, invalid):
    monkeypatch.setenv('CAREER_LOCAL_KEY', invalid)
    app = create_app(tmp_path)
    protect_local_api(app)
    with TestClient(app) as client:
        assert client.get('/health', headers={'x-career-desktop': invalid}).status_code == 403


def test_local_unlock_is_single_use_and_preserves_write_guard(tmp_path, monkeypatch):
    key, code = secrets.token_hex(32), secrets.token_hex(32)
    monkeypatch.setenv('CAREER_LOCAL_KEY', key)
    monkeypatch.setenv('CAREER_LOCAL_BOOTSTRAP', code)
    monkeypatch.setenv('CAREER_WEB_PORT', '3345')
    app = create_app(tmp_path)
    protect_local_api(app)
    with TestClient(app) as client:
        for path in ('/health', '/profile', '/settings', '/docs'):
            assert client.get(path).status_code == 403
        auth = {'x-career-desktop': key}
        assert client.get('/health', headers=auth).status_code == 200
        assert client.post('/settings', headers={**auth, 'origin': 'https://example.org'}).status_code == 403
        auth = {'x-career-bootstrap': code}
        assert client.post('/local/unlock', headers=auth).status_code == 403
        auth['origin'] = 'http://127.0.0.1:3345'
        response = client.post('/local/unlock', headers=auth)
        assert response.status_code == 204
        assert 'HttpOnly' in response.headers['set-cookie']
        assert client.get('/health').status_code == 403
        assert client.get('/health', headers={'cookie': response.headers['set-cookie'].split(';')[0]}).status_code == 200
        assert client.post('/local/unlock', headers=auth).status_code == 403


def test_incorrect_attempts_close_pairing_only(tmp_path, monkeypatch):
    key, code = secrets.token_hex(32), secrets.token_hex(32)
    monkeypatch.setenv('CAREER_LOCAL_KEY', key)
    monkeypatch.setenv('CAREER_LOCAL_BOOTSTRAP', code)
    monkeypatch.setenv('CAREER_WEB_PORT', '3345')
    app = create_app(tmp_path)
    protect_local_api(app)
    with TestClient(app) as client:
        headers = {'origin': 'http://127.0.0.1:3345', 'x-career-bootstrap': 'incorrect'}
        for _ in range(5):
            assert client.post('/local/unlock', headers=headers).status_code == 403
        headers['x-career-bootstrap'] = code
        assert client.post('/local/unlock', headers=headers).status_code == 403
        assert client.get('/health', headers={'x-career-desktop': key}).status_code == 200
