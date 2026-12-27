from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.parse import parse_qs, urlsplit

import pytest

from career_agent import apply_deck, deck_browser, verification_inbox
from career_agent.ats_drafting import Answer, Draft, coverage
from career_agent.ats_schema import ApplicationForm, FormField
from career_agent.store import Store
from career_agent.verification_inbox import VerificationInbox

CODE = 'ABCD1234'
SENDER = 'Greenhouse <no-reply@mailer.us.greenhouse-mail.io>'
SUBJECT = 'Security code for your application to Example Studio'
TEXT = f'Security code field on your application: {CODE}'


@contextmanager
def greenhouse_wizard(fake, single):
    entered = []
    attempts = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def reply(self, html):
            self.send_response(200)
            self.send_header('Content-Type', 'text/html')
            self.end_headers()
            self.wfile.write(html.encode())

        def do_GET(self):
            self.reply('<form method="post"><label>First name<input id="first" required></label><button>Submit</button></form>')

        def do_POST(self):
            data = self.rfile.read(int(self.headers.get('content-length', 0))).decode()
            if 'digit=' in data:
                entered.append(''.join(parse_qs(data)['digit']) == CODE)
                self.reply("<h1>Example Studio</h1><p>We've received your application.</p>")
                return
            attempts.append(True)
            fake.add('no-reply@greenhouse-mail.io.example.org', SUBJECT, TEXT)
            fake.add(SENDER, SUBJECT + ' Other Employer', TEXT)
            fake.add(SENDER, SUBJECT, TEXT, received=datetime.now(timezone.utc) - timedelta(minutes=1))
            self.reply('<form method="post"><p>Enter the security code sent to your email.</p><div><label>Security code</label>'
                       + ('<input autocomplete="one-time-code">' if single == 'unbound' else
                          '<input name="digit" autocomplete="one-time-code">' if single else
                          '<input name="digit" maxlength="1">' * 8) + '</div><button>Submit</button></form>')

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}/example/jobs/1', entered, attempts
        finally:
            server.shutdown()
            thread.join()


@pytest.mark.parametrize('match,single', [(True, False), (True, True), (False, False), (True, 'unbound')])
@pytest.mark.timeout(30)
def test_greenhouse_uses_only_matching_fresh_code(tmp_path, monkeypatch, fake_gmail, match, single):
    store = Store(tmp_path)
    monkeypatch.setattr(verification_inbox, 'MAIL_TIMEOUT', 3 if match else 1)
    monkeypatch.setattr(verification_inbox, 'POLL_INTERVAL', 0.1)
    monkeypatch.delenv('CAREER_SECURITY_CODE_FILE', raising=False)
    monkeypatch.setenv('CAREER_BROWSER_PROFILE', '0')
    monkeypatch.setattr(deck_browser, 'submit_enabled', lambda: match or len(fake_gmail.queries) < 2)
    with greenhouse_wizard(fake_gmail, single) as (url, entered, attempts):
        field = FormField(id='first', name='first', label='First name', type='text', required=True, raw_type='text')
        form = ApplicationForm(ats='greenhouse', board='example', job_id='1', title='Fixture',
                               apply_url=url, source_url=url, fields=[field])
        draft = Draft(answers={'first': Answer(value='Fixture')}, **coverage([field], {'first'}))
        report = apply_deck.browser_events(store, 'local', dict(apply_run_id='fixture'), form)

        def poll(note, **metrics):
            report(note, **metrics)
            if match and metrics['attempt'] == 1:
                fake_gmail.add(SENDER, SUBJECT, TEXT)

        result = deck_browser.fill_approved(form, draft, {}, {}, 'Example Studio',
                                            tmp_path / 'greenhouse.png', authorized=True, data_dir=tmp_path, event=poll)
        events = store.events('local', 'fixture')
        polls = [e for e in events if e['payload']['outcome'] != 'stopped']
        assert len(fake_gmail.queries) == len(polls) >= 2
        assert events[0]['payload']['stale'] == 1
        assert events[0]['payload']['rejected'] == 2
        assert events[-1]['payload']['outcome'] == ('matched' if match else 'stopped')
        assert CODE not in repr(events) and SENDER not in repr(events)
        assert len(attempts) == 1
        if single == 'unbound':
            assert not entered and result['status'] == 'verification_pending'
            assert result['security_code'] == 'blocked' and CODE not in repr(result)
            return
        if match:
            assert result['dispatched_at'] < result['verification_dispatched_at']
        assert entered == ([True] if match else []), result['reason']
        assert result['status'] == ('submitted' if match else 'verification_pending'), result['reason']
        if not match:
            assert 'no longer active' in result['reason']
        assert CODE not in repr(result)


