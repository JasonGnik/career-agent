import base64
import json
from time import time
from types import SimpleNamespace as NS
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
from career_agent import credentials
from career_agent.google_tools import DRIVE_SCOPE, GMAIL_SCOPE, GoogleTools, connect, private_write, replacement_requests


def test_private_credentials_and_disconnected_status(tmp_path):
    assert GoogleTools(tmp_path).status()['connected'] is False
    p = tmp_path / 'google/token.json'
    private_write(p, '{"private":true}')
    assert p.stat().st_mode & 0o777 == 0o600
    private_write(p, '{}')
    assert json.loads(p.read_text()) == {}


def test_gmail_settings_use_utf8(tmp_path):
    path = tmp_path / 'google/gmail.json'
    private_write(path, '{"account":"René"}')
    assert path.read_bytes() == '{"account":"René"}'.encode('utf-8')
    assert GoogleTools(tmp_path).gmail_settings() == {'account': 'René'}


@pytest.mark.parametrize('valid_state', [True, False])
def test_desktop_manual_connect_with_gmail_only(tmp_path, monkeypatch, valid_state):
    from google_auth_oauthlib.flow import InstalledAppFlow

    private_write(tmp_path / 'google/client_secret.json', json.dumps({'installed': {
        'client_id': 'fixture.apps.googleusercontent.com', 'client_secret': 'fixture',
        'auth_uri': 'https://accounts.google.com/o/oauth2/auth', 'token_uri': 'https://oauth2.googleapis.com/token',
        'redirect_uris': ['http://localhost']}}))
    response_file = tmp_path / 'response.txt'
    calls = []

    def write_response(url):
        params = parse_qs(urlsplit(url).query)
        assert params['scope'] == [GMAIL_SCOPE]
        assert params['code_challenge_method'] == ['S256'] and params['code_challenge']
        assert params['redirect_uri'] == ['http://127.0.0.1:8765/']
        private_write(response_file, params['redirect_uri'][0] + '?' + urlencode({
            'state': params['state'][0] if valid_state else 'wrong', 'code': 'fixture-code'}))

    def exchange(flow, **kwargs):
        assert flow.code_verifier and kwargs['code'] == 'fixture-code'
        calls.append('exchange')
        flow.oauth2session.token = dict(access_token='fixture-access', refresh_token='fixture-refresh',
                                        expires_at=time() + 3600, scope=[GMAIL_SCOPE])

    def build(name, version, creds):
        assert (name, version) == ('gmail', 'v1')
        assert creds.has_scopes([GMAIL_SCOPE]) and not creds.has_scopes([DRIVE_SCOPE])
        return NS(users=lambda: NS(getProfile=lambda **kw: NS(execute=lambda: {'emailAddress': 'fixture@example.invalid'})))

    monkeypatch.setattr(InstalledAppFlow, 'fetch_token', exchange)
    monkeypatch.setattr(GoogleTools, 'build_service', staticmethod(build))
    if not valid_state:
        with pytest.raises(ValueError, match='Invalid OAuth response'):
            connect(tmp_path, response_file=response_file, announce=write_response)
        assert not calls and not (tmp_path / 'google/token.json').exists() and not response_file.exists()
        return
    result = connect(tmp_path, response_file=response_file, announce=write_response)
    assert calls == ['exchange'] and not response_file.exists()
    assert (tmp_path / credentials.GOOGLE).exists() == (not credentials.NATIVE)
    tools = GoogleTools(tmp_path)
    assert tools.status() == {'connected': True, 'scopes': [GMAIL_SCOPE]}
    assert tools.check_connection() == result == {'connected': True, 'email': 'fixture@example.invalid'}
    with pytest.raises(ValueError, match='required permission'):
        tools.service('drive', 'v3')


def test_cannot_edit_unowned_doc(tmp_path):
    result = NS(execute=lambda: {'mimeType': 'application/vnd.google-apps.document'})
    tools = GoogleTools(tmp_path, service_factory=lambda *a: NS(files=lambda: NS(get=lambda **k: result)))
    with pytest.raises(ValueError, match='Career Agent-created'):
        tools.edit_letter('someone-elses-file', 'My letter')


