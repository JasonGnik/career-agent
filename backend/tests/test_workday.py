import hashlib
import json
import re
import time

from fastapi.testclient import TestClient
from career_agent.api import create_app
from career_agent.deck_writing import letter_pdf
from career_agent.worker import tick

import httpx
import pytest

from career_agent import apply_deck, workday_offline
from career_agent.ats_schema import parse_deck_posting, parse_posting
from career_agent.deck_offline import seed
from career_agent.finder.backlog import Backlog
from career_agent.store import Store
from career_agent.workday_accounts import WorkdayAccount
from career_agent.workday_offline import API, DETAILS, HOST, URL, local_wizard, seed_workday

SCOPE = 'local-candidate'


@pytest.fixture
def store(tmp_path):
    store = Store(tmp_path / 'deck-offline')
    Backlog(store, SCOPE)
    seed(store, SCOPE)
    seed_workday(store, SCOPE)
    return store


def prepare(store, *, offline=True, refresh=False, transport=None):
    apply_deck.enqueue_prep(store, SCOPE, 2, offline=offline, refresh=refresh)
    return apply_deck.execute_deck(store, store.claim(), transport=transport)


def configure(store, **changes):
    path = store.app_path.parent / 'apply-profile.json'
    path.write_text(json.dumps({**json.loads(path.read_text()), **changes}))


@pytest.mark.parametrize('url', [URL, URL.replace('/en-US',''), URL.replace('.wd42',''), URL+'?source=fixture'])
def test_posting_identity(url):
    posting = parse_deck_posting(url)
    assert posting.ats == 'workday' and posting.job_id == 'Sample-City/Engineer_J42'
    assert urlsplit_path(posting.source_url) == API
    assert parse_posting(url) is None  # Other executors cannot acquire Workday submission support.


def urlsplit_path(url):
    from urllib.parse import urlsplit
    return urlsplit(url).path


@pytest.mark.parametrize('url', [URL.replace('.com/', '.com.example.org/'), URL.replace('https:', 'http:'),
                                 URL.replace('/job/', '/search/'), URL.replace('/job/', '/job/%2e%2e/'),
                                 URL.replace(HOST, 'user@' + HOST), URL.replace('/job/', '/job/%2F/')])
def test_untrusted_workday_identity(url):
    assert parse_deck_posting(url) is None


def test_closed_posting_never_starts_wizard(store):
    calls = []
    def handle(req):
        calls.append((req.method, str(req.url)))
        return httpx.Response(200, json={'jobPostingInfo':{**DETAILS, 'canApply':False}})
    card = prepare(store, offline=False, transport=httpx.MockTransport(handle))
    assert calls == [('GET','https://' + HOST + API)]
    assert card['status'] == 'needs_manual' and 'closed' in card['reason']


@pytest.mark.parametrize('code,status', [(429, 'ready'), (404, 'needs_manual')])
def test_public_workday_error_is_diagnosed_before_approval(store, code, status):
    calls = []

    def handle(req):
        calls.append((req.method, req.url.path))
        return httpx.Response(code)

    card = prepare(store, offline=False, transport=httpx.MockTransport(handle))
    assert calls == [('GET', API)]
    assert card['status'] == status
    if code == 429:
        assert not card['form']['fields'] and not card['answers']
        assert 'HTTP 429' in card['flags'][0]
    else:
        assert 'HTTP 404' in card['reason']
    assert store.claim() is None


def test_live_workday_hands_off_account_required_before_registration(store, monkeypatch):
    from career_agent.deck_workday import fill_workday

    monkeypatch.setenv('CAREER_ALLOW_SUBMIT', '1')
    with local_wizard('normal') as (url, requests):
        def employer(store, scope, card, form, shot, event, await_answer):
            return fill_workday(store, scope, card, form.model_copy(update={'apply_url': url}),
                                shot, event, await_answer)
        monkeypatch.setattr(apply_deck, 'fill_workday', employer)
        card = prepare(store, offline=False, transport=httpx.MockTransport(workday_offline.posting_response))
        apply_deck.decide(store, SCOPE, 2, action='accept', version=card['version'], live=True)
        result = apply_deck.execute_deck(store, store.claim())
        assert result['status'] == 'needs_manual' and 'requires an employer account' in result['reason']
        assert all(method != 'POST' for method, _ in requests)


def wait_for_card(store, statuses):
    deadline = time.monotonic() + 55
    while time.monotonic() < deadline:
        card = store.get(SCOPE, 'apply_card', 'finder-2')
        if card['status'] in statuses or card['status'] == 'needs_manual':
            return card
        time.sleep(.1)
    pytest.fail(f"Timed out waiting for {statuses}, last status {card['status']}")


