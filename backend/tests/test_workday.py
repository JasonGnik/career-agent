import hashlib
import json
import time
from pathlib import Path
from urllib.parse import urljoin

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


@pytest.mark.parametrize('company, label, expected', [
    ('Example', 'Have you previously worked for this organization? If Yes, please answer the questions below.', 'no'),
    ('Example', 'Have you ever been employed by Example?', 'no'),
    ('Example', 'Have you previously been employed by Northwind Inc.?', 'yes'),
    ('Northwind', 'Have you previously worked for us?', 'yes'),
    ('Example', 'Have you previously been employed by Example or any of its subsidiaries or affiliates?', None),
    ('Example', 'Are you a current contractor or were you previously employed at Parent Labs?', 'no'),
    ('Example', 'Are you currently or have you previously been employed by Northwind or its subsidiaries?', 'yes'),
    ('Example', 'Have you ever worked as a contractor for this company?', 'no'),
    ('Example', 'Have you worked for any of our affiliates?', None),
    ('Example', 'Are you currently or previously employed by this organization?', 'no'),
    ('Example', 'If yes, what was your former employee ID?', None),
])
def test_workday_prior_employment_from_saved_history(company, label, expected):
    from career_agent.ats_drafting import Answer
    from career_agent.ats_schema import FormField, Option
    from career_agent.deck_answers import ApplyProfile
    from career_agent.workday_fields import field_answer

    field = FormField(id='employment-question', name='employment-question', label=label,
                      raw_type='text' if ' ID' in label else 'select',
                      type='single_select' if ' ID' not in label else 'text', required=True,
                      options=[Option(label='Yes', value='yes'), Option(label='No', value='no')])
    facts = [dict(key='experience.northwind.company', value='Northwind', quote='Northwind')]
    answer = field_answer(field, Answer(), 'Application Questions 1', {'_employer': company},
                          ApplyProfile(), facts)
    assert answer.value == expected
    if expected != 'no':
        assert answer.needs_review


@pytest.mark.parametrize('posting,expected', [
    ({}, '100000'),
    ({'salary': '$100,000 - $125,000'}, '112500'),
    ({'salary': '$65,000 - $85,000'}, '77500'),
    ({'salary': '$55,000 - $65,000'}, None),
])
def test_workday_salary_uses_shared_policy_after_approval(store, posting, expected):
    from career_agent.ats_schema import ApplicationForm, FormField
    from career_agent.deck_answers import ApplyProfile, draft_answers

    field = FormField(id='salary', name='salary', label='What is your desired salary for this role?',
                      raw_type='text', type='text', required=True)
    form = ApplicationForm(ats='workday', board='test', job_id='1', title='Role', apply_url='', source_url='',
                           fields=[field])
    cfg = ApplyProfile(salary_floor=70000, salary_estimate_low=80000, salary_estimate_high=120000)
    answers, _ = draft_answers(store, SCOPE, form, {'company': 'Example', **posting}, {}, {}, cfg, authorized=True)
    assert answers['salary'].value == expected
    assert answers['salary'].needs_review == (expected is None)


def test_workday_matches_resume_degree_when_standard_answer_has_no_option():
    from career_agent.ats_drafting import Answer
    from career_agent.ats_schema import FormField, Option
    from career_agent.deck_answers import ApplyProfile
    from career_agent.workday_fields import field_answer

    field = FormField(id='degree', name='formField-degree', label='Degree', raw_type='prompt',
                      type='single_select', required=True,
                      options=[Option(label="Bachelor's", value='bachelors'), Option(label='MA', value='masters')])
    facts = [dict(key='education.example.degree', value='Bachelor of Science in Example Studies')]
    blank = Answer(source='standard answer', reason='Needs your answer: no unique matching option.')
    answer = field_answer(field, blank, 'My Experience', {}, ApplyProfile(), facts)
    assert answer.value == 'bachelors'
    assert not answer.needs_review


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


@pytest.mark.parametrize('recover', [True, False])
def test_workday_public_posting_retries_timeout_and_http_500(store, monkeypatch, recover):
    delays = []
    calls = []
    monkeypatch.setattr(apply_deck, 'sleep', delays.append)

    def handle(req):
        calls.append(req.url.path)
        if len(calls) == 1:
            raise httpx.ReadTimeout('fixture timeout')
        return workday_offline.posting_response(req) if recover and len(calls) == 3 else httpx.Response(500)

    card = prepare(store, offline=False, transport=httpx.MockTransport(handle))
    assert calls == [API] * 3
    assert len(delays) == 2 and 0 < delays[0] < delays[1]
    assert card['status'] == ('ready' if recover else 'needs_manual')
    if not recover:
        assert 'HTTP 500' in card['reason'] and '2 retries' in card['reason']


