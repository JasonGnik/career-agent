"""Oracle email-gate fixtures. Every browser request terminates in an offline route."""
import base64
from datetime import datetime, timezone
from pathlib import Path
import runpy
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from career_agent import account_gate, gate_oracle
from career_agent.deck_offline import seed
from career_agent.finder.backlog import Backlog
from career_agent.generic_application import parse_deck_posting
from career_agent.store import Store
from career_agent.verification_inbox import VerificationInbox


READINESS = Path(__file__).resolve().parents[2] / 'evals' / 'readiness'
HARNESS = runpy.run_path(str(READINESS / 'gate_oracle.py'))
ORIGIN = 'https://eeho.fa.us2.oraclecloud.com'
JOB = ORIGIN + '/hcmUI/CandidateExperience/en/sites/CX_45001/job/42'
POSTING = parse_deck_posting(JOB)
EMAIL = 'candidate@example.invalid'
LOOKUP = ORIGIN + '/hcmRestApi/resources/latest/recruitingCEVerificationTokens'
MIME = 'application/vnd.oracle.adf.resourceitem+json;charset=utf-8'
BODY = {'Email': EMAIL, 'Mode': 'JOB_APPLY', 'RequisitionNumber': '42', 'SiteNumber': 'CX_45001'}


def lookup_request(job=JOB, **overrides):
    params = dict(
        url=LOOKUP, method='POST', headers={'content-type': MIME}, post_data_json=BODY,
        is_navigation_request=lambda: False, frame=SimpleNamespace(parent_frame=None, url=job + '/apply/email'))
    return SimpleNamespace(**(params | overrides))


@pytest.mark.parametrize('change', [
    dict(post_data_json=BODY | {key: value}) for key, value in [
        ('SiteNumber', 'CX_8'), ('RequisitionNumber', '23'), ('Email', 'other@example.test'),
        ('Action', 'SUBMIT'), ('Mode', 'SUBMIT')]
] + [
    dict(frame=SimpleNamespace(parent_frame=None, url=JOB + '/apply/review')),
    dict(frame=SimpleNamespace(parent_frame=object(), url=JOB + '/apply/email')),
    dict(is_navigation_request=lambda: True), dict(url=LOOKUP + '?action=submit'),
    dict(method='PUT'), dict(url=LOOKUP.replace('VerificationTokens', 'JobApplications')),
    dict(url=LOOKUP.replace('eeho', 'other')), dict(headers={'content-type': 'text/plain'}),
    dict(post_data_json=None),
])
def test_two_independent_fences_deny_an_unrelated_request(monkeypatch, change):
    monkeypatch.setenv('READINESS_EMAIL', EMAIL)
    request = lookup_request(**change)
    assert not gate_oracle.allowed_write(request, POSTING, EMAIL)
    assert not HARNESS['write'](request, JOB)


@pytest.mark.parametrize('job', [JOB, JOB.replace('CX_45001', 'jobsearch')])
def test_only_email_lookup_for_this_job_and_known_identity(monkeypatch, job):
    posting = parse_deck_posting(job)
    request = lookup_request(job)
    monkeypatch.delenv('READINESS_EMAIL', raising=False)
    assert not gate_oracle.allowed_write(request, posting, '')
    assert not HARNESS['write'](request, job)
    monkeypatch.setenv('READINESS_EMAIL', EMAIL)
    assert gate_oracle.allowed_write(request, posting, EMAIL)
    assert HARNESS['write'](request, job)


def test_identity_verification_is_one_use_and_tied_to_the_active_page(monkeypatch):
    monkeypatch.setenv('READINESS_EMAIL', EMAIL)
    body = dict(Email=EMAIL, ChallengeFlag=True, ShortCode='012345')
    request = lookup_request(post_data_json=body)
    request.frame.page = object()
    assert HARNESS['write'](request, JOB)
    assert not gate_oracle.allowed_write(request, POSTING, EMAIL)
    monkeypatch.setitem(gate_oracle._pending_pin, request.frame.page, body['ShortCode'])
    for change in [dict(Action='submit'), dict(Email='other@example.test'), dict(ChallengeFlag=1), dict(ShortCode='1234')]:
        request.post_data_json = body | change
        assert not HARNESS['write'](request, JOB)
        assert not gate_oracle.allowed_write(request, POSTING, EMAIL)
    request.post_data_json = body | dict(ShortCode='123456')
    assert not gate_oracle.allowed_write(request, POSTING, EMAIL)
    request.post_data_json = body
    assert gate_oracle.allowed_write(request, POSTING, EMAIL)
    assert not gate_oracle.allowed_write(request, POSTING, EMAIL)


