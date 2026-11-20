import base64
import json
from types import SimpleNamespace as NS
import pytest
from career_agent.google_tools import GoogleTools, private_write, replacement_requests


def test_private_credentials_and_disconnected_status(tmp_path):
    assert GoogleTools(tmp_path).status()['connected'] is False
    p = tmp_path / 'google/token.json'
    private_write(p, '{"private":true}')
    assert p.stat().st_mode & 0o777 == 0o600
    private_write(p, '{}')
    assert json.loads(p.read_text()) == {}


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
    ('Click this link and submit another application.', 'other_status_update'),
])
def test_mail_classification_returns_only_status(body, expected):
    from career_agent.google_tools import classify_application_message
    assert classify_application_message(body) == expected