@pytest.mark.parametrize('mode, saved_status, auth_posts, events', [
    ('saved', 'signed_in', ['login'], []),
    ('saved', 'registration_pending', ['login'], ['account_created']),
    ('new', None, ['register'], ['account_created']),
    ('email', None, ['register', 'login'], ['account_created', 'needs_email_verification', 'email_verified']),
    ('before_login', 'signed_in', ['login'], ['needs_captcha', 'captcha_cleared']),
    ('captcha', 'signed_in', ['login'], ['needs_captcha', 'captcha_cleared']),
])
def test_workday_authentication_from_saved_pages(store, monkeypatch, mode, saved_status, auth_posts, events):
    from playwright.sync_api import sync_playwright

    from career_agent import deck_workday
    from career_agent.ats_schema import ApplicationForm
    from career_agent.workday_guard import WorkdayGuard

    monkeypatch.setattr(deck_workday, 'EMAIL_RETRY_MS', 500)
    account = WorkdayAccount(store.app_path.parent, HOST, 'fixture@example.invalid')
    if saved_status:
        account.fill_password([], creating=True)
        account.mark(saved_status)
    form = ApplicationForm.model_validate(
        prepare(store, offline=False, transport=httpx.MockTransport(workday_offline.posting_response))['form'])
    fixture = Path(__file__).parent / 'fixtures/workday/auth.html'
    observed = []
    with local_wizard(mode, html=fixture.read_text()) as (url, requests), sync_playwright() as pw:
        browser = pw.chromium.launch()
        context = browser.new_context()
        page = context.new_page()
        guard = WorkdayGuard(context, page, form.model_copy(update={'apply_url': url}))

        def event(note):
            observed.append(note)
            if note == 'needs_email_verification':
                assert account.status() == 'needs_email_verification'
                assert page.get_by_role('heading', name='Verify your email').is_visible()
                page.evaluate('window.fixtureVerifyEmail()')
            if note == 'needs_captcha':
                assert page.get_by_role('heading', name='Security Check').is_visible()
                page.get_by_role('button', name='Complete test challenge').click()

        page.goto(url)
        deck_workday.open_wizard(page, guard, account, event)
        assert page.get_by_role('heading', name='My Information').is_visible()
        assert context.pages == [page]
        assert observed == events
        assert [path.rsplit('/', 1)[-1] for method, path in requests if method == 'POST'] == auth_posts
        assert sum(path == workday_offline.JOB_PATH for _, path in requests) == 1
        assert account.status() == 'signed_in'
        browser.close()


def test_workday_public_employer_registers_once_and_reuses_credentials(store, monkeypatch):
    from playwright.sync_api import Route, sync_playwright

    from career_agent import deck_workday
    from career_agent.ats_schema import ApplicationForm
    from career_agent.workday_guard import WorkdayGuard

    form = ApplicationForm.model_validate(
        prepare(store, offline=False, transport=httpx.MockTransport(workday_offline.posting_response))['form'])
    fixture = Path(__file__).parent / 'fixtures/workday/auth.html'
    html = fixture.read_text().replace('MODE', '"new"')
    posts = []
    credentials = set()

    def employer(route):
        if route.request.method == 'POST':
            posts.append(route.request.url)
            credentials.add(hashlib.sha256(route.request.post_data_buffer).digest())
            route.fulfill(json={})
        else:
            route.fulfill(content_type='text/html', body=html)

    monkeypatch.setattr(Route, 'continue_', Route.fallback)
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        for _ in range(2):
            account = WorkdayAccount(store.app_path.parent, HOST, 'fixture@example.invalid')
            context = browser.new_context(offline=True)
            context.route('**/*', employer)
            page = context.new_page()
            guard = WorkdayGuard(context, page, form, allow_finalize=False)
            page.goto(form.apply_url)
            deck_workday.open_wizard(page, guard, account, lambda note: None)
            assert page.get_by_role('heading', name='My Information').is_visible()
            assert account.status() == 'signed_in'
            context.close()
        browser.close()
    assert posts == [urljoin(URL, '/en-US/Careers/' + action) for action in ('register', 'login')]
    assert len(credentials) == 1


