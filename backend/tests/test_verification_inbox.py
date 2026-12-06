from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.parse import parse_qs, urlsplit

import pytest

from career_agent import deck_browser, verification_inbox
from career_agent.ats_drafting import Answer, Draft, coverage
from career_agent.ats_schema import ApplicationForm, FormField
from career_agent.verification_inbox import VerificationInbox

CODE = 'ABCD1234'
SENDER = 'Greenhouse <no-reply@mailer.us.greenhouse-mail.io>'
SUBJECT = 'Security code for your application to Example Studio'
TEXT = f'Security code field on your application: {CODE}'


@contextmanager
def greenhouse_wizard(fake, match):
    entered = []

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
            fake.add('no-reply@greenhouse-mail.io.example.org', SUBJECT, TEXT)
            fake.add(SENDER, SUBJECT + ' Other Employer', TEXT)
            fake.add(SENDER, SUBJECT, TEXT, received=datetime.now(timezone.utc) - timedelta(minutes=1))
            if match:
                fake.add(SENDER, SUBJECT, TEXT)
            self.reply('<form method="post"><p>Enter the security code sent to your email.</p><div><label>Security code</label>'
                       + '<input name="digit" maxlength="1">' * 8 + '</div><button>Submit</button></form>')

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}/example/jobs/1', entered
        finally:
            server.shutdown()
            thread.join()


@pytest.mark.parametrize('match', [True, False])
@pytest.mark.timeout(30)
def test_greenhouse_uses_only_matching_fresh_code(tmp_path, monkeypatch, fake_gmail, match):
    monkeypatch.setattr(verification_inbox, 'MAIL_TIMEOUT', 1)
    monkeypatch.delenv('CAREER_SECURITY_CODE_FILE', raising=False)
    monkeypatch.setenv('CAREER_BROWSER_PROFILE', '0')
    monkeypatch.setattr(deck_browser, 'submit_enabled', lambda: True)
    with greenhouse_wizard(fake_gmail, match) as (url, entered):
        field = FormField(id='first', name='first', label='First name', type='text', required=True, raw_type='text')
        form = ApplicationForm(ats='greenhouse', board='example', job_id='1', title='Fixture',
                               apply_url=url, source_url=url, fields=[field])
        draft = Draft(answers={'first': Answer(value='Fixture')}, **coverage([field], {'first'}))
        result = deck_browser.fill_approved(form, draft, {}, {}, 'Example Studio',
                                            tmp_path / 'greenhouse.png', authorized=True, data_dir=tmp_path)
        assert fake_gmail.queries
        assert entered == ([True] if match else []), result['reason']
        assert result['status'] == ('submitted' if match else 'verification_pending'), result['reason']
        if not match:
            assert 'No matching verification email' in result['reason']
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
