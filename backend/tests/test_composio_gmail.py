import base64
import json
from time import monotonic, sleep
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from career_agent.api import LOCAL_SCOPE, create_app
from career_agent.google_tools import GoogleTools
from career_agent.verification_inbox import VerificationInbox


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv('COMPOSIO_API_KEY', 'private-key')
    monkeypatch.setenv('COMPOSIO_GMAIL_AUTH_CONFIG_ID', 'ac_readonly')
    monkeypatch.setenv('COMPOSIO_USER_ID', 'person')
    return TestClient(create_app(tmp_path))


CONNECT = '/settings/gmail/connect?provider=composio'
CHECK = '/settings/gmail/check?provider=composio'
LINK = 'https://connect.composio.dev/link/ln_fixture'
BASE = 'https://backend.composio.dev/api/v3.1'


def test_connect_link_and_mailbox_reads(client, monkeypatch, tmp_path):
    now = datetime.now(timezone.utc)
    since = now - timedelta(seconds=10)
    requests = []

    def gmail(path, query):
        if path == '/profile':
            return {'emailAddress': 'me@example.org'}
        if path == '/messages':
            assert query['includeSpamTrash'] == 'false'
            if 'greenhouse-mail.io' in query['q']:
                assert query['maxResults'] == '20'
                return {'messages': [{'id': 'code'}]}
            assert query['maxResults'] == '50' and '-in:sent' in query['q']
            return {'messages': [{'id': 'interview'}, {'id': 'receipt'}]}
        assert query == {'format': 'full'}
        received = now
        if path == '/messages/code':
            subject = 'Security code for your application to Example'
            body = b'Security code field on your application: ABCD1234'
        elif path == '/messages/receipt':
            subject = 'Example Analyst application received'
            body = b'Thank you for applying. Your reference is private-receipt.'
            received -= timedelta(seconds=1)
        else:
            assert path == '/messages/interview'
            subject = 'Example Analyst'
            body = b'We invite you to interview'
        return dict(internalDate=str(int(received.timestamp() * 1000)), payload={
            'headers': [dict(name='Received', value='from example.org by mx.google.com with ESMTPS'),
                        dict(name='Authentication-Results', value='mx.google.com; dmarc=pass header.from=greenhouse-mail.io'),
                        dict(name='From', value='no-reply@greenhouse-mail.io'), dict(name='Subject', value=subject)],
            'mimeType': 'text/plain', 'body': {'data': base64.urlsafe_b64encode(body).decode()}})

    def post(url, *, json, headers, timeout):
        assert timeout and headers['x-api-key'] == 'private-key'
        requests.append(url)
        if url == BASE + '/connected_accounts/link':
            assert json == dict(auth_config_id='ac_readonly', user_id='person')
            data = dict(connected_account_id='ca_fixture', redirect_url=LINK, link_token='secret-token')
        else:
            assert url == BASE + '/tools/execute/proxy'
            assert json['connected_account_id'] == 'ca_fixture' and json['user_id'] == 'person'
            assert json['method'] == 'GET' and all(p['type'] == 'query' for p in json['parameters'])
            path = json['endpoint'].removeprefix('https://gmail.googleapis.com/gmail/v1/users/me')
            data = dict(status=200, data=gmail(path, {p['name']: p['value'] for p in json['parameters']}))
        return httpx.Response(200, json=data, request=httpx.Request('POST', url))

    def get(url, *, headers, timeout):
        assert url == BASE + '/connected_accounts/ca_fixture'
        assert headers == {'x-api-key': 'private-key'} and timeout
        statuses.append('ACTIVE')
        return httpx.Response(200, json={'status': 'ACTIVE', 'data': 'private-connection'},
                              request=httpx.Request('GET', url))

    statuses = []
    monkeypatch.setattr(httpx, 'post', post)
    monkeypatch.setattr(httpx, 'get', get)
    attempt = client.post(CONNECT).json()
    assert attempt['url'] == LINK
    assert client.get('/settings').json()['gmail_provider'] == 'direct'
    assert client.post(CONNECT).json() == attempt
    status_path = '/settings/gmail/connection/' + attempt['attempt']
    deadline = monotonic() + 5
    while client.get(status_path).json()['status'] == 'waiting' and monotonic() < deadline:
        sleep(.05)
    assert client.get(status_path).json() == {'status': 'connected'}
    assert statuses == ['ACTIVE']
    assert len(requests) == 2
    client = TestClient(create_app(tmp_path))
    state = client.get('/settings')
    assert state.json()['gmail_provider'] == 'composio' and state.json()['gmail_connected']
    assert len(requests) == 2
    assert 'private-key' not in state.text and 'ca_fixture' not in state.text
    assert 'secret-token' not in (tmp_path / 'google/gmail.json').read_text()
    monkeypatch.setattr('career_agent.verification_inbox.MAIL_TIMEOUT', 1)
    assert VerificationInbox(tmp_path).greenhouse('Example', since) == ('ABCD1234', '')
    store = client.app.state.store
    store.put(LOCAL_SCOPE, 'application', 'one', dict(
        job=dict(company='Example', title='Analyst'), status='submitted', submitted_at=since.isoformat(),
        updated_at=since.isoformat(), events=[dict(status='submitted', occurred_at=since.isoformat())]))
    assert client.post('/applications/sync-gmail').json()['updated'] == 2
    application = store.get(LOCAL_SCOPE, 'application', 'one')
    assert application['status'] == 'interview'
    assert application['submitted_at'] == since.isoformat()
    history = client.get('/applications/history').json()
    assert history['gmail_connected'] is True
    row, = history['applications']
    assert row['id'] == 'one'
    assert [(event['status'], event.get('origin')) for event in row['events']] == [
        ('submitted', None), ('submitted', 'gmail'), ('interview', 'gmail')]
    assert application['events'][1]['evidence']['classification'] == 'confirmation'
    assert 'private-receipt' not in json.dumps((application, history))
    assert 'invite you' not in json.dumps(application)
    assert client.post('/applications/sync-gmail').json()['updated'] == 0
    assert store.get(LOCAL_SCOPE, 'application', 'one') == application
    assert len(requests) == 10
    monkeypatch.setenv('COMPOSIO_USER_ID', 'other')
    assert not client.get('/settings').json()['gmail_connected']
    assert client.post(CHECK).status_code == 409 and len(requests) == 10
    monkeypatch.setattr(GoogleTools, 'check_connection', lambda self: {'connected': True})
    assert client.post('/settings/gmail/check').is_success
    assert client.get('/settings').json()['gmail_provider'] == 'direct'


def test_connection_errors_never_switch_or_echo_provider_details(client, monkeypatch):
    def post(url, **kwargs):
        return httpx.Response(200, json=reply, request=httpx.Request('POST', url))
    monkeypatch.setattr(httpx, 'post', post)
    reply = dict(connected_account_id='ca_fixture', redirect_url='https://example.com/secret')
    assert client.post(CONNECT).status_code == 409
    reply['redirect_url'] = LINK
    monkeypatch.setattr(httpx, 'get', lambda url, **kwargs: httpx.Response(
        200, json={'status': 'FAILED'}, request=httpx.Request('GET', url)))
    assert client.post(CONNECT).is_success
    reply = dict(status=403, data={'error': 'sensitive data'})
    response = client.post(CHECK)
    assert response.status_code == 409 and 'sensitive data' not in response.text
    assert client.get('/settings').json()['gmail_provider'] == 'direct'
    monkeypatch.delenv('COMPOSIO_API_KEY')
    assert not client.get('/settings').json()['composio_configured']
    assert client.post(CONNECT).status_code == 409