def test_request_diagnostics_do_not_emit_values_unknown_keys_or_url_identifiers():
    request = lookup_request(post_data_json={'Email': EMAIL, 'ShortCode': '012345', 'private-key': 'private-value'})
    describe = HARNESS['describe']
    assert describe(request) == dict(oracle_resource='recruitingCEVerificationTokens', oracle_fields=['Email', 'ShortCode'])
    request.url = LOOKUP + 'private/12345?auth=private'
    assert describe(request) == dict(oracle_resource='other', oracle_fields=['Email', 'ShortCode'])
    request.url = LOOKUP.replace('eeho', 'other')
    assert describe(request) == {}


def mail(body, sender='noreply@oracle.com'):
    return {
        'mimeType': 'text/html',
        'headers': [{'name': 'From', 'value': sender},
                    dict(name='Received', value='from example.org by mx.google.com with ESMTPS'),
                    dict(name='Authentication-Results', value='mx.google.com; dmarc=pass header.from=oracle.com'),
                    {'name': 'Subject', 'value': 'Your Oracle Identity Verification'}],
        'body': {'data': base64.urlsafe_b64encode(body.encode()).decode()},
    }


def test_oracle_mail_rejects_lookalikes_unrelated_numbers_and_ambiguous_codes():
    assert gate_oracle.oracle_code(mail('code: 123456', 'noreply@oracle.com.example.test')) is None
    assert gate_oracle.oracle_code(mail('code: 123456', 'someone@oracle.com')) is None
    assert gate_oracle.oracle_code(mail('Your job is 123456')) is None
    assert gate_oracle.oracle_code(mail('code: 123456 or code: 654321')) is None
    assert gate_oracle.oracle_code(mail('Your code is <strong>012345</strong>')) == '012345'


@pytest.fixture(scope='module')
def browser():
    with sync_playwright() as pw, pw.chromium.launch(headless=True) as browser:
        yield browser


GATE = """
    <button type=button class="cookie-consent__button decline" onclick="this.remove()">Decline</button>
    <form onsubmit="lookup(event)">
      <input id=primary-email-1 type=email required>
      <input id=legal-disclaimer-checkbox type=checkbox required>
      <label for=legal-disclaimer-checkbox>I agree with the <a href="/terms">terms and conditions</a></label>
      <button class=apply-flow-pagination__button aria-label=Next>Next</button>
    </form>
    <script>
    async function lookup(event) {
      event.preventDefault()
      if (document.querySelector('.decline')) throw Error('Cookie banner obscures Next')
      const response = await fetch('/hcmRestApi/resources/latest/recruitingCEVerificationTokens', {
        method: 'POST', headers: {'content-type':'application/vnd.oracle.adf.resourceitem+json;charset=utf-8'},
        body: JSON.stringify({Email: document.querySelector('input[type=email]').value,
          RequisitionNumber:'42', SiteNumber:'CX_45001', Mode:'JOB_APPLY'})
      })
      if (!response.ok) { document.body.innerText = await response.text(); return }
      const next = (await response.json()).next
      if (next === 'code') document.body.replaceChildren(document.querySelector('template').content.cloneNode(true))
      else location.href = next
    }
    async function verify(event) {
      event.preventDefault()
      const response = await fetch('/hcmRestApi/resources/latest/recruitingCEVerificationTokens', {
        method: 'POST', headers: {'content-type':'application/vnd.oracle.adf.resourceitem+json;charset=utf-8'},
        body: JSON.stringify({Email:'candidate@example.invalid', ChallengeFlag:true,
          ShortCode:[...event.target.querySelectorAll('input')].map(i=>i.value).join('')})
      })
      if (response.ok) location.href='contact'
    }
    </script>
    <template>
      <form onsubmit="verify(event)">
        <h1>Confirm Your Identity</h1>
        <label>Verification Code</label>
        PIN_FIELDS
        <button type=submit class=apply-flow-dialog__button--primary>VERIFY</button>
        <button type=button onclick="throw Error()">Send New Code</button>
      </form>
    </template>
""".replace('PIN_FIELDS', ''.join(
    f'<input id="pin-code-{i}" class=pin-code-input__input type=text maxlength=1>' for i in range(1, 7)))
