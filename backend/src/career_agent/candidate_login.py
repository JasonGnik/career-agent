"""One-use authorization for a conventional, same-job candidate login form."""
from datetime import datetime, timezone
from email.utils import parseaddr
import re
from urllib.parse import parse_qsl, urlsplit
from weakref import WeakKeyDictionary

from playwright.sync_api import Error

from .verification_inbox import headers, mail_parts


_pending = WeakKeyDictionary()


def allowed_write(request, posting):
    expected = _pending.get(request.frame)
    if (not expected or request.method != 'POST' or not request.is_navigation_request()
            or request.headers.get('content-type', '').split(';')[0] != 'application/x-www-form-urlencoded'):
        return False
    if expected != (posting, request.url, parse_qsl(request.post_data or '', keep_blank_values=True)):
        return False
    del _pending[request.frame]
    return True


def verification_code(flow, started):
    host = flow.posting.host

    def extract(payload):
        sender, subject = headers(payload)
        if (parseaddr(sender)[1].lower() not in {f'noreply@{host}', f'no-reply@{host}'}
                or not re.search(r'\bverification code\b', subject, re.I)):
            return None
        body = ' '.join(text for text, _ in mail_parts(payload, separator=' '))
        codes = set(re.findall(r'\bcode(?: is)?[\s:]+([0-9]{4,12})\b', body, re.I))
        return codes.pop() if len(codes) == 1 else None

    code, reason = flow.inbox.wait(
        started, f'from:{host} subject:"verification code"', extract, None, None,
        {'tenant_host': host}, lambda value: value if re.fullmatch('[a-zA-Z0-9]{4,12}', value) else None,
        300, prompt='code')
    if not code:
        flow.stop(reason)
    return code


def authenticate(flow, frame, valid_login, started, attempted, *, entry=None):
    def expected_page():
        return frame.url.rstrip('/') == entry or valid_login(frame.url)

    form = frame.locator('form[method=post i]:visible')
    if form.count() != 1 or not expected_page():
        flow.stop('Check the candidate sign-in page for this job.')
    action = form.evaluate('f => f.action')
    if not valid_login(action):
        flow.stop('The sign-in destination changed.')
    account = flow.account
    email = form.locator('input[type=email][name=email]:visible')
    passwords = form.locator('input[type=password]:visible')
    pin = form.locator('input[autocomplete=one-time-code][name=code]:visible')
    creating = passwords.count() == 2
    if pin.count() == 1 and not passwords.count():
        label, names = 'Verify', {'code'}
    elif email.count() == 1 and passwords.count() <= 2:
        names = {'email'}
        label = 'Continue'
        if passwords.count():
            names.add('password')
            label = 'Sign In'
            if creating:
                label = 'Create Account'
                names.add('confirmPassword')
            if creating != (account.status() in (None, 'reserved')):
                switch = 'Sign In' if creating else 'Create Account'
                link = frame.get_by_role('link', name=switch, exact=True)
                target = link.evaluate('a => a.href') if link.count() == 1 else None
                if switch + ' link' in attempted or not target or not valid_login(target):
                    flow.stop('The employer sign-in page does not match the saved account.')
                attempted.add(switch + ' link')
                frame.goto(target, wait_until='domcontentloaded')
                return
    else:
        flow.stop('Check the candidate account fields for this job.')
    button = form.get_by_role('button', name=label, exact=True)
    keys = form.evaluate('f => [...new FormData(f).keys()]')
    secret_names = passwords.evaluate_all('els => els.map(e => e.name)')
    if (label in attempted or button.count() != 1 or len(keys) != len(set(keys))
            or set(secret_names) != names.intersection({'password', 'confirmPassword'})
            or set(keys) - {'csrf', '_csrf', 'csrf_token'} != names
            or button.evaluate('b => !!b.name || b.hasAttribute("formaction") || b.hasAttribute("formmethod")')):
        flow.stop('Check the candidate sign-in step before continuing.')
    attempted.add(label)
    if label == 'Verify':
        code = verification_code(flow, started)
        if not expected_page():
            flow.stop('The verification page changed.')
        try:
            pin.fill(code)
        except Error:
            flow.stop('The employer did not accept the verification code.')
    else:
        email.fill(account.email)
        if passwords.count():
            account.fill_password(passwords.all(), creating=creating)
    entries = form.evaluate('f => [...new FormData(f)]')
    if not expected_page() or [key for key, _ in entries] != keys:
        flow.stop('The sign-in form changed.')
    if creating:
        account.mark('registration_pending')
    _pending[frame] = flow.posting, action, [tuple(pair) for pair in entries]
    try:
        button.click()
        if frame in _pending:
            flow.stop('The employer did not accept this sign-in step.')
    finally:
        _pending.pop(frame, None)


def supported(posting):
    url = urlsplit(posting.apply_url)
    return (posting.ats == 'custom' and not url.query
            and re.fullmatch(r'/(?:jobs?|careers|positions)/[a-zA-Z0-9_-]+/?', url.path))


def run(flow):
    from .generic_fields import extract_fields

    page = flow.page
    job = flow.posting.apply_url.rstrip('/')
    login = {job + '/' + name for name in ('login', 'register', 'verify')}
    attempted = set()
    started = datetime.now(timezone.utc)
    for _ in range(5):
        flow.challenge()
        if page.url.rstrip('/') in (job, job + '/application') and extract_fields(page) and not page.locator(
                'input[type=password]:visible,input[autocomplete=one-time-code]:visible').count():
            if attempted and flow.account.status():
                flow.account.mark('signed_in')
            return flow.handoff_walk()
        if page.url.rstrip('/') != job and page.url not in login:
            flow.stop('The employer changed the job during sign-in.')
        authenticate(flow, page.main_frame, login.__contains__, started, attempted, entry=job)
    flow.stop('Check the remaining sign-in steps on the employer site.')
