"""Enter Oracle Recruiting through the selected requisition's passwordless email gate."""
from datetime import datetime, timezone
from email.utils import parseaddr
import re
from time import monotonic
from urllib.parse import urlsplit

from playwright.sync_api import Error, TimeoutError

from .generic_fields import extract_fields, submit_button
from .verification_inbox import headers, mail_parts


JOB = re.compile(r'/hcmUI/CandidateExperience/[\w-]+/sites/(jobsearch|CX(?:_\d+)?)/job/(\d+)/?', re.ASCII)
TOKEN_PATH = '/hcmRestApi/resources/latest/recruitingCEVerificationTokens'
EMAIL = 'input[type=email][id^="primary-email-"]:visible'
CODE = 'input[autocomplete=one-time-code]:visible'
PINS = 'input.pin-code-input__input[id^="pin-code-"]:visible'
VERIFY = 'button.apply-flow-dialog__button--primary:visible'
NEXT = 'button.apply-flow-pagination__button[aria-label="Next"]:visible'
CAREERS = 'eeho.fa.us2.oraclecloud.com'
_pending_pin = {}


def requisition(posting):
    link = urlsplit(posting.apply_url)
    if (posting.ats != 'oracle' or link.scheme != 'https' or link.netloc != posting.host
            or not re.fullmatch(r'[a-z0-9-]+\.fa\.[a-z0-9-]+\.oraclecloud\.com', posting.host)
            or link.query or link.fragment):
        return None
    match = JOB.fullmatch(link.path)
    if match and match[1] == 'jobsearch' and posting.host != CAREERS:
        return None
    return match


def allowed_write(request, posting, email):
    job = requisition(posting)
    if (not job or request.method != 'POST' or request.url != 'https://' + posting.host + TOKEN_PATH
            or request.is_navigation_request() or request.frame.parent_frame is not None
            or request.frame.url.rstrip('/') != posting.apply_url.rstrip('/') + '/apply/email'
            or request.headers.get('content-type', '').split(';')[0] != 'application/vnd.oracle.adf.resourceitem+json'):
        return False
    try:
        data = request.post_data_json
    except (Error, TypeError, ValueError):
        return False
    if isinstance(data, dict) and set(data) == {'ShortCode', 'ChallengeFlag', 'Email'}:
        pin = _pending_pin.get(getattr(request.frame, 'page', None))
        if (posting.host != CAREERS or not pin or data['ShortCode'] != pin or data['Email'] != email
                or not isinstance(data['ChallengeFlag'], bool)):
            return False
        _pending_pin.pop(request.frame.page)
        return True
    site = 'CX_45001' if job[1] == 'jobsearch' else job[1]
    return bool(email and data == {
        'Email': email, 'Mode': 'JOB_APPLY', 'RequisitionNumber': job[2], 'SiteNumber': site,
    })


def oracle_code(payload):
    sender, subject = headers(payload)
    address = parseaddr(sender)[1].casefold()
    if address != 'noreply@oracle.com' or subject.strip().casefold() != 'your oracle identity verification':
        return None
    text = ' '.join(part for part, _ in mail_parts(payload, separator=' '))
    codes = set(re.findall(r'\bcode(?:\s+is)?[\s:.-]+(\d{6})\b', text, re.I | re.ASCII))
    return codes.pop() if len(codes) == 1 else None


def rejected(flow, response, operation):
    flow.challenge()
    if response.status in (400, 429):
        try:
            flow.page.get_by_text(re.compile('Too Many Attempts', re.I)).first.wait_for(timeout=2000)
        except TimeoutError:
            pass
        else:
            delay = re.search(r'Try again in (\d{1,3}) minutes?\b', flow.page.locator('body').inner_text(), re.I)
            wait = f'Wait {delay[1]} minutes' if delay else 'Wait for the employer’s limit to reset'
            flow.stop('Oracle has paused email verification after too many attempts. ' + wait + ' before trying again.')
    flow.stop(f'Oracle rejected the email verification {operation} (HTTP {response.status}). '
              'The application form has not opened. Try again later in the employer portal.')


def authenticate(flow, started):
    page = flow.page
    url = flow.posting.apply_url.rstrip('/') + '/apply/email'
    verify = page.locator(VERIFY).filter(has_text=re.compile(r'^\s*verify\s*$', re.I))

    def ready():
        return (page.url.rstrip('/') == url and page.locator(PINS).count() == 6 and verify.count() == 1
                and page.get_by_text('Confirm Your Identity', exact=True).is_visible())

    if flow.posting.host != CAREERS or not flow.inbox or not ready():
        flow.stop('Oracle needs an email verification code. Continue in the employer portal.')
    code, reason = flow.inbox.wait(
        started, 'from:noreply@oracle.com subject:"Your Oracle Identity Verification"',
        oracle_code, None, None, {'tenant_host': CAREERS},
        lambda value: value if re.fullmatch(r'[0-9]{6}', value) else None, 300, prompt='code')
    if not code:
        flow.stop(reason)
    flow.challenge()
    if not ready():
        flow.stop('Oracle changed the verification page. Check the open application.')
    try:
        for i, digit in enumerate(code, 1):
            page.locator(f'input#pin-code-{i}:visible').fill(digit)
        flow.challenge()
        if not ready():
            flow.stop('Oracle changed the verification page. Check the open application.')
        # The identity check uses the lookup endpoint again, with a distinct body.
        # Bind its single permitted write to this page and this fresh code.
        _pending_pin[page] = code
        with page.expect_response(lambda r: r.url == 'https://' + flow.posting.host + TOKEN_PATH
                                  and r.request.method == 'POST', timeout=15000) as result:
            verify.click(timeout=5000)
        if not result.value.ok:
            rejected(flow, result.value, 'code')
    except Error:
        flow.stop('Oracle did not accept the email verification code.')
    finally:
        _pending_pin.pop(page, None)