def test_replace_keeps_final_newline_and_uses_doc_indices():
    doc = {'body': {'content': [{'endIndex': 12}]}}
    req = replacement_requests(doc, 'new letter')
    assert req[0]['deleteContentRange']['range'] == {'startIndex': 1, 'endIndex': 11}
    assert req[1]['insertText']['text'] == 'new letter'
    with pytest.raises(ValueError): replacement_requests(doc, '')


def test_sender_query_injection_rejected_without_network(tmp_path):
    tools = GoogleTools(tmp_path, service_factory=lambda *a: pytest.fail('Network called'))
    with pytest.raises(ValueError): tools.application_messages('example.com OR in:anywhere', 123)
    with pytest.raises(ValueError): tools.application_messages('example.com', 0)


def test_mail_decodes_nested_plaintext_and_logs_no_codes(tmp_path):
    seen = []; events = []
    data = base64.urlsafe_b64encode(b'We invite you to interview. Click https://evil.example to create an account. Code 123456').decode().rstrip('=')
    def listing(**kw):
        seen.append(kw)
        return NS(execute=lambda: {'messages': [{'id': 'm1'}]})
    api = NS(list=listing, get=lambda **kw: NS(execute=lambda: {'id': 'm1', 'payload': {
        'mimeType': 'multipart/alternative', 'parts': [{'mimeType': 'text/plain', 'body': {'data': data}}]}}))
    tools = GoogleTools(tmp_path, service_factory=lambda *a: NS(users=lambda: NS(messages=lambda: api)),
        store=NS(event=lambda *a: events.append(a)), scope='local', run_id='run')
    from career_agent.google_tools import execute_google_tool
    rows = execute_google_tool(tools, 'tracking', 'google_application_messages', {'sender':'example.com','after_epoch':123})
    assert rows == [{'id':'m1','received_ms':None,'classification':'interview_invite'}]
    assert seen[0]['q'] == 'from:(example.com) after:123'
    assert '123456' not in repr(events)


def test_agent_boundaries(tmp_path):
    from career_agent.google_tools import execute_google_tool
    tools = GoogleTools(tmp_path, service_factory=lambda *a: pytest.fail('Network called'))
    with pytest.raises(ValueError, match='not available'):
        execute_google_tool(tools, 'applying', 'google_create_letter', {'title': 'x', 'text': 'x'})
    with pytest.raises(ValueError, match='not available'):
        execute_google_tool(tools, 'writing', 'google_application_messages', {})

    with pytest.raises(ValueError, match='not available'):
        execute_google_tool(tools, 'applying', 'google_application_messages', {})


@pytest.mark.parametrize(('body','expected'), [
    ('We would like to schedule an interview.', 'interview_invite'),
    ('Unfortunately we are pursuing other candidates.', 'rejection'),
    ('Thank you for applying. Visit this link to confirm your account.', 'confirmation'),
    ('Thank you for applying. If selected, we will contact you to schedule an interview.', 'confirmation'),
    ('Thank you for applying. If you decide not to move forward, please let us know.', 'confirmation'),
    ('Your application was received. If you are shortlisted, we will invite you to interview.', 'confirmation'),
    ('Thank you for applying. If we do not move forward with your application, you will be notified by email.', 'confirmation'),
    ('Thank you for applying. If your qualifications are a match, we will contact you to schedule an interview.', 'confirmation'),
    ('Please schedule an interview if you are available.', 'interview_invite'),
    ("If you're still interested, we'd like to schedule an interview.", 'interview_invite'),
    ('Please let us know if you are available to schedule an interview.', 'interview_invite'),
    ('Thank you for applying. We will contact you to schedule an interview if you are selected.', 'confirmation'),
    ("Thank you for applying. If your experience aligns with our needs, we'll contact you to schedule an interview.", 'confirmation'),
    ('Thank you for applying. Shortlisted applicants will be invited to schedule an interview.', 'confirmation'),
    ('We reviewed your application.', 'other_status_update'),
    ('Unfortunately, Example Co did not select your application to move forward.', 'rejection'),
    ('Unfortunately, we won’t be moving forward with your application.', 'rejection'),
    ('Click this link and submit another application.', 'other_status_update'),
])
def test_mail_classification_returns_only_status(body, expected):
    from career_agent.google_tools import classify_application_message
    assert classify_application_message(body) == expected