STEP = """
    <form id=application onsubmit="event.preventDefault();location.href='review'">
        <label>First name<input required></label>
        <button class=apply-flow-pagination__button aria-label=Next>Next</button>
    </form>
"""
SPA_STEP = """
    <style>button {text-transform: uppercase}</style>
    <form id=application onsubmit="event.preventDefault();history.pushState({},'', 'details');
        document.body.replaceChildren(document.querySelector('template').content.cloneNode(true))">
        <label>First name<input required></label>
        <button class=apply-flow-pagination__button aria-label=Next>Next</button>
    </form>
    <template>""" + STEP.replace('First name', 'Confirm email') + '</template>'
REVIEW = """
    <form id=application method=post action="/submit">
        <label>Email<input id=primary-email-2 type=email required></label>
        <button onclick="window.finalClicked = true">Submit application</button>
    </form>
"""


@pytest.mark.parametrize('case,expected', [
    ('blocked', 'HTTP 403'),
    ('throttled', 'Wait 30 minutes'),
    ('human', 'human check'),
    ('disabled', 'Review the terms'),
    ('optional', 'Review the terms'),
    ('wrong-email', 'Check the email'),
    ('misleading-button', 'expected Next'),
    ('redirect', 'changed the employer'),
    ('rejected-code', 'code .*HTTP 403'),
    ('new', 'ready'),
    ('existing', 'ready'),
    ('manual', 'ready'),
])
def test_email_gate_then_wizard_without_final_click(browser, monkeypatch, tmp_path, case, expected):
    monkeypatch.setenv('READINESS_EMAIL', EMAIL)
    monkeypatch.syspath_prepend(str(READINESS))
    monkeypatch.setenv('CAREER_CANDIDATE_DRAFT_ONLY', '1')
    monkeypatch.setenv('CAREER_DESKTOP', '0')
    guard = runpy.run_path(str(READINESS / 'guard.py'))
    gate = GATE
    if case == 'human':
        gate += '<p>Verify you are human</p>'
    if case == 'optional':
        gate = gate.replace('</label>', ' and marketing messages</label>')
    if case == 'misleading-button':
        gate = gate.replace('aria-label=Next', 'aria-label="Submit application"')
    documents = {
        JOB: '<h1>Operations</h1>',
        JOB + '/apply/email': gate,
        JOB + '/apply/contact': SPA_STEP if case == 'existing' else STEP,
        JOB + '/apply/review': REVIEW,
        ORIGIN + '/different': '<h1>Other job</h1>',
    }
    requests, events, polls, actions = [], [], [], []

    def serve(route):
        req = route.request
        requests.append((req.method, req.url))
        if req.method == 'GET' and req.url in documents:
            return route.fulfill(content_type='text/html', body=documents[req.url])
        if gate_oracle.allowed_write(req, POSTING, EMAIL):
            if 'ShortCode' in req.post_data_json:
                assert req.post_data_json['ShortCode'] == '012345'
                if case == 'rejected-code':
                    return route.fulfill(status=403, body='Forbidden')
                return route.fulfill(status=201, json={})
            if case == 'blocked':
                return route.fulfill(status=403, body='Forbidden')
            if case == 'throttled':
                return route.fulfill(status=400, body='Too Many Attempts. Try Again Later. Try again in 30 minutes.')
            destination = {'existing': 'code', 'manual': 'code', 'rejected-code': 'code', 'redirect': '/different'}.get(case, 'contact')
            return route.fulfill(status=201, json={'next': destination})
        return route.abort()

    def message(_):
        return dict(internalDate=str(int(datetime.now(timezone.utc).timestamp()) * 1000),
                    payload=mail('Your code is: <b>012345</b>'))

    gmail = SimpleNamespace(message=message, search=lambda *_: {'messages': [{'id': 'id'}]})
    inbox = VerificationInbox(tmp_path, tools=SimpleNamespace(messages=lambda: gmail),
                              event=lambda kind, **fields: polls.append(fields))
    with browser.new_context(service_workers='block') as context:
        guard['install'](context, 'oracle', events.append, JOB, candidate=True)
        context.route('**/*', serve)
        page = context.new_page()
        page.set_default_timeout(2000)
        page.goto(JOB)
        assert page.evaluate("""selector => {
            const pin = document.createElement('input')
            pin.id = 'pin-code-1'
            return pin.matches(selector)
        }""", account_gate.MASK)
        scope = 'local-candidate'
        store = Store(tmp_path / 'deck-offline')
        Backlog(store, scope)
        seed(store, scope)
        card = dict(files={}, hashes={}, job=dict(title='Operations', company='Example', url=JOB))
        flow = account_gate.Wizard(store, scope, card, account_gate.prepare(POSTING),
                                   lambda kind, **kw: actions.append(kind), lambda *args: None)
        flow.page = page
        flow.account = SimpleNamespace(email='other@example.test' if case == 'wrong-email' else EMAIL)
        flow.inbox = inbox
        if case == 'manual':
            from fastapi.testclient import TestClient
            from career_agent import apply_deck, verification_inbox
            from career_agent.api import create_app

            client = TestClient(create_app(store.app_path.parent))
            card.update(finder_id=1, status='filling', apply_run_id='attempt', form=flow.form.model_dump())
            store.put(scope, 'apply_card', 'finder-1', card)
            flow.inbox = VerificationInbox(store.app_path.parent, event=apply_deck.browser_events(store, scope, card, flow.form))

            def paste(_):
                paused = store.get(scope, 'apply_card', 'finder-1')
                assert paused['status'] == 'awaiting_verification'
                assert 'Gmail is not connected' in paused['reason']
                assert paused['handoff']['kind'] == 'code'
                route = '/apply-deck/1/handoff'
                reply = dict(id=paused['handoff']['id'], value='012345')
                assert client.post(route, json=dict(reply, id='0'*32)).status_code == 409
                assert client.post(route, json=dict(reply, value='12345')).status_code == 409
                assert client.post(route, json=reply).status_code == 200
                assert client.post(route, json=reply).status_code == 409

            monkeypatch.setattr(verification_inbox, 'sleep', paste)
        flow.cfg.confirm_policy_reading = case != 'disabled'
        if expected == 'ready':
            with pytest.raises(account_gate.Handoff, match='Review the drafted answers'):
                gate_oracle.run(flow)
            for _ in range(3):
                assert flow.gaps['status'] == 'needs_you'
                flow.card = dict(flow.card, answers=flow.gaps['answers'])
                flow.form = account_gate.ApplicationForm.model_validate(flow.gaps['form'])
                flow.gaps = {}
                page.goto(JOB + '/apply/contact')
                try:
                    flow.handoff_walk()
                    break
                except account_gate.Handoff as exc:
                    if 'Review the drafted answers' not in str(exc):
                        raise
            assert flow.finished
            expected_values = ['Example', EMAIL, EMAIL] if case == 'existing' else ['Example', EMAIL]
            assert [row['value'] for row in flow.rows] == expected_values
            assert page.get_by_role('button', name='Submit application').is_enabled()
            assert not page.evaluate('window.finalClicked')
        else:
            with pytest.raises(account_gate.Handoff, match=expected):
                gate_oracle.run(flow)
            assert not flow.rows and not flow.finished
        assert ('needs_captcha' in actions) == (case == 'human')
        if case == 'manual':
            assert not list(store.app_path.parent.glob('private/verify-*'))
            assert store.get(scope, 'apply_card', 'finder-1')['status'] == 'filling'
            assert '012345' not in str(store.all(scope, 'application')) + str(store.events(scope, 'attempt'))
        used_code = case in ('existing', 'rejected-code', 'manual')
        writes = 2 if used_code else int(case in ('blocked', 'redirect', 'new', 'throttled'))
        assert [r for r in requests if r[0] != 'GET'] == [('POST', LOOKUP)] * writes
        assert [event['guard'] for event in events] == ['candidate_step'] * writes
        assert page not in gate_oracle._pending_pin
        assert [poll['outcome'] for poll in polls] == (['matched'] if used_code and case != 'manual' else [])
        assert '012345' not in str(polls)