def test_workday_untrusted_posting_cannot_register(store):
    from playwright.sync_api import sync_playwright

    from career_agent import deck_workday
    from career_agent.ats_schema import ApplicationForm
    from career_agent.workday_guard import WorkdayGuard

    account = WorkdayAccount(store.app_path.parent, HOST, 'fixture@example.invalid')
    form = ApplicationForm.model_validate(
        prepare(store, offline=False, transport=httpx.MockTransport(workday_offline.posting_response))['form'])
    fixture = Path(__file__).parent / 'fixtures/workday/auth.html'
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        for url in (URL.replace('https:', 'http:'), URL.replace(HOST, HOST + '.example.org'),
                    URL.replace('example.', 'different.')):
            context = browser.new_context(offline=True)
            page = context.new_page()
            guard = WorkdayGuard(context, page, form.model_copy(update={'apply_url': url}))
            guard.auth_action = 'register'
            assert not guard.auth_post(guard.origin._replace(path='/en-US/Careers/register'))
            page.route(url, lambda route: route.fulfill(content_type='text/html',
                                                       body=fixture.read_text().replace('MODE', '"new"')))
            page.goto(url)
            with pytest.raises(ValueError, match='sign in on the employer site'):
                deck_workday.open_wizard(page, guard, account, lambda note: None)
            assert account.status() is None
            context.close()
        browser.close()


def wait_for_card(store, statuses):
    deadline = time.monotonic() + 55
    while time.monotonic() < deadline:
        card = store.get(SCOPE, 'apply_card', 'finder-2')
        if card['status'] in statuses or card['status'] == 'needs_manual':
            return card
        time.sleep(.1)
    pytest.fail(f"Timed out waiting for {statuses}, last status {card['status']}")


@pytest.mark.parametrize('mode', ['draft_redirect', 'retry_save', 'review_unconfirmed', 'choices', 'disabled_submit'])
@pytest.mark.timeout(90)
def test_workday_yes_saves_draft_and_stops_at_review(store, monkeypatch, mode):
    monkeypatch.delenv('CAREER_ALLOW_SUBMIT', raising=False)
    monkeypatch.setenv('CAREER_WORKDAY_DRAFT_ONLY', '1')
    pdf = store.app_path.parent / 'candidate.pdf'
    pdf.write_bytes(letter_pdf('Fixture resume'))
    configure(store, resume_pdf=str(pdf), email='casey@example.com', use_example_answers=False,
              previous_employers=['Northern Studio'],
              standard_answers=[dict(match=['how did you hear about us'], answer='Career Fair')])
    account = WorkdayAccount(store.app_path.parent, HOST, 'casey@example.com')
    account.fill_password([], creating=True)
    account.mark('signed_in')

    from career_agent import deck_workday

    monkeypatch.setattr(deck_workday, 'RETRY_DELAYS', (0, 0))
    monkeypatch.setattr(deck_workday, 'DRAFT_AUTH_PACING_MS', 0)
    monkeypatch.setattr(deck_workday, 'DRAFT_STEP_PACING_MS', 0)
    monkeypatch.setattr(deck_workday, 'STEP_ADVANCE_TIMEOUT_MS', 4000)
    with local_wizard(mode) as (url, requests):
        def employer(store, scope, card, form, shot, event, await_answer):
            return deck_workday.fill_workday(store, scope, card, form.model_copy(update={'apply_url': url}),
                                             shot, event, await_answer)

        monkeypatch.setattr(apply_deck, 'fill_workday', employer)
        ready = prepare(store, offline=False, transport=httpx.MockTransport(workday_offline.posting_response))
        client = TestClient(create_app(store.app_path.parent))
        deck = client.get('/apply-deck').json()
        assert deck['workday_draft_only'] and not deck['submit_enabled']
        assert client.post('/apply-deck/2/decision', json=dict(action='accept', version=ready['version'])).status_code == 200
        assert tick(store, keep_tabs=True)[0]
        result = wait_for_card(store, ['dry_run_filled'])
        assert result['readback'][-1]['id'] == 'workday-review'
        assert 'Submit clicks 0' in result['readback'][-1]['value']
        assert result['screenshot']
        assert not result['submit_clicked']
        assert ('POST', '/en-US/Careers/login') in requests
        assert not any(path.endswith(('/register', '/finalize')) for _, path in requests)
        assert not store.get(SCOPE, 'application', 'finder-2').get('submitted_at')
        if mode == 'disabled_submit':
            assert result['status'] == 'needs_manual'
            assert result['reason'] == 'Workday Submit is unavailable.'
            return
        assert result['status'] == 'dry_run_filled', result['reason']
        assert result['reason'] == 'Reached Workday Review with submission disabled.'
        if mode == 'choices':
            digest = hashlib.sha256(pdf.read_bytes()).hexdigest()
            assert ('file_sha256', digest) in requests
            expected = {
                'Given Name': 'Example', 'Email': 'casey@example.com',
                'Resume/CV': f'candidate-{digest[:16]}.pdf',
                'Previously employed here?': 'No', 'How Did You Hear About Us?': 'Career Fair',
                'Veteran status': 'I do not wish to answer', 'Disability status': 'I do not want to answer',
            }
            filled = {r['label']: r['value'] for r in result['readback'] if r['status'] == 'filled'}
            assert filled == expected
            assert all(value in result['readback'][-1]['value'] for value in expected.values())
        elif mode == 'draft_redirect':
            assert ('GET', '/en-US/Careers/userHome') in requests
        elif mode == 'retry_save':
            assert requests.count(('GET', workday_offline.JOB_PATH)) == 2
            assert requests.count(('POST', '/wday/cxs/example/jobapplication/fictional/workexperiences')) == 2
            assert result['workday_draft_id'] == 'fictional'
        else:
            assert ('POST', '/wday/cxs/example/jobapplication/fictional/workexperiences') in requests
        if mode != 'choices':
            assert requests.count(('POST', '/wday/cxs/example/jobpostings/fictional/jobapplications')) == 1