def enter(flow):
    page = flow.page
    job = flow.posting.apply_url.rstrip('/')
    if not requisition(flow.posting) or page.url.rstrip('/') != job:
        flow.stop('Oracle redirected away from this job. Check the original posting.')
    flow.challenge()
    page.goto(job + '/apply/email', wait_until='domcontentloaded', timeout=30000)
    try:
        page.locator(EMAIL).wait_for(timeout=20000)
    except TimeoutError:
        flow.challenge()
        flow.stop('Oracle did not show its email sign-in step for this posting.')
    flow.challenge()
    if page.url.rstrip('/') != job + '/apply/email':
        flow.stop('Oracle changed the employer or job before sign-in.')
    email = flow.profile.get('email')
    if not email or flow.account.email != email:
        flow.stop('Check the email address for this Oracle candidate account.')
    decline = page.locator('button.cookie-consent__button.decline:visible').filter(
        has_text=re.compile(r'^\s*decline\s*$', re.I))
    if decline.count() == 1:
        decline.click()
    terms = page.locator('#legal-disclaimer-checkbox')
    if terms.count():
        if (not flow.cfg.confirm_policy_reading
                or flow.profile.get('answer_preferences', {}).get('agree_acknowledgements') is False
                or terms.count() != 1
                or page.locator('label[for=legal-disclaimer-checkbox]').filter(
                    has_text=re.compile(r'^\s*I agree with the terms and conditions\s*$', re.I)).count() != 1):
            flow.stop('Review the terms and conditions on the Oracle sign-in page.')
        # Clicking the label can open a terms link instead of toggling the checkbox.
        if not terms.is_checked():
            terms.press('Space')
        if not terms.is_checked():
            flow.stop('Oracle needs you to confirm the terms and conditions.')
    page.locator(EMAIL).fill(email)
    button = page.locator(NEXT).filter(has_text=re.compile(r'^\s*Next\s*$', re.I))
    if button.count() != 1:
        flow.stop('Oracle did not show the expected Next button for email sign-in.')
    flow.challenge()
    started = datetime.now(timezone.utc)
    try:
        with page.expect_response(lambda r: r.url == 'https://' + flow.posting.host + TOKEN_PATH
                                  and r.request.method == 'POST', timeout=20000) as result:
            button.click(timeout=10000)
    except TimeoutError:
        flow.challenge()
        flow.stop('Oracle did not respond to the email verification request.')
    if not result.value.ok:
        rejected(flow, result.value, 'request')
    return started


def run(flow):
    page = flow.page
    started = enter(flow)
    base = flow.posting.apply_url.rstrip('/') + '/apply/'
    checked = False
    seen = set()
    deadline = monotonic() + 20
    while monotonic() < deadline:
        try:
            flow.challenge()
            url = page.url
            step = url.removeprefix(base).rstrip('/')
            if not re.fullmatch(r'[\w-]+(?:/\d+)?', step, re.ASCII):
                flow.stop('Oracle changed the employer or job after sign-in.')
            needs_code = page.locator(PINS).count() == 6 or page.locator(CODE).count()
            at_email = step == 'email'
            frame = page.main_frame
            final = not needs_code and not at_email and submit_button(frame)
        except Error as exc:
            # The lookup response can cause a full navigation during inspection.
            # Retry reads only, never an email request or wizard action.
            if 'Execution context was destroyed' not in str(exc):
                raise
            page.wait_for_load_state('domcontentloaded', timeout=10000)
            continue
        if page.url != url:
            continue
        if needs_code:
            if not checked:
                authenticate(flow, started)
                checked = True
                deadline = monotonic() + 20
        elif not at_email:
            if extract_fields(frame):
                return flow.handoff_walk()
            if step == 'section/1' and flow.posting.host == CAREERS:
                # The pager mounts before the candidate fields. Wait for the
                # address to hydrate before trusting either schema or values.
                if final:
                    flow.stop('Check the final action on the Oracle contact page.')
            elif final:
                flow.fill(frame, 'Oracle application')
                return flow.finish(frame)
            button = page.locator(NEXT).filter(has_text=re.compile(r'^\s*Next\s*$', re.I))
            if step not in seen and button.count() == 1 and not re.search('submit|review|final', step, re.I):
                seen.add(step)
                if flow.posting.host == CAREERS and step == 'section/1':
                    from .oracle_contact import contact
                    contact(flow)
                else:
                    flow.fill(frame, f'Oracle application step {len(seen)}')
                flow.challenge()
                if page.url == url and not submit_button(frame) and button.count() == 1:
                    button.click(timeout=10000)
                    deadline = monotonic() + 20
        page.wait_for_timeout(250)
    flow.stop('Oracle did not open the next application page. Check the employer portal.')
