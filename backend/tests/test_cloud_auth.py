import asyncio
import json
from uuid import UUID

import httpx
import pytest
from fastapi import HTTPException

from career_agent.cloud import ConfirmationRequired, Supabase


def test_confirmation_reset_and_rotation():
    email = 'daisy@example.test'
    body = dict(name=email, password='sample password', token='123456')
    user = dict(id=str(UUID(int=1)), email=email)
    actions = []

    def upstream(req):
        assert req.headers['apikey'] == 'fixture'
        data = json.loads(req.content) if req.content else {}
        action = req.url.path.split('/')[-1]
        actions.append(action)
        if action == 'signup':
            assert data == dict(email=email, password=body['password'])
        elif action == 'resend':
            assert data == dict(email=email, type='signup')
        elif action == 'recover':
            assert data == dict(email=email)
        elif action == 'verify':
            assert data == dict(email=email, token='123456', type='recovery' if 'recover' in actions else 'signup')
            return httpx.Response(200, json=dict(access_token='one', refresh_token='two', expires_in=200))
        elif action == 'token':
            if req.url.params['grant_type'] == 'password':
                return httpx.Response(400, json={'error_code': 'email_not_confirmed'})
            assert req.url.params['grant_type'] == 'refresh_token' and data == dict(refresh_token='two')
            return httpx.Response(200, json=dict(access_token='three', refresh_token='four', expires_in=3600, user=user))
        else:
            assert req.headers['authorization'] == 'Bearer one'
            if req.method == 'GET':
                return httpx.Response(200, json=user)
            if req.method == 'PUT':
                assert data == dict(password=body['password'])
        return httpx.Response(200, json={})

    cloud = Supabase('https://example.test', 'fixture', httpx.MockTransport(upstream))
    for action in ('register', 'login'):
        with pytest.raises(ConfirmationRequired):
            asyncio.run(cloud.authenticate(action, body))
    asyncio.run(cloud.authenticate('resend', body))
    session = asyncio.run(cloud.authenticate('verify', body))
    assert session.owner == user['id'] and session.bearer == 'one'
    asyncio.run(cloud.renew(session))
    assert session.bearer == 'three' and session.refresh == 'four'
    asyncio.run(cloud.authenticate('recover', body))
    assert asyncio.run(cloud.authenticate('reset', body)) is None
    assert actions == ['signup', 'token', 'resend', 'verify', 'user', 'token', 'recover', 'verify', 'user', 'logout']


def test_supabase_unavailable():
    cloud = Supabase('https://example.test', 'fixture', httpx.MockTransport(lambda _: httpx.Response(503)))
    with pytest.raises(HTTPException, match='resume Supabase, then retry'):
        asyncio.run(cloud.authenticate('login', dict(name='daisy@example.test', password='sample password')))