@pytest.mark.parametrize('include_valid', [True, False])
def test_workday_gmail_filters_links(tmp_path, monkeypatch, fake_gmail, include_valid):
    monkeypatch.setattr(verification_inbox, 'MAIL_TIMEOUT', 0.1)
    requested_at = datetime.now(timezone.utc) - timedelta(seconds=3)
    host = 'example.wd5.myworkdayjobs.com'
    link = f'https://{host}/en-US/Careers/verifyEmail?ticket=fixture'
    fake_gmail.add('Workday <no-reply@myworkday.com>', 'Verify your account', link, received=requested_at - timedelta(seconds=1))
    fake_gmail.add('no-reply@example.org', 'Verify your account', link)
    fake_gmail.add('no-reply@myworkday.com', 'Application received', link)
    fake_gmail.add('no-reply@myworkday.com', 'Verify your account', '\n'.join([
        link.replace(host, 'other.wd5.myworkdayjobs.com'), link.replace(host, host + '.example.org'),
        link.replace(host, 'user@' + host), link.replace('/verifyEmail', '/job/submit'),
    ]))
    if include_valid:
        fake_gmail.add('Workday <no-reply@myworkday.com>', 'Verify your account', f'<a href="{link}">Verify</a>', mime='text/html')
    value, reason = VerificationInbox(tmp_path).workday(urlsplit(f'https://{host}/Careers/job/Engineer'), requested_at)
    assert (value == link and not reason) if include_valid else (value is None and 'No matching' in reason)


def test_disconnected_workday_uses_private_file_handoff(tmp_path, monkeypatch):
    import json

    host = 'example.wd5.myworkdayjobs.com'
    path = tmp_path / 'workday-link.txt'
    marker = path.with_suffix('.waiting')
    link = f'https://{host}/Careers/verifyEmail?ticket=fixture'
    requested_at = datetime.now(timezone.utc)
    path.write_text(link)  # A pre-existing reply is stale, even if its host is allowed.
    attempts = iter([link.replace(host, 'evil.example'), link])

    def handoff(_):
        assert json.loads(marker.read_text()) == {'tenant_host': host, 'requested_at': requested_at.isoformat()}
        assert marker.stat().st_mode & 0o777 == 0o600
        path.write_text(next(attempts))

    monkeypatch.setattr(verification_inbox, 'sleep', handoff)
    assert VerificationInbox(tmp_path).workday(urlsplit(link), requested_at, link_file=path) == (link, '')
    assert not marker.exists() and not path.exists()


@pytest.mark.parametrize('domain', ['greenhouse-mail.io', 'us.greenhouse-mail.io', 'mailer.eu.greenhouse-mail.io'])
@pytest.mark.parametrize('mime,body', [
    ('text/plain', TEXT),
    ('text/html', f'<p>Security code field on your application:</p><b>{CODE}</b>'),
])
@pytest.mark.parametrize('micros', [8763, 999999])
def test_whole_second_gmail_timestamp(tmp_path, fake_gmail, monkeypatch, domain, mime, body, micros):
    monkeypatch.setattr(verification_inbox, 'MAIL_TIMEOUT', .1)
    stamp = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(seconds=2)
    sender = f'Greenhouse <no-reply@{domain}>'
    fake_gmail.add(sender, SUBJECT, TEXT.replace(CODE, 'OLD12345'), received=stamp - timedelta(milliseconds=1))
    fake_gmail.add(sender, SUBJECT, TEXT.replace(CODE, 'OLD23456'), received=stamp + timedelta(milliseconds=1))
    fake_gmail.add(sender, SUBJECT, body, received=stamp, mime=mime)
    payload = fake_gmail.messages['2']['payload']
    payload['parts'] = [dict(mimeType='multipart/related', parts=payload['parts'])]
    assert VerificationInbox(tmp_path).greenhouse('Example Studio', stamp.replace(microsecond=micros)) == (CODE, '')


@pytest.mark.parametrize('sender,subject,path', [
    ('noreply@myworkdayjobs.com', 'Account activation', 'activateAccount/ticket'),
    ('no-reply@myworkday.com', 'Verify Your Email Address', 'verifyEmail?token=abc&x=y'),
    ('workday@workday.com', 'Confirm your email', 'confirm-email/abc'),
    ('no-reply@wd5.myworkday.com', 'Email verification', 'email-verification?ticket=abc'),
])
def test_workday_same_second(tmp_path, fake_gmail, monkeypatch, sender, subject, path):
    monkeypatch.setattr(verification_inbox, 'MAIL_TIMEOUT', .1)
    link = 'https://example.wd5.myworkdayjobs.com/en-US/Careers/' + path
    stamp = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(seconds=2)
    fake_gmail.add(sender, subject, f'Open {link}.', received=stamp)
    assert VerificationInbox(tmp_path).workday(urlsplit(link), stamp.replace(microsecond=8763)) == (link, '')