@pytest.mark.parametrize('mode, expected', [('normal','submitted'), ('unknown','submitted'),
    ('unconfirmed','verification_pending'), ('verification','needs_manual'), ('occupied','submitted'),
    ('conditional','submitted'), ('early_question','submitted'), ('upload_question','submitted'), ('lost_answer','needs_manual')])
def test_workday_yes_owns_one_tab(store, monkeypatch, mode, expected):
    monkeypatch.setenv('CAREER_ALLOW_SUBMIT', '1')
    pdf = store.app_path.parent / 'candidate.pdf'
    pdf.write_bytes(letter_pdf('Fixture resume'))
    configure(store, resume_pdf=str(pdf))
    client = TestClient(create_app(store.app_path.parent))
    with local_wizard(mode) as (url, requests):
        def employer(store, scope, card, form, shot, event, await_answer):
            from career_agent.deck_workday import fill_workday
            return fill_workday(store, scope, card, form.model_copy(update={'apply_url':url}), shot, event,
                                await_answer, allow_registration=True)
        monkeypatch.setattr(apply_deck, 'fill_workday', employer)
        ready = prepare(store, offline=False, transport=httpx.MockTransport(workday_offline.posting_response))
        assert ready['status'] == 'ready' and ready['form']['fields'] == [] and ready['answers'] == {}
        assert not requests and not (store.app_path.parent / 'private' / 'workday-accounts.json').exists()
        assert apply_deck.deck(store, SCOPE)['cards'][0]['job']['web_fill_supported']
        body = dict(action='accept', version=ready['version'], live=True)
        assert client.post('/apply-deck/2/decision', json=body).status_code == 200
        assert client.post('/apply-deck/2/decision', json=body).status_code == 409
        assert tick(store, keep_tabs=True)[0]
        if mode in ('unknown','early_question','upload_question','lost_answer','conditional'):
            waiting = wait_for_card(store, ['awaiting_answer'])
            assert waiting['status'] == 'awaiting_answer', waiting['reason']
            question, = waiting['form']['fields']
            assert question['label'] == 'Which instrument certification do you hold?'
            assert not any(path.endswith('/finalize') for _,path in requests)
            apply_deck.enqueue_prep(store, SCOPE, 1, offline=True)
            assert tick(store, keep_tabs=True)[0]
            other = store.get(SCOPE, 'apply_card', 'finder-1')
            assert other['status'] in ('ready','needs_you')
            assert client.post('/apply-deck/1/decision',json=dict(action='reject',version=other['version'])).status_code == 200
            later = client.post('/apply-deck/2/decision', json=dict(action='later', version=waiting['version']))
            assert later.json()['status'] == 'awaiting_answer'
            waiting = store.get(SCOPE, 'apply_card', 'finder-2')
            answer = dict(action='save', version=waiting['version'], edits={question['id']:'Fixture certificate'})
            assert client.post('/apply-deck/2/decision', json=answer).json()['status'] == 'filling'
            if mode == 'conditional':
                waiting = wait_for_card(store, ['awaiting_answer'])
                field, = waiting['form']['fields']
                assert field['label'] == 'Who issued it?'
                answer = dict(action='save', version=waiting['version'], edits={field['id']:'Fixture school'})
                assert client.post('/apply-deck/2/decision', json=answer).json()['status'] == 'filling'
            assert store.claim() is None
        result = wait_for_card(store, [expected])
        assert result['status'] == expected, result['reason']
        assert sum(path == workday_offline.JOB_PATH for _,path in requests) == 1
        assert sum(path.endswith('/register') for _,path in requests) == 1
        assert not any(path.endswith('/wrong-method') for _,path in requests)
        sent = mode not in ('verification','lost_answer')
        assert result['submit_clicked'] == sent
        assert sum(path.endswith('/finalize') for _,path in requests) == int(sent)
        if mode not in ('verification','occupied'):
            assert [value for kind,value in requests if kind == 'file_sha256'] == [hashlib.sha256(pdf.read_bytes()).hexdigest()]
        if sent:
            assert result['attachment_mode'] == 'original'
            review = result['readback'][-1]['value']
            assert 'candidate-' in review and 'Example' in review and 'dry-run-' not in review
            if mode in ('unknown','early_question','upload_question','lost_answer','conditional'):
                assert 'Fixture certificate' in review
            if mode == 'conditional':
                assert {r['label'] for r in result['readback'] if r.get('candidate_answer')} == {
                    'Which instrument certification do you hold?', 'Who issued it?'}
        elif mode == 'lost_answer':
            assert 'did not show your answer' in result['reason']
        else:
            assert 'email verification' in result['reason']
        tracked = store.get(SCOPE, 'application', 'finder-2')
        assert bool(tracked.get('submitted_at')) == (expected == 'submitted')
        if expected == 'submitted':
            assert result['evidence']['application_id'] == 'fixture-receipt'


