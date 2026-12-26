import json
from time import monotonic, sleep, time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
from career_agent import credentials
import requests
from fastapi.testclient import TestClient
from google_auth_oauthlib.flow import InstalledAppFlow

from career_agent.api import create_app
from career_agent.google_tools import GMAIL_SCOPE, GoogleTools

CLIENT = {'installed': {
    'client_id': 'fixture.apps.googleusercontent.com', 'client_secret': 'fixture-private',
    'auth_uri': 'https://accounts.google.com/o/oauth2/auth', 'token_uri': 'https://oauth2.googleapis.com/token',
    'redirect_uris': ['http://localhost'],
}}


@pytest.mark.parametrize('packaged', [True, False])
@pytest.mark.parametrize('accept', [True, False])
def test_gmail_connect_checks_desktop_consent_and_persists_only_verified_mail(tmp_path, monkeypatch, accept, packaged):
    exchanged = []

    def exchange(flow, *, authorization_response, **kwargs):
        query = parse_qs(urlsplit(authorization_response).query)
        assert flow.code_verifier and query.get('code') == ['synthetic-code']
        exchanged.append(query['state'][0])
        flow.oauth2session.token = dict(access_token='fixture-access', refresh_token='fixture-refresh',
                                        expires_at=time() + 3600, scope=[GMAIL_SCOPE])

    def build(name, version, creds):
        assert (name, version) == ('gmail', 'v1') and creds.scopes == [GMAIL_SCOPE]
        if not accept:
            raise ValueError('fixture-private rejected')
        return SimpleNamespace(users=lambda: SimpleNamespace(getProfile=lambda **kw: SimpleNamespace(
            execute=lambda: {'emailAddress': 'synthetic@example.invalid'})))

    monkeypatch.setattr(InstalledAppFlow, 'fetch_token', exchange)
    monkeypatch.setattr(GoogleTools, 'build_service', staticmethod(build))
    client = TestClient(create_app(tmp_path))
    assert not client.get('/settings').json()['gmail_configured']
    if packaged:
        monkeypatch.setenv('CAREER_DESKTOP', '1')
        monkeypatch.setenv('CAREER_GOOGLE_DESKTOP_ID', CLIENT['installed']['client_id'])
        monkeypatch.setenv('CAREER_GOOGLE_DESKTOP_SECRET', CLIENT['installed']['client_secret'])
        assert not (tmp_path / 'google/client_secret.json').exists()
    else:
        for invalid in [b'z' * (16 * 1024 + 1), b'{}', json.dumps({'installed': {
            **CLIENT['installed'], 'token_uri': 'https://example.invalid/steal',
        }}).encode()]:
            response = client.post('/settings/gmail/client', files={'file': ('not-client.json', invalid)})
            assert response.status_code == 422 and 'fixture-private' not in response.text

        response = client.post('/settings/gmail/client', files={'file': ('client.json', json.dumps(CLIENT))})
        assert response.json() == {'configured': True}
        assert (tmp_path / 'google/client_secret.json').stat().st_mode & 0o777 == 0o600
    assert client.get('/settings').json()['gmail_configured']
    started = client.post('/settings/gmail/connect').json()
    assert client.post('/settings/gmail/connect').json() == started
    attempt = '/settings/gmail/connection/' + started['attempt']
    assert client.get(attempt).json() == {'status': 'waiting'}
    params = parse_qs(urlsplit(started['url']).query)
    assert params['scope'] == [GMAIL_SCOPE] and params['code_challenge_method'] == ['S256']
    callback = params['redirect_uri'][0]
    assert urlsplit(callback).hostname == '127.0.0.1'
    with requests.Session() as browser:
        browser.trust_env = False
        page = browser.get(callback + '?' + urlencode({'code': 'synthetic-code', 'state': params['state'][0]}), timeout=3)
    assert 'Return to Career Agent' in page.text
    deadline = monotonic() + 5
    while client.get(attempt).json()['status'] == 'waiting' and monotonic() < deadline:
        sleep(.025)
    assert client.get(attempt).json() == {'status': 'connected' if accept else 'failed'}
    assert exchanged == params['state']
    reloaded = TestClient(create_app(tmp_path))
    settings = reloaded.get('/settings')
    assert settings.json()['gmail_connected'] == accept
    token = tmp_path / 'google/token.json'
    assert token.exists() == (accept and not credentials.NATIVE)
    if token.exists():
        assert token.stat().st_mode & 0o777 == 0o600
    assert all(value not in settings.text for value in ('fixture-private', 'fixture-refresh', 'synthetic@'))