def test_recovers_after_transient_errors_and_delayed_indexing(tmp_path, monkeypatch, fake_gmail, caplog):
    clock = 0
    events = []

    def tick(seconds):
        nonlocal clock
        clock += seconds

    class Provider:
        def messages(self):
            if not clock:
                raise RuntimeError(CODE)
            return self

        def search(self, query, limit, *, page_token=None):
            if clock < 8:
                raise TimeoutError(CODE)
            if clock < 320:
                return {}
            if not page_token:
                return dict(nextPageToken='next', messages=[dict(id='missing')])
            return dict(messages=[dict(id='0')])

        def message(self, key):
            return fake_gmail.messages[key]

    monkeypatch.setattr(verification_inbox, 'monotonic', lambda: clock)
    monkeypatch.setattr(verification_inbox, 'sleep', tick)
    caplog.set_level('INFO')
    stamp = datetime.now(timezone.utc)
    fake_gmail.add(SENDER, SUBJECT, TEXT)
    inbox = VerificationInbox(tmp_path, tools=Provider(), active=lambda: clock < 360, event=lambda note, **data: events.append(data))
    assert inbox.greenhouse('Example Studio', stamp) == (CODE, '')
    assert clock > 300 and len(events) > 75
    assert [row['outcome'] for row in events[:3]] == ['lookup_failed', 'lookup_failed', 'waiting']
    assert events[-1]['outcome'] == 'matched' and events[-1]['errors'] == 1
    assert CODE not in caplog.text + repr(events)


@pytest.mark.parametrize('sender,site,redirect,valid', [
    ('example@otp.workday.com', 'Careers', '/en-US/Careers/job/Engineer/apply', True),
    ('other@otp.workday.com', 'Careers', '/Careers/job/Engineer/apply', False),
    ('example@otp.workday.com', 'Wrong', '/Wrong/job/Engineer/apply', False),
    ('example@otp.workday.com', 'Careers', '//unrelated.example', False),
])
def test_tenant_activation_after_retry(tmp_path, fake_gmail, monkeypatch, sender, site, redirect, valid):
    monkeypatch.setattr(verification_inbox, 'MAIL_TIMEOUT', 0.2)
    monkeypatch.setattr(verification_inbox, 'POLL_INTERVAL', 0.01)
    stamp = datetime.now(timezone.utc) - timedelta(minutes=20)
    origin = urlsplit('https://example.wd5.myworkdayjobs.com/Careers/job/Engineer')
    link = f'https://{origin.netloc}/{site}/activate/{"a" * 100}/?redirect={redirect}'
    fake_gmail.add(sender, 'Activate your account', link, received=stamp + timedelta(seconds=1))
    result, _ = VerificationInbox(tmp_path).workday(origin, stamp)
    assert result == (link if valid else None)


def test_mail_wait_allows_preparation_but_serializes_live_browser_profiles(tmp_path, monkeypatch):
    from threading import Event

    from career_agent import worker

    store = Store(tmp_path)
    waiting, release, second, prepared = Event(), Event(), Event(), Event()

    def execute(store, run):
        job_id = run['payload']['finder_id']
        if job_id == 1:
            waiting.set()
            release.wait(5)
        elif job_id == 2:
            second.set()
        else:
            prepared.set()

    monkeypatch.setattr(apply_deck, 'execute_deck', execute)
    for job_id in (1, 2, 3):
        store.put('local', 'apply_card', f'finder-{job_id}', dict(authorized_submit=job_id != 3))
        with store.db() as db:
            apply_deck.queue(db, 'local', job_id, 'prepare' if job_id == 3 else 'fill', False)
        assert worker.tick(store, keep_tabs=True)[0]
        assert waiting.wait(2)
    assert prepared.is_set() and not second.is_set()
    release.set()
    assert second.wait(2)


@pytest.mark.parametrize('mime,body', [
    ('application/json', b'{"application":{"securityCode": "ABCD1234"}}'),
    ('multipart/form-data; boundary=x', b'--x\r\nContent-Disposition: form-data; name="code"\r\n\r\nABCD1234\r\n--x--'),
    ('application/x-www-form-urlencoded', b'code=ABCD1234'),
])
def test_challenge_request_must_include_the_code(mime, body):
    from types import SimpleNamespace

    request = SimpleNamespace(headers={'content-type': mime}, post_data_buffer=body)
    assert deck_browser.carries_code(request, CODE)
    assert not deck_browser.carries_code(request, 'XXXXXXXX')