@pytest.mark.parametrize('mode', ['gmail_verification', 'email_redirect', 'account_exists', 'not_allowlisted'])
@pytest.mark.timeout(75)
def test_workday_draft_yes_with_no_saved_account(store, monkeypatch, mode, request):
    from career_agent import deck_workday

    monkeypatch.delenv('CAREER_ALLOW_SUBMIT', raising=False)
    monkeypatch.setenv('CAREER_WORKDAY_DRAFT_ONLY', '1')
    monkeypatch.setenv('CAREER_WORKDAY_CREATE_HOSTS', HOST if mode != 'not_allowlisted' else HOST + '.example.org')
    monkeypatch.setattr(deck_workday, 'DRAFT_AUTH_PACING_MS', 0)
    monkeypatch.setattr(deck_workday, 'DRAFT_STEP_PACING_MS', 0)
    pdf = store.app_path.parent / 'candidate.pdf'
    pdf.write_bytes(letter_pdf('Fixture resume'))
    configure(store, resume_pdf=str(pdf))
    with local_wizard(mode) as (url, requests):
        if mode in ('gmail_verification', 'email_redirect'):
            inbox = request.getfixturevalue('fake_gmail')
            original = deck_workday.VerificationInbox.workday

            def workday(self, origin, requested_at, **kwargs):
                inbox.add('Workday <no-reply@myworkday.com>', 'Verify your account',
                          f'<a href="{urljoin(url, "/en-US/Careers/verifyEmail?ticket=fixture")}">Verify</a>',
                          mime='text/html')
                return original(self, origin, requested_at, **kwargs)

            monkeypatch.setattr(deck_workday.VerificationInbox, 'workday', workday)

        def employer(store, scope, card, form, shot, event, await_answer):
            return deck_workday.fill_workday(store, scope, card, form.model_copy(update={'apply_url': url}),
                                             shot, event, await_answer)

        monkeypatch.setattr(apply_deck, 'fill_workday', employer)
        ready = prepare(store, offline=False, transport=httpx.MockTransport(workday_offline.posting_response))
        client = TestClient(create_app(store.app_path.parent))
        assert client.post('/apply-deck/2/decision', json=dict(action='accept', version=ready['version'])).status_code == 200
        result = apply_deck.execute_deck(store, store.claim())
        account = WorkdayAccount(store.app_path.parent, HOST, 'candidate@example.invalid')
        assert not result['submit_clicked']
        assert result['workday_guard']['finalize_sent'] == 0
        if mode == 'not_allowlisted':
            assert result['status'] == 'needs_manual' and 'creation is disabled' in result['reason']
            assert not [entry for entry in requests if entry[0] == 'POST']
            assert account.status() is None
            return
        assert result['status'] == 'dry_run_filled', result['reason']
        assert result['readback'][-1]['id'] == 'workday-review'
        assert 'Submit clicks 0' in result['readback'][-1]['value']
        assert account.status() == 'signed_in'
        assert [path.rsplit('/', 1)[-1] for method, path in requests if method == 'POST'
                and path.endswith(('/register', '/login', '/finalize'))] == ['register', 'login']
        if mode in ('gmail_verification', 'email_redirect'):
            assert inbox.queries and ('GET', '/en-US/Careers/verifyEmail?ticket=fixture') in requests
        if mode == 'email_redirect':
            assert ('GET', '/en-US/Careers/login/pending') not in requests
            assert ('GET', '/Careers/login/ok') in requests
        assert not store.get(SCOPE, 'application', 'finder-2').get('submitted_at')


@pytest.mark.parametrize('mode, expected', [('normal','submitted'), ('unknown','submitted'),
    ('unconfirmed','verification_pending'), ('verification','submitted'), ('occupied','submitted'),
    ('conditional','submitted'), ('early_question','submitted'), ('upload_question','submitted'), ('lost_answer','needs_manual')])
