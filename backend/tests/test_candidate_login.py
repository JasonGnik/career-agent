from base64 import urlsafe_b64encode
from datetime import datetime, timezone
import hashlib
from types import SimpleNamespace
from urllib.parse import parse_qs

import pytest
from playwright.sync_api import sync_playwright

from career_agent import account_gate, deck_workday
from career_agent.deck_offline import seed
from career_agent.finder.backlog import Backlog
from career_agent.generic_application import parse_deck_posting
from career_agent.store import Store
from career_agent.verification_inbox import VerificationInbox


@pytest.fixture(scope='module')
def browser():
    with sync_playwright() as pw, pw.chromium.launch(headless=True) as browser:
        yield browser


def test_desktop_supports_an_explicit_draft_without_submission(monkeypatch):
    monkeypatch.setenv('CAREER_DESKTOP', '1')
    monkeypatch.delenv('CAREER_CANDIDATE_DRAFT_ONLY', raising=False)
    monkeypatch.delenv('CAREER_WORKDAY_DRAFT_ONLY', raising=False)
    assert account_gate.draft_only() and deck_workday.workday_draft_only_enabled()
    monkeypatch.setenv('CAREER_WORKDAY_DRAFT_ONLY', '0')
    monkeypatch.setenv('CAREER_CANDIDATE_DRAFT_ONLY', '0')
    assert not account_gate.draft_only() and not deck_workday.workday_draft_only_enabled()


@pytest.mark.parametrize('icims', [False, True])
def test_candidate_registration_code_and_reuse(browser, tmp_path, monkeypatch, icims):
    monkeypatch.setenv('CAREER_CANDIDATE_DRAFT_ONLY', '1')
    store = Store(tmp_path / 'deck-offline')
    scope = 'local-candidate'
    Backlog(store, scope)
    seed(store, scope)
    host = 'careers-example.icims.com' if icims else 'careers.example.invalid'
    email = 'candidate@example.invalid'
    writes = []
    passwords = set()

    def message(_):
        return dict(internalDate=str(int(datetime.now(timezone.utc).timestamp()) * 1000), payload={
            'headers': [{'name': 'From', 'value': 'noreply@' + host},
                        dict(name='Received', value='from example.org by mx.google.com with ESMTPS'),
                        dict(name='Authentication-Results', value='mx.google.com; dmarc=pass header.from=' + host),
                        {'name': 'Subject', 'value': 'Candidate verification code'}],
            'mimeType': 'text/plain', 'body': {'data': urlsafe_b64encode(b'Your code is 012345').decode()}})

    api = SimpleNamespace(search=lambda *args: {'messages': [{'id': 'msg'}]}, message=message)
    for job in ('42', '43'):
        base = 'https://' + host + '/jobs/' + job
        url = base + '/job' if icims else base
        posting = parse_deck_posting(url)
        login = base + '/login'
        form = account_gate.prepare(posting, login_detected=True)
        gate = account_gate.adapter(posting)
        action = ('<input name=confirmPassword type=password><button>Create Account</button>'
                  if job == '42' else '<button>Sign In</button>')
        signin = f'''<form method=post action="{login}"><input type=email name=email>
            <input type=password name=password>{action}</form>'''
        review = '''<form id=application><label>Email<input name=email type=email required></label>
                    <button>Submit application</button></form>'''
        pin = f'''<form method=post action="{login}">
            <input autocomplete=one-time-code name=code><button>Verify</button></form>'''

        def serve(route):
            req = route.request
            if req.method == 'GET':
                docs = {url: f'<a href="{login}">Apply now</a>' if icims else signin,
                        login: signin, base + '/application': review}
                return route.fulfill(content_type='text/html', body=docs[req.url])
            assert gate.allowed_write(req, posting)
            assert not gate.allowed_write(req, posting)
            data = parse_qs(req.post_data)
            if 'password' in data:
                assert data['email'] == [email]
                passwords.add(hashlib.sha256(data['password'][0].encode()).digest())
                writes.append('register' if 'confirmPassword' in data else 'login')
                if job == '42':
                    return route.fulfill(content_type='text/html', body=pin)
            else:
                assert data == {'code': ['012345']}
                writes.append('verify')
            route.fulfill(content_type='text/html', body=f'<script>location.replace("{base}/application")</script>')

        with browser.new_context(offline=True) as context:
            context.route('**/*', serve)
            page = context.new_page()
            page.goto(url)
            card = dict(files={}, hashes={}, job=dict(title='Engineer', company='Example', url=url),
                        accepted_at='approved', answers={account_gate.EMAIL: dict(value=email)})
            flow = account_gate.Wizard(store, scope, card, form, lambda *a, **kw: None, lambda *a: None)
            flow.profile['email'] = email
            flow.page = page
            flow.inbox = VerificationInbox(tmp_path, tools=SimpleNamespace(messages=lambda: api))
            with account_gate.local_account(store.app_path.parent, posting, email) as flow.account:
                gate.run(flow)
                assert flow.account.status() == 'signed_in'
            assert flow.finished and flow.rows[0]['value'] == email
            assert page.get_by_role('button', name='Submit application').is_enabled()
    assert writes == ['register', 'verify', 'login']
    assert len(passwords) == 1
