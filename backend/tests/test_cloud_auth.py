import asyncio
import json
from uuid import UUID

import httpx
import pytest
from fastapi import HTTPException

from career_agent.cloud import Supabase


PKCE = {'auth_code': 'one-use', 'code_verifier': 'a' * 43}
GOOGLE = {'id_token': 'google-id-token', 'nonce': 'b' * 43}
PASSWORD = {'name': 'daisy@example.test', 'password': 'sample password'}
EMAIL = {'email': PASSWORD['name'], 'password': PASSWORD['password']}


@pytest.mark.parametrize('action, endpoint, body, expected', [
    ('register', '/auth/v1/signup', PASSWORD, EMAIL),
    ('login', '/auth/v1/token?grant_type=password', PASSWORD, EMAIL),
    ('google', '/auth/v1/token?grant_type=pkce', PKCE, PKCE),
    ('google', '/auth/v1/token?grant_type=id_token', GOOGLE, {'provider': 'google', **GOOGLE}),
])
def test_immediate_session_and_rotation(action, endpoint, body, expected):
    email = PASSWORD['name']
    provider = 'google' if action == 'google' else 'email'
    user = dict(id=str(UUID(int=1)), email=email, app_metadata={'provider': provider}, identities=[{'provider': provider}])

    def upstream(req):
        assert req.headers['apikey'] == 'fixture'
        if req.method == 'GET':
            assert req.url.path == '/auth/v1/user'
            assert req.headers['authorization'] == 'Bearer one'
            return httpx.Response(200, json=user)
        assert req.method == 'POST'
        data = json.loads(req.content)
        if req.url.params.get('grant_type') == 'refresh_token':
            assert data == dict(refresh_token='two')
            return httpx.Response(200, json=dict(access_token='three', refresh_token='four', expires_in=3600, user=user))
        assert req.url.raw_path.decode() == endpoint
        assert data == expected
        return httpx.Response(200, json=dict(access_token='one', refresh_token='two', expires_in=200))

    cloud = Supabase('https://example.test', 'fixture', httpx.MockTransport(upstream))
    session = asyncio.run(cloud.authenticate(action, body))
    assert session.owner == user['id'] and session.email == email and session.bearer == 'one'
    asyncio.run(cloud.renew(session))
    assert session.bearer == 'three' and session.refresh == 'four'


def test_signup_without_session():
    cloud = Supabase('https://example.test', 'fixture', httpx.MockTransport(lambda _: httpx.Response(200, json={})))
    with pytest.raises(HTTPException, match='Could not start a session'):
        asyncio.run(cloud.authenticate('register', dict(name='daisy@example.test', password='sample password')))


def test_supabase_unavailable():
    cloud = Supabase('https://example.test', 'fixture', httpx.MockTransport(lambda _: httpx.Response(503)))
    with pytest.raises(HTTPException, match='resume Supabase, then retry'):
        asyncio.run(cloud.authenticate('login', dict(name='daisy@example.test', password='sample password')))


@pytest.mark.parametrize('body', [
    {}, {'auth_code': 'claimed'}, {**PKCE, 'code_verifier': 'short'}, {**PKCE, 'auth_code': ''},
    {'id_token': 'claimed'}, {**GOOGLE, 'nonce': 'short'}, {**GOOGLE, 'id_token': ''}, PKCE | GOOGLE,
])
def test_malformed_google_credentials_never_reach_supabase(body):
    cloud = Supabase('https://example.test', 'fixture', httpx.MockTransport(lambda _: pytest.fail('unexpected exchange')))
    with pytest.raises(HTTPException, match='Invalid Google sign-in'):
        asyncio.run(cloud.authenticate('google', body))


@pytest.mark.parametrize('body', [PKCE, GOOGLE])
def test_rejected_google_credentials(body):
    cloud = Supabase('https://example.test', 'fixture', httpx.MockTransport(lambda _: httpx.Response(400)))
    with pytest.raises(HTTPException, match='Google sign-in expired'):
        asyncio.run(cloud.authenticate('google', body))


RESET = dict(name='daisy@example.test', code='012345', password='new password')


@pytest.mark.parametrize('changes', [
    {'name': 'no-address'}, {'code': 123456}, {'code': '１２３４５６'}, {'code': '12345'},
    {'code': '12345678901'}, {'password': 'too short'}, {'password': 'a' * 257},
])
def test_invalid_reset_does_not_consume_code(changes):
    cloud = Supabase('https://example.test', 'fixture', httpx.MockTransport(lambda _: pytest.fail('unexpected exchange')))
    with pytest.raises(HTTPException) as error:
        asyncio.run(cloud.authenticate('reset', RESET | changes))
    assert error.value.status_code == 400


@pytest.mark.parametrize('status, code, expected', [
    (200, '', 200), (404, 'user_not_found', 200), (422, 'user_not_found', 200),
    (429, 'over_email_send_rate_limit', 200), (429, 'over_request_rate_limit', 429), (500, '', 503),
])
def test_request_code_does_not_identify_accounts(status, code, expected):
    def upstream(req):
        assert req.method == 'POST' and req.url.path == '/auth/v1/recover'
        assert json.loads(req.content) == {'email': RESET['name']}
        return httpx.Response(status, json={'error_code': code})

    cloud = Supabase('https://example.test', 'fixture', httpx.MockTransport(upstream))
    if expected == 200:
        assert asyncio.run(cloud.request_code(RESET['name'])) is None
    else:
        with pytest.raises(HTTPException) as error:
            asyncio.run(cloud.request_code(RESET['name']))
        assert error.value.status_code == expected