@pytest.mark.timeout(90)
def test_workday_yes_owns_one_tab(store, monkeypatch, simulate_submit, mode, expected):
    simulate_submit()
    pdf = store.app_path.parent / 'candidate.pdf'
    pdf.write_bytes(letter_pdf('Fixture resume'))
    configure(store, resume_pdf=str(pdf))
    client = TestClient(create_app(store.app_path.parent))
    with local_wizard(mode) as (url, requests):
        def employer(store, scope, card, form, shot, event, await_answer):
            from career_agent.deck_workday import fill_workday
            return fill_workday(store, scope, card, form.model_copy(update={'apply_url':url}), shot, event,
                                await_answer)
        monkeypatch.setattr(apply_deck, 'fill_workday', employer)
        ready = prepare(store, offline=False, transport=httpx.MockTransport(workday_offline.posting_response))
        assert ready['status'] == 'ready' and ready['form']['fields'] == [] and ready['answers'] == {}
        assert not requests and not (store.app_path.parent / 'private' / 'workday-accounts.json').exists()
        assert apply_deck.deck(store, SCOPE)['cards'][0]['job']['web_fill_supported']
        body = dict(action='accept', version=ready['version'], live=True)
        assert client.post('/apply-deck/2/decision', json=body).status_code == 200
        assert client.post('/apply-deck/2/decision', json=body).status_code == 409
        assert tick(store, keep_tabs=True)[0]
        if mode == 'verification':
            waiting = wait_for_card(store, ['awaiting_verification'])
            assert waiting['status'] == 'awaiting_verification', waiting['reason']
            assert 'Workday verification email' in waiting['reason']
            account = WorkdayAccount(store.app_path.parent, HOST, 'candidate@example.invalid')
            assert account.status() == 'needs_email_verification'
            assert not any(path.endswith('/finalize') for _, path in requests)
            assert store.claim() is None
            assert httpx.get(urljoin(url, '/fixture-verify')).status_code == 204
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
        sent = mode != 'lost_answer'
        assert result['submit_clicked'] == sent
        assert sum(path.endswith('/finalize') for _,path in requests) == int(sent)
        if mode != 'occupied':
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


def test_duplicate_reconciliation_blocks_workday_preparation_before_sign_in(store, monkeypatch, simulate_submit):
    simulate_submit()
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


def test_rejected_activation_stops_after_one_sign_in(store):
    from types import SimpleNamespace
    from playwright.sync_api import sync_playwright
    from career_agent import deck_workday
    from career_agent.ats_schema import ApplicationForm
    from career_agent.workday_guard import WorkdayGuard

    account = WorkdayAccount(store.app_path.parent, HOST, 'fixture@example.invalid')
    form = ApplicationForm.model_validate(
        prepare(store, offline=False, transport=httpx.MockTransport(workday_offline.posting_response))['form'])
    fixture = Path(__file__).parent / 'fixtures/workday/auth.html'
    with local_wizard('email', html=fixture.read_text()) as (url, requests), sync_playwright() as pw:
        browser = pw.chromium.launch()
        context = browser.new_context()
        page = context.new_page()
        guard = WorkdayGuard(context, page, form.model_copy(update={'apply_url': url}), allow_finalize=False)
        link = urljoin(url, '/en-US/Careers/verifyEmail?ticket=expired')
        inbox = SimpleNamespace(workday=lambda *a, **kw: (link, ''))
        page.goto(url)
        with pytest.raises(ValueError, match='still requires email verification'):
            deck_workday.open_wizard(page, guard, account, lambda note: None, inbox=inbox)
        assert [path.rsplit('/', 1)[-1] for method, path in requests if method == 'POST'] == ['register', 'login']
        assert account.status() == 'needs_email_verification'
        browser.close()


def test_workday_account_reads_utf8(tmp_path):
    account = WorkdayAccount(tmp_path, HOST, 'rené@example.invalid')
    records = {HOST: dict(email=account.email, status='signed_in')}
    account.path.write_text(json.dumps(records, ensure_ascii=False), encoding='utf-8')
    assert account.status() == 'signed_in'


def test_unique_secrets_and_redacted_exception(tmp_path):
    digests = set()

    class BrokenControl:
        def get_attribute(self, _):
            return 'password'
        def fill(self, value):
            digests.add(hashlib.sha256(value.encode()).digest())
            raise RuntimeError(value)
    for host in (HOST, 'example2.wd5.myworkdayjobs.com'):
        account = WorkdayAccount(tmp_path, host, 'fixture@example.invalid')
        with pytest.raises(ValueError, match='^Workday password control unavailable.$'):
            account.fill_password([BrokenControl()], creating=True)
    assert len(digests) == 2