def test_refresh_cannot_overwrite_a_new_consent(tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone

    from google.oauth2.credentials import Credentials

    from career_agent.google_tools import save_oauth_token

    google = GoogleTools(tmp_path)
    original = {
        'token': 'old-token', 'refresh_token': 'old-refresh', 'client_id': 'test',
        'client_secret': 'test', 'scopes': [GMAIL_SCOPE], 'expiry': '2020-01-01T00:00:00Z',
    }
    replacement = {**original, 'token': 'new-token', 'refresh_token': 'new-refresh'}
    save_oauth_token(google.home, json.dumps(original))

    def refresh(credentials, request):
        save_oauth_token(google.home, json.dumps(replacement))
        credentials.token = 'refreshed-but-old-token'
        credentials.expiry = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=1)

    monkeypatch.setattr(Credentials, 'refresh', refresh)
    assert google.credentials().token == 'refreshed-but-old-token'
    assert json.loads(credentials.read(tmp_path / credentials.GOOGLE)) == replacement


@pytest.mark.parametrize('receipt_page', [2, 5])
def test_worker_finds_recent_receipt_on_original_tracker_row(tmp_path, monkeypatch, receipt_page):
    from datetime import datetime, timedelta, timezone

    from career_agent.api import LOCAL_SCOPE
    from career_agent.gmail_receipts import watch_receipts

    app = create_app(tmp_path)
    store = app.state.store
    instant = datetime.now(timezone.utc)
    sent = (instant - timedelta(minutes=4)).isoformat()
    for key, company in [('target', 'Example Studio'), ('control', 'Example Instruments')]:
        store.put(LOCAL_SCOPE, 'application', key, dict(
            job=dict(company=company, title='Data Analyst'), status='submitted', submitted_at=sent,
            updated_at=sent, events=[dict(status='submitted', occurred_at=sent)]))

    visited = []
    opened = []

    class Inbox:
        def search(self, query, limit, *, page_token=None):
            assert '-in:sent' in query and '-in:drafts' in query and limit == 50
            visited.append(page_token)
            page = int(page_token) if page_token else 1
            if page == receipt_page:
                return dict(messages=[dict(id='receipt')])
            messages = [dict(id='interview')] if page == 1 else []
            return dict(messages=messages, nextPageToken=str(page + 1))

        def message(self, key):
            opened.append(key)
            subject = ('Example Studio Data Analyst application received' if key == 'receipt'
                       else 'Invitation to interview at Example Instruments for Data Analyst')
            return dict(internalDate=int(instant.timestamp() * 1000), payload={
                'headers': [dict(name='Subject', value=subject)]})

    delays = []

    def stop(delay):
        delays.append(delay)
        return len(delays) == 3

    monkeypatch.setattr(GoogleTools, 'status', lambda *a, **kw: {'connected': True})
    monkeypatch.setattr(GoogleTools, 'messages', lambda _: Inbox())
    watch_receipts(store, LOCAL_SCOPE, SimpleNamespace(wait=stop))
    assert delays == [0, 120, 120]
    pages = [None, *map(str, range(2, receipt_page + 1))]
    assert visited[:receipt_page] == pages
    assert opened.count('receipt') == 1
    rows = TestClient(app).get('/applications/history').json()['applications']
    target, control = ({row['id']: row for row in rows}[key] for key in ('target', 'control'))
    assert target['status'] == 'submitted'
    assert control['status'] == 'interview'
    assert target['submitted_at'] == sent
    assert [event['origin'] for event in target['events']] == [None, 'gmail']
    assert [event['origin'] for event in control['events']] == [None, 'gmail']
    receipt = store.get(LOCAL_SCOPE, 'application', 'target')['events'][1]['evidence']
    assert receipt['classification'] == 'confirmation' and receipt['message_id'] == 'receipt'
