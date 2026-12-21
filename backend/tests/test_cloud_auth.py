import asyncio
import json
from uuid import UUID

import httpx
import pytest
from fastapi import HTTPException

from career_agent.cloud import Supabase


@pytest.mark.parametrize('action, endpoint', [
    ('register', '/auth/v1/signup'),
    ('login', '/auth/v1/token?grant_type=password'),
])
def test_immediate_session_and_rotation(action, endpoint):
    email = 'daisy@example.test'
    body = dict(name=email, password='sample password')
    user = dict(id=str(UUID(int=1)), email=email)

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
        assert data == dict(email=email, password=body['password'])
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