def test_captcha_pauses_same_run_and_preserves_email_step(store, monkeypatch):
    ready = prepare(store)
    apply_deck.decide(store, SCOPE, 2, action='accept', version=ready['version'])
    run = store.claim()
    snapshots = []

    def employer(store, scope, card, form, screenshot, event, await_answer):
        for note in ('needs_email_verification', 'needs_captcha', 'captcha_cleared', 'email_verified'):
            event(note, reason='Solve the CAPTCHA on display :99.' if note == 'needs_captcha' else '')
            snapshots.append(apply_deck.deck(store, scope))
        return dict(status='dry_run_filled', screenshot_captured=False)

    monkeypatch.setattr(workday_offline, 'fixture_fill', employer)
    result = apply_deck.execute_deck(store, run)
    assert result['status'] == 'dry_run_filled', result['reason']
    assert [d['cards'][0]['status'] for d in snapshots] == [
        'awaiting_verification', 'captcha_pending', 'awaiting_verification', 'filling']
    pending = snapshots[1]
    assert pending['counts'] == {'captcha_pending': 1}
    item, = pending['pipeline']
    assert item['status'] == 'captcha_pending'
    assert 'CAPTCHA' in item['reason'] and ':99' in item['reason']
    assert 'verification email' in snapshots[2]['pipeline'][0]['reason']
    assert all(d['cards'][0]['apply_run_id'] == run['id'] for d in snapshots)
    assert store.claim() is None


def test_captcha_interruption_does_not_replay(store, monkeypatch):
    ready = prepare(store)
    apply_deck.decide(store, SCOPE, 2, action='accept', version=ready['version'])

    def employer(store, scope, card, form, screenshot, event, await_answer):
        event('needs_captcha')
        store.recover()
        event('captcha_cleared')

    monkeypatch.setattr(workday_offline, 'fixture_fill', employer)
    result = apply_deck.execute_deck(store, store.claim())
    assert result['status'] == 'needs_manual'
    assert 'interrupted' in result['reason']
    assert store.claim() is None


def test_workday_never_guesses_a_single_unrelated_source():
    from playwright.sync_api import sync_playwright

    from career_agent.ats_drafting import Answer
    from career_agent.ats_schema import FormField
    from career_agent.workday_fields import choose_prompt

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.set_content("""
            <button data-career-field="source" onclick="menu.hidden=false">Select One</button>
            <div id="menu" hidden>
                <button role="option" onclick="this.hidden=true;child.hidden=false">Job Board</button>
                <button id="child" role="option" hidden onclick="document.title='selected'">Other Network</button>
            </div>
        """)
        field = FormField(id='source', name='source', label='How did you hear about us?',
                          type='single_select', raw_type='prompt', required=True)
        answer = choose_prompt(page, page.locator('[data-career-field=source]'), field,
                               lambda _: Answer(value='Job Board', needs_review=False), ['Campus Jobs'])
        assert page.title() == ''
        assert not answer.value and answer.needs_review
        browser.close()


CONFIRM_UPLOAD = """function confirmUpload(file) {
  const name=document.createElement('span');
  name.dataset.automationId='file-upload-item-name';
  name.textContent=file.files[0].name;
  file.after(name);
}"""


def test_workday_uses_card_letter_for_text_and_upload_in_offline_wizard(store, monkeypatch):
    from career_agent.profile_facts import record_answer

    letter = 'Dear Example Instruments,\n\nThis letter belongs to the prepared card.'
    (store.app_path.parent / 'letter-template.md').write_text(letter)
    record_answer(store, SCOPE, 'criteria.salary_floor', 'USD 70000')
    record_answer(store, SCOPE, 'application.salary_expectation', 'USD 95000')
    ready = prepare(store)
    upload = """<div data-automation-id="formField-coverLetterUpload">
        <label>Cover letter<input name="letter-file" type="file" onchange="confirmUpload(this)"></label></div>"""
    text = """<div data-automation-id="formField-coverLetterText">
        <label>Cover letter<textarea name="letter-text"></textarea></label></div>"""
    pay = """<div data-automation-id="formField-pay">
        <label>Amount<input type="number" placeholder="Expected annual base salary (USD)"></label></div>"""
    html = workday_offline.HTML.replace('<script>', '<script>' + CONFIRM_UPLOAD).replace("if(n>0) button(", f"if(n===1) root.insertAdjacentHTML('beforeend', {json.dumps(upload + text + pay)});\n"
                                       "  if(n>0) button(", 1)
    monkeypatch.setattr(workday_offline, 'local_wizard', lambda: local_wizard(html=html))
    accepted = apply_deck.decide(store, SCOPE, 2, action='accept', version=ready['version'])
    result = apply_deck.execute_deck(store, store.claim())
    assert accepted['letter'] == letter
    assert result['status'] == 'dry_run_filled', result['reason']
    by_id = {row['id'].split('/', 1)[1]: row for row in result['readback'] if '/' in row['id']}
    assert by_id['coverLetterUpload']['status'] == 'filled'
    assert by_id['coverLetterUpload']['value'] == 'dry-run-cover-letter.pdf'
    assert by_id['formField-coverLetterText']['value'] == letter
    assert by_id['formField-pay']['value'] == '95000'
    assert not result['submit_clicked']