def test_review_requires_exact_visible_answer_under_its_question():
    from playwright.sync_api import sync_playwright
    from career_agent.workday_dom import REVIEW_ANSWER

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        for html, expected, matches in [
                ('No<span hidden>Yes</span>', ['Yes'], False),
                ('Yes, sometimes', ['Yes'], False),
                ('Yes', ['Yes'], True),
                ('<div>Alpha</div><div>Beta</div>', ['Alpha','Beta'], True),
                ('Unexpected<div>Alpha</div><div>Beta</div>', ['Alpha','Beta'], False),
                ('<div>Alpha</div><div hidden>Beta</div>', ['Alpha','Beta'], False)]:
            page.set_content(f'<main><dl><dt>First question?</dt><dd>{html}</dd>'
                             '<dt>Other question?</dt><dd>Yes</dd></dl></main>')
            assert page.locator('main').evaluate(REVIEW_ANSWER, dict(label='First question?', values=expected)) == matches
        browser.close()


def test_second_finder_card_cannot_submit_same_workday_requisition(store):
    old_url = URL.replace('/en-US', '').replace('/Careers/', '/External/').replace('/Sample-City/', '/Alternate-Location/')
    store.put(SCOPE, 'application','finder-9', dict(status='verification_pending',
        job={'employer_url':old_url}, events=[]))
    with store.db() as db, pytest.raises(ValueError, match='unresolved attempt'):
        apply_deck.check_prior_attempt(db, SCOPE, {'finder_id':2,'job':{'employer_url':URL}})


def test_duplicate_reconciliation_blocks_workday_preparation_before_sign_in(store, monkeypatch):
    monkeypatch.setenv('CAREER_ALLOW_SUBMIT', '1')
    old_url = URL.replace('/en-US', '').replace('/Sample-City/', '/Another-Site/')
    store.put(SCOPE, 'application','finder-9', dict(status='verification_pending', job={'employer_url':old_url}, events=[]))
    monkeypatch.setattr(apply_deck, 'run_workday', lambda *args: pytest.fail('Prior attempt opened'))
    with pytest.raises(ValueError, match='unresolved attempt'):
        prepare(store, offline=False, transport=httpx.MockTransport(workday_offline.posting_response))
    assert store.claim() is None


def test_accepted_dry_run_does_not_block_other_card(store):
    store.put(SCOPE, 'application','finder-9', dict(status='needs_manual', accepted_at='today', job={'employer_url':URL}, events=[]))
    store.put(SCOPE, 'apply_card', 'finder-9', dict(authorized_submit=False))
    with store.db() as db:
        apply_deck.check_prior_attempt(db, SCOPE, {'finder_id':2, 'job':{'employer_url':URL}})


def test_legacy_workday_verification_can_retry_after_non_submitting_accept(store):
    job = dict(company='Example Instruments', title='Engineer', ats='workday', url=URL, employer_url=URL)
    card = dict(finder_id=2, job=job, version=4, status='needs_manual', accepted_at='yesterday',
                authorized_submit=False, reason='Workday account needs email verification', offline=True)
    store.put(SCOPE, 'apply_card', 'finder-2', card)
    store.put(SCOPE, 'application', 'finder-2', dict(job=job, status='needs_manual', accepted_at='yesterday', events=[]))
    client = TestClient(create_app(store.app_path.parent))
    assert client.post('/apply-deck/2/retry').status_code == 202
    assert store.claim()['payload']['stage'] == 'prepare'
    assert not store.get(SCOPE,'apply_card','finder-2').get('accepted_at')


def test_legacy_failed_dry_run_can_prepare_but_not_a_live_attempt():
    card = {'job':{'ats':'workday'}, 'accepted_at':'yesterday', 'status':'needs_manual', 'authorized_submit':False}
    assert apply_deck.legacy_workday_draft(card)
    assert not apply_deck.legacy_workday_draft({**card, 'authorized_submit':True})


def test_unique_secrets_and_redacted_exception(tmp_path):
    class BrokenControl:
        def get_attribute(self, _):
            return 'password'
        def fill(self, value):
            raise RuntimeError(value)
    for host in (HOST, 'example2.wd5.myworkdayjobs.com'):
        account = WorkdayAccount(tmp_path, host, 'fixture@example.invalid')
        with pytest.raises(ValueError, match='^Workday password control unavailable.$'):
            account.fill_password([BrokenControl()], creating=True)
    records = json.loads(account.path.read_text()).values()
    unique = len({v['password'] for v in records}) == 2
    assert unique