@pytest.mark.parametrize('body', [
    '<p>Security code field on your application:</p><div>ABCD1234</div>After you enter it',
    'Security code field on your application:&nbsp;<strong>ABCD1234</strong>',
    'Security code field on your\napplication: <b>ABCD</b><b>1234</b>',
    'Security code field on<br>your application:<br>ABCD1234<br>After you enter it',
])
def test_greenhouse_preserves_word_boundaries(tmp_path, monkeypatch, fake_gmail, body):
    monkeypatch.setattr(verification_inbox, 'MAIL_TIMEOUT', .2)
    since = datetime.now(timezone.utc)
    fake_gmail.add(SENDER, SUBJECT.replace('to Example', 'to\r\n Example'), body, mime='text/html')
    assert VerificationInbox(tmp_path).greenhouse('Example Studio', since) == (CODE, '')


AUTH = 'mx.google.com; dkim=pass; dmarc=pass (p=REJECT sp=REJECT dis=NONE) header.from=mailer.us.greenhouse-mail.io'


@pytest.mark.parametrize('results,expected', [
    ([AUTH], True), ([], False), ([AUTH, AUTH], False),
    ([AUTH.replace('mx.google.com', 'example.org')], False),
    ([AUTH.replace('dmarc=pass', 'dmarc=fail')], False),
    ([AUTH.replace('header.from=', 'header.from=other.')], False),
    (['mx.google.com; dkim=pass (dmarc=pass header.from=mailer.us.greenhouse-mail.io)'], False),
])
def test_verification_authentication(tmp_path, monkeypatch, fake_gmail, results, expected):
    monkeypatch.setattr(verification_inbox, 'MAIL_TIMEOUT', .2)
    stamp = datetime.now(timezone.utc) - timedelta(seconds=1)
    fake_gmail.add(SENDER, SUBJECT, TEXT)
    payload = fake_gmail.messages['0']['payload']
    payload['headers'] = [h for h in payload['headers'] if h['name'] != 'Authentication-Results']
    payload['headers'][2:2] = [dict(name='Authentication-Results', value=v) for v in results]
    value, _ = VerificationInbox(tmp_path).greenhouse('Example Studio', stamp)
    assert bool(value) == expected


def test_verification_single_use(tmp_path, monkeypatch, fake_gmail):
    monkeypatch.setattr(verification_inbox, 'MAIL_TIMEOUT', .2)
    stamp = datetime.now(timezone.utc) - timedelta(seconds=1)
    fake_gmail.add(SENDER, SUBJECT, TEXT)
    for expected in (True, False):
        value, _ = VerificationInbox(tmp_path).greenhouse('Example Studio', stamp)
        assert bool(value) == expected


def test_verification_stopped_during_poll(tmp_path, fake_gmail):
    stamp = datetime.now(timezone.utc) - timedelta(seconds=1)
    fake_gmail.add(SENDER, SUBJECT, TEXT)
    inbox = VerificationInbox(tmp_path, active=lambda: not fake_gmail.queries)
    assert inbox.greenhouse('Example Studio', stamp)[0] is None


def test_verification_authentication_without_receiving_trace(tmp_path, fake_gmail, monkeypatch):
    monkeypatch.setattr(verification_inbox, 'MAIL_TIMEOUT', .2)
    stamp = datetime.now(timezone.utc) - timedelta(seconds=1)
    fake_gmail.add(SENDER, SUBJECT, TEXT)
    payload = fake_gmail.messages['0']['payload']
    payload['headers'] = [h for h in payload['headers'] if h['name'] != 'Received']
    assert VerificationInbox(tmp_path).greenhouse('Example Studio', stamp)[0] is None


def test_concurrent_verification_claims(tmp_path, fake_gmail, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    monkeypatch.setattr(verification_inbox, 'MAIL_TIMEOUT', 1)
    stamp = datetime.now(timezone.utc) - timedelta(seconds=1)
    fake_gmail.add(SENDER, SUBJECT, TEXT)
    trace = fake_gmail.messages['0']['payload']['headers']
    trace[1]['value'] = 'from example.org\r\n by mx.google.com with ESMTPS'
    trace.insert(2, dict(name='Received-SPF', value='pass'))
    trace.insert(0, dict(name='Received', value='by internal.example with SMTP'))

    def poll(_):
        return bool(VerificationInbox(tmp_path).greenhouse('Example Studio', stamp)[0])

    with ThreadPoolExecutor(2) as pool:
        assert sum(pool.map(poll, range(2))) == 1


@pytest.mark.parametrize('prefix', ['from ', ' FROM\t', 'from\r\n '])
def test_verification_authentication_rejects_second_inbound_hop(tmp_path, fake_gmail, monkeypatch, prefix):
    monkeypatch.setattr(verification_inbox, 'MAIL_TIMEOUT', .2)
    stamp = datetime.now(timezone.utc) - timedelta(seconds=1)
    fake_gmail.add(SENDER, SUBJECT, TEXT)
    trace = fake_gmail.messages['0']['payload']['headers']
    trace.insert(0, dict(name='Received', value=prefix + 'unrelated.example by other.example with SMTP'))
    assert VerificationInbox(tmp_path).greenhouse('Example Studio', stamp)[0] is None