def test_workday_upload_uses_the_exact_card_letter(tmp_path, store):
    from io import BytesIO

    from playwright.sync_api import sync_playwright
    from pypdf import PdfReader

    from career_agent.ats_schema import ApplicationForm
    from career_agent.deck_answers import load_profile
    from career_agent.workday_fields import fill_step

    letter = 'This letter belongs to this application only.'
    ready = prepare(store)
    card = {**ready, 'letter': letter}
    profile, _, cfg = load_profile(store, SCOPE)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.add_script_tag(content=CONFIRM_UPLOAD)
        page.set_content("""<main><section><h3>Cover letter</h3>
            <input type="file" name="cover-letter" onchange="confirmUpload(this)"></section></main>""")
        rows, gaps, _, _ = fill_step(page, ApplicationForm.model_validate(card['form']), 'My Experience',
                                     store, SCOPE, card, profile, cfg, [], tmp_path, False, originals=True,
                                     written={}, letter_path=tmp_path / 'cover-letter.pdf')
        uploaded = page.locator('input').evaluate('async e => Array.from(new Uint8Array(await e.files[0].arrayBuffer()))')
        assert PdfReader(BytesIO(bytes(uploaded))).pages[0].extract_text().strip() == letter
        assert not gaps and rows[0]['status'] == 'filled'
        assert rows[0]['sha256'] == hashlib.sha256(bytes(uploaded)).hexdigest()
        browser.close()


def test_workday_required_blank_letter_reaches_fixture_unchanged(store, monkeypatch):
    from contextlib import contextmanager

    from career_agent.letter_policy import LetterChoice, save_choice

    policy = save_choice(store, SCOPE, LetterChoice(mode='blank'))
    upload = """if(n===1) {
      root.insertAdjacentHTML('beforeend',input('coverLetter','Cover letter','file'));
      const file = root.querySelector('[data-automation-id=coverLetter]');
      file.onchange = async () => {
        const data = new FormData(); data.append('file',file.files[0]);
        if ((await write('/wday/cxs/example/attachments',data)).ok) confirmUpload(file);
      };
    }"""
    requests = []

    @contextmanager
    def wizard():
        html = workday_offline.HTML.replace("if(n>0) button(", CONFIRM_UPLOAD + upload + " if(n>0) button(", 1)
        with local_wizard(html=html) as (url, calls):
            yield url, calls
            requests.extend(calls)

    monkeypatch.setattr(workday_offline, 'local_wizard', wizard)
    ready = prepare(store)
    apply_deck.decide(store, SCOPE, 2, action='accept', version=ready['version'])
    result = apply_deck.execute_deck(store, store.claim())
    assert result['status'] == 'dry_run_filled', result['reason']
    assert not result['submit_clicked']
    assert ('file_sha256', hashlib.sha256(policy.pdf(store)).hexdigest()) in requests


def test_workday_source_scrolls_for_configured_job_board():
    from playwright.sync_api import sync_playwright

    from career_agent.ats_drafting import Answer
    from career_agent.ats_schema import FormField
    from career_agent.workday_fields import choose_prompt

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.set_content("""
            <button data-career-field="source" onclick="menu.hidden=false">Select One</button>
            <div id="menu" hidden>
                <button role="option" onclick="this.hidden=true;boards.hidden=false">Job Board</button>
                <div id="boards" hidden style="height:60px;overflow:auto"
                     onscroll="if(this.scrollTop>=40) document.getElementById('wanted').hidden=false">
                    <button role="option">Indeed Sponsored Job</button>
                    <div style="height:80px"></div>
                    <button role="option" hidden id="wanted" onclick="document.title=this.textContent">Example Jobs</button>
                </div>
            </div>
        """)
        field = FormField(id='source', name='source', label='How did you hear about us?',
                          type='single_select', raw_type='prompt', required=True)
        answer = choose_prompt(page, page.locator('[data-career-field=source]'), field,
                               lambda _: Answer(value='Job Board', needs_review=False), ['Example Jobs'])
        assert page.title() == answer.value == 'Example Jobs'
        browser.close()


def test_workday_source_uses_only_configured_flat_choices():
    from playwright.sync_api import sync_playwright

    from career_agent.ats_drafting import Answer
    from career_agent.ats_schema import FormField
    from career_agent.workday_fields import choose_prompt

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.set_content("""
            <button data-career-field="source" onclick="menu.hidden=false">Select One</button>
            <div id="menu" hidden>
                <button role="option">Select One</button>
                <button role="option" onclick="document.title=this.textContent">Indeed</button>
                <button role="option" onclick="document.title=this.textContent">LinkedIn</button>
            </div>
        """)
        field = FormField(id='source', name='source', label='How did you hear about us?',
                          type='single_select', raw_type='prompt', required=True)
        def resolve(_):
            return Answer(value='Indeed', source='source proposal', needs_review=True)
        for preferences in [[], ['Other']]:
            result = choose_prompt(page, page.locator('[data-career-field=source]'), field, resolve, preferences)
            assert result.needs_review and not page.title()
        result = choose_prompt(page, page.locator('[data-career-field=source]'), field, resolve, ['LinkedIn', 'Indeed'])
        assert page.title() == result.value == 'LinkedIn'
        assert [o.label for o in field.options] == ['Indeed', 'LinkedIn']
        page.locator('#menu').evaluate("""e=>e.insertAdjacentHTML('beforeend',
            '<button role="option">American Institute of Certified Public Accountants</button>')""")
        category = Answer(value='Other Job Board', source='standard answer', needs_review=False)
        result = choose_prompt(page, page.locator('[data-career-field=source]'), field, lambda _: category, ['Indeed'])
        assert page.title() == result.value == 'Indeed'
        assert not result.needs_review
        browser.close()


@pytest.mark.parametrize('threshold,confirmed,expected', [
    (18, True, 'y'), (21, True, None), (18, False, None), (18, 'false', None),
])
def test_workday_loaded_menu_reuses_only_a_confirmed_adult_threshold(store, threshold, confirmed, expected):
    from career_agent.ats_schema import ApplicationForm, FormField
    from career_agent.deck_answers import ApplyProfile, draft_answers

    field = FormField(id='age', name='age', label=f'Are you at least {threshold} years of age?',
                      raw_type='prompt', type='single_select', required=True, section='Application Questions 1',
                      options=[dict(value='n', label='No'), dict(value='y', label='Yes')])
    form = ApplicationForm(ats='workday', board='test', job_id='1', title='Role', apply_url='', source_url='',
                           fields=[field])
    profile = dict(answer_preferences=dict(over_18=confirmed))
    answers, _ = draft_answers(store, SCOPE, form, {'company': 'Example'}, profile, {}, ApplyProfile(), authorized=True)
    assert answers['age'].value == expected
    if expected:
        assert answers['age'].source == 'profile.age_eligibility' and not answers['age'].needs_review


def test_continuously_changing_fields_stop_review(store, tmp_path):
    from playwright.sync_api import sync_playwright
    from career_agent.ats_schema import ApplicationForm
    from career_agent.deck_answers import load_profile
    from career_agent.workday_fields import fill_step

    card = prepare(store)
    profile, _, cfg = load_profile(store, SCOPE)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.set_content("""<input name="firstName"><script>
          let i=0;
          function change() {
            document.querySelector('input').id='field'+i++;
            document.querySelector('input').setAttribute('aria-label','First name '+i);
            requestAnimationFrame(change);
          }
          change();
        </script>""")
        with pytest.raises(ValueError, match='kept changing'):
            fill_step(page, ApplicationForm.model_validate(card['form']), 'My Experience',
                      store, SCOPE, card, profile, cfg, [], tmp_path, False, originals=True, written={})
        browser.close()


def test_checkbox_vanishing_after_scan_cannot_confirm_no(store, tmp_path, monkeypatch):
    from playwright.sync_api import sync_playwright
    from career_agent import workday_fields
    from career_agent.ats_schema import ApplicationForm
    from career_agent.deck_answers import load_profile

    card = prepare(store)
    profile, _, cfg = load_profile(store, SCOPE)
    monkeypatch.setattr(workday_fields, 'field_answer',
                        lambda *a, **kw: workday_fields.standard('No', 'Reviewed', 'job_answer'))
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.set_content("""<label>Optional<input type=checkbox checked></label>
            <script>
              const box=document.querySelector('input');
              new MutationObserver(() => {
                if (!box.checked) box.remove();
              }).observe(box, {attributes:true});
            </script>""")
        rows, gaps, _, _ = workday_fields.fill_step(
            page, ApplicationForm.model_validate(card['form']), 'My Experience',
            store, SCOPE, card, profile, cfg, [], tmp_path, False, originals=True, written={})
        assert not page.locator('input').count()
        assert gaps and rows[0]['status'] == 'mismatch'
        browser.close()
