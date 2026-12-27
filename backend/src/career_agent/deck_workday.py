"""Drive one approved Workday application on a single browser page. Authentication never enters the application readback."""
import hashlib
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeout, sync_playwright

from .letter_policy import get_policy
from .deck_answers import load_profile
from .autonomy import PolicyBlocked, require_dispatch
from .challenge import (CAPTCHA, DESKTOP_WAIT_MS, HEADLESS_CHALLENGE, INSTRUCTIONS, desktop_browser, minimize,
                        show_challenge, wait_for_clearance)
from .deck_browser import CHALLENGE_WAIT_S, dry_run_placeholder_files, submit_enabled
from .finder.profile import profile_summary
from .signin_pacing import SignInPace
from .verification_inbox import VerificationInbox, approved_workday_link
from .workday_accounts import WorkdayAccount
from .workday_display import workday_display
from .workday_dom import REVIEW_ANSWER, SCAN, STEP
from .workday_fields import fill_step, upload_filename, verify_attachment_names
from .workday_guard import RETRY_DELAYS, TRANSIENT_NETWORK, WorkdayGuard


VERIFY = r"""() => /(?:verify|confirm|activate) (?:your |the )?(?:email(?: address)?|account)\b|check (?:your )?(?:email|inbox|spam folder)|(?:verification|activation) (?:link|email)|(?:email|link) (?:has been |was )?sent to you|account (?:may )?need[s]? verification/i.test(document.body?.innerText || '')"""
class WorkdayTransientError(Exception):
    pass


PASSWORD = 'input[type=password]:visible'
EMAIL = ('input[type=email]:visible,input[data-automation-id=email]:visible,'
         '[data-automation-id=email] input:visible,input[autocomplete=username]:visible')
CLOSED = r"""() => /the page you are looking for doesn.t exist|this job is no longer available|no longer accepting applications/i
    .test(document.querySelector('main')?.innerText || document.body?.innerText || '')"""
EMAIL_RETRY_MS = 30000
DRAFT_AUTH_PACING_MS = 2200
DRAFT_STEP_PACING_MS = 1800
STEP_ADVANCE_TIMEOUT_MS = 16000


def action(page, label, automation=''):
    name = re.compile('^' + re.escape(label) + '$', re.I)
    named = page.get_by_role('button', name=name).or_(page.get_by_role('link', name=name)).filter(visible=True)
    if automation:
        # Workday covers submit buttons with a sibling click_filter overlay that intercepts pointer events.
        overlay = page.locator(f'div:has(> [data-automation-id="{automation}"]) > [data-automation-id="click_filter"]:visible')
        if overlay.count() == 1:
            return overlay
        specific = page.locator(f'[data-automation-id="{automation}"]:visible')
        if specific.count() == 1:
            return specific
    return named


AUTH_STATE = f"""() => {{
    if (({CAPTCHA})()) return 'captcha';
    if (({STEP})()) return 'wizard';
    const visible=e=>!!e.getClientRects().length;
    const passwords=[...document.querySelectorAll('input[type=password]')].filter(visible).length;
    if (passwords > 1 && /account.{{0,70}}(?:already exists|already registered)|email.{{0,70}}(?:already in use|already registered|already associated)|existing account.{{0,70}}email/i
        .test(document.body?.innerText || '')) return 'exists';
    if (({VERIFY})()) return 'verify';
    if (({CLOSED})()) return 'closed';
    const buttons=[...document.querySelectorAll('button,a,[role=button]')].filter(visible);
    const has=pattern=>buttons.some(b=>pattern.test((b.innerText || b.getAttribute('aria-label') || '').trim()));
    if (has(/^continue application$/i)) return 'resume';
    if (passwords) return passwords > 1 ? 'create' : 'login';
    if (has(/^sign in with email$/i)) return 'email';
    if (has(/^apply manually$/i)) return 'manual';
    if (has(/^apply$/i)) return 'posting';
    return '';
}}"""


def auth_state(page, *, after='', timeout=18000):
    return page.wait_for_function(
        f"""prev => {{const state=({AUTH_STATE})();return state !== prev && state}}""",
        arg=after, timeout=timeout).json_value()


def wait_for_captcha(page, event):
    if page.evaluate(CAPTCHA):
        wait_for_clearance(page, event('needs_captcha') or DESKTOP_WAIT_MS,
                           event=event if desktop_browser() else None)
        event('captcha_cleared')


def send_credentials(page, guard, account, creating):
    email = page.locator(EMAIL)
    email.fill(account.email)
    email.press('Tab')
    account.fill_password(page.locator(PASSWORD).all(), creating=creating)
    if creating:
        terms = page.locator('input[data-automation-id=createAccountCheckbox], '
                             '[data-automation-id=createAccountCheckbox] input[type=checkbox]').or_(
            page.get_by_role('checkbox', name=re.compile(r'terms|privacy (?:policy|notice)', re.I))
            .and_(page.locator('[required],[aria-required=true]')))
        for checkbox in terms.filter(visible=True).all():
            checkbox.check()
    label, automation = ('Create Account','createAccountSubmitButton') if creating else ('Sign In','signInSubmitButton')
    guard.auth_sent = False
    guard.registration_conflict = False
    guard.auth_action = 'register' if creating else 'login'
    guard.reserve_registration = (lambda: account.mark('registration_pending')) if creating else None
    button = action(page, label, automation)
    for _ in range(3):
        button.click()
        for _ in range(16):
            if guard.auth_sent or page.evaluate(CAPTCHA):
                return
            page.wait_for_timeout(500)


def authenticate(page, guard, account, event, *, draft_only=False, inbox=None):
    verifying = False
    activation_attempted = False
    login_url = None
    state = auth_state(page)
    create_hosts = {host.strip().casefold() for host in os.getenv('CAREER_WORKDAY_CREATE_HOSTS', '').split(',')}
    if os.getenv('CAREER_DESKTOP') == '1' and 'CAREER_WORKDAY_CREATE_HOSTS' not in os.environ:
        create_hosts.add(account.host)
    while state not in ('wizard', 'resume'):
        if draft_only:
            page.wait_for_timeout(DRAFT_AUTH_PACING_MS)
        if state == 'closed':
            raise ValueError('Workday posting is closed or unavailable.')
        if state == 'captcha':
            wait_for_captcha(page, event)
            state = auth_state(page, after='captcha')
            continue
        status = account.status()
        if state == 'verify':
            if activation_attempted:
                raise ValueError('Workday still requires email verification after activation. The link may have expired.')
            if not verifying:
                if status:
                    account.mark('needs_email_verification')
                event('needs_email_verification')
                verifying = True
                if inbox is not None:
                    stamp = account.registration_requested_at()
                    requested_at = datetime.fromisoformat(stamp) if stamp else datetime.now(timezone.utc)
                    link_file = os.getenv('CAREER_WORKDAY_LINK_FILE')
                    def pending():
                        state = page.evaluate(AUTH_STATE)
                        # A blocked registration redirect leaves the original form visible.
                        return state in ('', 'verify', 'login') or (state == 'create' and guard.registration_login_redirect)

                    link, reason = inbox.workday(
                        guard.origin, requested_at, link_file=link_file,
                        pending=pending)
                    if link:
                        # Visiting the link can replace this tab. Resume the same approved posting
                        # in the same context, and confirm verification by signing in successfully.
                        activation_attempted = True
                        guard.open_verification(link)
                        page.goto(guard.origin.geturl(), wait_until='domcontentloaded')
                        state = auth_state(page)
                        continue
                    if link_file:
                        raise ValueError(f'Workday needs email verification. {reason} Verify your email before retrying.')
                    event('needs_email_verification', reason=reason)
            try:
                state = auth_state(page, after='verify', timeout=EMAIL_RETRY_MS)
                continue
            except PlaywrightTimeout:
                # The verification email opens separately. Use this application's sign-in
                # controls to check the existing account while keeping the wizard tab.
                if page.locator(PASSWORD).count() == 1:
                    state = 'login'
                else:
                    sign_in = action(page, 'Sign In', 'signInLink').or_(
                        page.get_by_role('link', name=re.compile(r'^(?:back|return|continue) to sign in$', re.I))
                        .filter(visible=True))
                    if sign_in.count() == 1:
                        sign_in.click()
                        state = auth_state(page, after='verify')
                    elif login_url and page.url != login_url:
                        page.goto(login_url, wait_until='domcontentloaded')
                        state = auth_state(page)
                    continue
        if state in ('email', 'manual', 'posting'):
            label, automation = {
                'email': ('Sign In with Email', ''),
                'manual': ('Apply Manually', 'applyManually'),
                'posting': ('Apply', 'adventureButton'),
            }[state]
            action(page, label, automation).click()
            state = auth_state(page, after=state)
            continue
        if state == 'exists':
            if status in (None, 'reserved'):
                raise ValueError('Workday reported an existing account but there is no registered credential in the vault.')
            account.mark('sign_in_required')
            status = 'sign_in_required'
        if draft_only and status in (None, 'reserved') and account.host not in create_hosts:
            raise ValueError('Workday sign-in is required. No saved account, and creation is disabled for this tenant in draft-only mode.')
        creating = status in (None, 'reserved')
        if creating and not guard.can_register():
            raise ValueError('Workday requires you to sign in on the employer site. Open the posting to continue.')
        desired = 'create' if creating else 'login'
        if state == 'login' and page.url != guard.origin.geturl():
            login_url = page.url
        if state != desired:
            label, automation = ('Create Account', 'createAccountLink') if creating else ('Sign In', 'signInLink')
            action(page, label, automation).click()
            state = auth_state(page, after=state)
            continue
        try:
            send_credentials(page, guard, account, creating)
            previous = 'verify' if verifying and page.evaluate(VERIFY) else state
            state = auth_state(page, after=previous)
            if state == 'captcha':
                wait_for_captcha(page, event)
                state = auth_state(page, after=previous)
        except PlaywrightTimeout:
            if page.evaluate(CAPTCHA):
                state = 'captcha'
                continue
            if creating and guard.registration_conflict:
                state = 'exists'
                continue
            if verifying or (creating and guard.registration_login_redirect and inbox is not None):
                state = 'verify'
                continue
            raise ValueError('Workday account authentication was not confirmed.') from None
        finally:
            guard.auth_action = guard.reserve_registration = None
        if creating and guard.auth_sent and state in ('verify', 'wizard', 'login', 'resume'):
            account.mark('created')
            event('account_created')
    status = account.status()
    if status == 'registration_pending':
        event('account_created')
    if status:
        account.mark('signed_in')
    if verifying:
        event('email_verified')
    if state == 'resume':
        action(page, 'Continue Application').click()


SETTLED = r"""() => {
  const visible = e => !!e.getClientRects().length;
  if ([...document.querySelectorAll('[data-automation-id=applyFlowLoadingPage],[aria-busy=true]')].some(visible)) return false;
  return [...document.querySelectorAll('[data-automation-id^="formField-"],[data-automation-id=applyFlowReviewPage],'
    + 'input:not([type=hidden]),select,textarea')].some(e => visible(e) && !e.closest('header,nav,[role=banner]'))
    || [...document.querySelectorAll('button,[role=button]')].some(b => visible(b)
      && /^(?:save and continue|next)$/i.test((b.innerText || b.getAttribute('aria-label') || '').trim()));
}"""


def settle(page):
    """Wait until the current wizard step has finished loading its fields."""
    try:
        page.wait_for_function(SETTLED, timeout=15000)
    except PlaywrightError:
        pass  # a step with no form fields; the scanner reports what it finds
    page.wait_for_timeout(400)


def ready_step(page):
    """Bind answers to the mounted page, not the progress heading shown during loading."""
    step = page.wait_for_function(STEP, timeout=18000).json_value()
    if step == 'Review':
        return step
    settle(page)
    # A generic "Application Questions" heading can precede numbered page containers.
    return page.wait_for_function(STEP, timeout=18000).json_value()


def open_wizard(page, guard, account, event, *, draft_only=False, inbox=None):
    target = urlsplit(page.url)
    if (target.scheme, target.netloc) != (guard.origin.scheme, guard.origin.netloc) or not guard.navigation(target.path):
        raise ValueError('Workday opening page did not match the approved posting.')
    with account.signing_in():
        authenticate(page, guard, account, event, draft_only=draft_only, inbox=inbox)
    if guard.resuming:
        return
    for _ in range(20):
        wait_for_captcha(page, event)
        step = page.wait_for_function(STEP, timeout=18000).json_value()
        if step.casefold() == 'my information':
            return
        back = action(page, 'Back').or_(action(page, 'Previous'))
        back.click()
        page.wait_for_function(f"prev => {{const step=({STEP})(); return step && step !== prev}}", arg=step)
    raise ValueError('Workday did not expose the first application step.')


def replace_existing_resume(page, guard, approved_name):
    page.evaluate(SCAN)
    items = page.locator('[data-career-upload-slot="resumeUpload"] [data-automation-id=file-upload-item]:visible')
    if items.count() == 1:
        names = items.locator('[data-automation-id=file-upload-item-name]').all_text_contents()
        if [name.strip() for name in names] == [approved_name]:
            return
        guard.replacing_attachment = True
        try:
            items.locator('[data-automation-id=delete-file]').click()
            items.wait_for(state='detached')
        finally:
            guard.replacing_attachment = False


def advance_step(page, button, step, event, guard, *, retry_transient):
    advanced = f'prev => {{const next=({STEP})();return ({CAPTCHA})() || next && next !== prev}}'
    for attempt in range(2):
        try:
            button.click()
            page.wait_for_function(advanced, arg=step, timeout=STEP_ADVANCE_TIMEOUT_MS)
        except PlaywrightTimeout:
            if retry_transient and guard.transient_failure or attempt and not page.evaluate(CAPTCHA):
                raise
        wait_for_captcha(page, event)
        if (current := page.evaluate(STEP)) and current != step:
            return
        settle(page)
    page.wait_for_function(f'prev => {{const next=({STEP})(); return next && next !== prev}}',
                           arg=step, timeout=STEP_ADVANCE_TIMEOUT_MS)


def review_answer_matches(body, row, rows, text):
    values = row['value'] if isinstance(row['value'], list) else [row['value']]
    if body.evaluate(REVIEW_ANSWER, {'label':row['label'], 'values':values}):
        return True
    # Some tenants fold the device type into the Phone value on Review.
    if row['id'] != '1/formField-phoneType' or len(values) != 1:
        return False
    info = {r['id']:r.get('value') for r in rows if r.get('step') == 'My Information'}
    code = re.search(r'\(\+(\d+)\)$', info.get('1/formField-countryPhoneCode') or '')
    number = re.sub(r'\D', '', info.get('1/formField-phoneNumber') or '')
    if not code or not number:
        return False
    for line in text.splitlines():
        phone = re.fullmatch(r'\+([\d ()-]+) \(([^()]+)\)', line.strip())
        if not phone and code[1] == '1':
            domestic = re.fullmatch(r'(\(\d{3}\) \d{3}-\d{4}) \(([^()]+)\)', line.strip())
            if domestic:
                phone = domestic
        digits = code[1] + number if line.strip().startswith('+') else number
        if (phone and phone[2] == values[0] and re.sub(r'\D', '', phone[1]) == digits
                and body.evaluate(REVIEW_ANSWER, {'label':'Phone', 'values':[line]})):
            return True
    return False


def review_submit_button(page):
    button = action(page, 'Submit')
    if button.count() != 1 or not button.is_enabled():
        raise ValueError('Workday Submit is unavailable.')
    return button


def submit_review(page, guard, rows, text, result, event):
    if not guard.observed_draft:
        raise ValueError('Workday application identity could not be verified.')
    resume = [r for r in rows if r.get('sha256') and re.search(r'resume|résumé|\bcv\b', r['label'], re.I)]
    if not resume or not all(r['value'] in text for r in resume):
        raise ValueError('Workday Review did not show the approved resume.')
    button = review_submit_button(page)
    if not submit_enabled():
        raise ValueError('Workday Submit is unavailable.')
    button.evaluate('b => window.__careerSubmitButton = b')
    guard.armed = True
    result.update(status='verification_pending', reason='Workday confirmation unavailable. Check Candidate Home before any further action.')
    button.click(timeout=5000)
    result['submit_clicked'] = True
    for _ in range(100):
        if guard.receipt:
            result.update(status='submitted', reason='', evidence=dict(kind='workday_finalize_receipt',
                          application_id=guard.receipt, url=page.url))
            return
        if guard.finalize_answered:
            return
        wait_for_captcha(page, event)
        page.wait_for_timeout(250)


def workday_draft_only_enabled():
    return os.getenv('CAREER_WORKDAY_DRAFT_ONLY', os.getenv('CAREER_DESKTOP')) == '1' and not submit_enabled()


def fill_workday(store, scope, card, form, screenshot, event, await_answer):
    root = store.app_path.parent
    profile, files, cfg = load_profile(store, scope)
    letter_policy = get_policy(store, scope)
    if letter_policy.revision != card.get('letter_revision'):
        raise PolicyBlocked('Your cover letter changed. Review this application again.')
    facts = profile_summary(store, scope)['facts']
    account = WorkdayAccount(root, urlsplit(card['job']['employer_url']).hostname, profile.get('email'))
    if card.get('automatic') and account.status() not in ('created', 'signed_in'):
        raise ValueError('Workday requires a saved account for automatic application.')
    screenshot.parent.mkdir(parents=True, exist_ok=True)
    if card['status'] != 'filling' or not card.get('accepted_at'):
        raise ValueError('Workday requires approval before opening an application.')
    submit = bool(card.get('authorized_submit'))
    draft_only = bool(card.get('workday_draft_only'))
    if submit and (draft_only or not submit_enabled()):
        raise ValueError('Live submission was disabled after approval.')
    if draft_only and not workday_draft_only_enabled():
        raise ValueError('Workday draft-only mode changed after approval.')
    live = submit or draft_only
    if not card.get('offline') and not live:
        raise ValueError('Enable live submission before starting a Workday application.')
    card = {**card, 'files':files, 'hashes':{k:hashlib.sha256(Path(v).read_bytes()).hexdigest() for k,v in files.items()}}
    approved_resume = upload_filename(Path(files['resume']), card['hashes']['resume']) if 'resume' in files else None
    placeholders = not live and dry_run_placeholder_files()
    result = dict(status='needs_manual', reason='', readback=[], submit_clicked=False,
                  attachment_mode='original' if live else 'placeholder' if placeholders else 'skipped')
    with TemporaryDirectory(dir=screenshot.parent) as tmp, workday_display(live) as env, sync_playwright() as pw:
        desktop = desktop_browser() or os.getenv('DISPLAY') or os.getenv('WAYLAND_DISPLAY')
        headed = bool(live and (env or desktop))
        # A background application tab still needs compositor frames for Workday's controls.
        flags = ['--disable-gpu', '--disable-gpu-vsync', '--disable-frame-rate-limit'] if headed else []
        browser = pw.chromium.launch(channel='chromium' if live else None, headless=not headed, args=flags, env=env)
        try:
            context = browser.new_context(service_workers='block', accept_downloads=False)
            page = context.new_page()
            if headed and not env:
                minimize(page)
            page.set_default_timeout(8000)
            screenshots_available = True

            def capture(path):
                nonlocal screenshots_available
                if screenshots_available and not approved_workday_link(page.url, guard.origin):
                    try:
                        page.screenshot(path=str(path), full_page=True,
                                        mask=[page.locator('input[type=password],input[autocomplete=one-time-code]')],
                                        timeout=7000 if draft_only else 2000)
                        return True
                    except PlaywrightError:
                        # Some virtual displays render the form but cannot capture the surface.
                        screenshots_available = False
                return False

            def report(note, *, reason=''):
                if note == 'focus_requested':
                    return event(note)
                if draft_only and note in ('needs_captcha', 'needs_email_verification'):
                    capture(screenshot)
                if note == 'captcha_cleared':
                    result['captcha'] = 'image_challenge_cleared'
                if note == 'needs_captcha':
                    result['captcha'] = 'image_challenge'
                    if env:
                        reason = (f'Open a local viewer on Workday display {env["DISPLAY"]} and solve the CAPTCHA. '
                                  'This application will resume automatically.')
                    elif not headed:
                        event(note, reason=HEADLESS_CHALLENGE)
                        return CHALLENGE_WAIT_S * 1000
                    else:
                        show_challenge(page)
                        if desktop_browser():
                            return event(note, reason=INSTRUCTIONS, can_focus=True)
                        reason = INSTRUCTIONS
                event(note, reason=reason)

            guard = WorkdayGuard(context, page, form, card.get('workday_draft_id'), allow_finalize=not draft_only)
            inbox = None if card.get('offline') or card.get('automatic') else VerificationInbox(root, event=event)
            pace = SignInPace(root, account.host) if live else None
            if pace:
                page.on('response', pace.observe)
            step_numbers = {}
            confirmed = {}

            def check_transient():
                if live and guard.transient_failure:
                    raise WorkdayTransientError(guard.transient_failure)

            for delay in (*RETRY_DELAYS, None):
                step = 'Posting'
                try:
                    response = (pace.open(page, form.apply_url) if pace else
                                page.goto(form.apply_url, wait_until='domcontentloaded', timeout=30000))
                    check_transient()
                    if not response:
                        raise ValueError('Workday posting is unavailable.')
                    if response.status >= 400 and not (response.headers.get('cf-mitigated') == 'challenge'
                                                       or page.evaluate(CAPTCHA)):
                        raise ValueError(f'Workday posting returned HTTP {response.status} after approval.')
                    step = 'Application entry'
                    check_transient()
                    open_wizard(page, guard, account, report, draft_only=draft_only, inbox=inbox)
                    for _ in range(20):
                        wait_for_captcha(page, report)
                        step = ready_step(page)
                        check_transient()
                        number = step_numbers.setdefault(step, len(step_numbers) + 1)
                        shot = screenshot.with_stem(f'{screenshot.stem}-step{number}')
                        if step == 'Review':
                            page.locator('[aria-busy=true]:visible,[data-automation-id=applyFlowLoadingPage]:visible').first.wait_for(state='hidden')
                            # The Review step label can appear before the summary body is painted.
                            # Wait until section placeholders finish; locking earlier aborts those reads
                            # and the page flips to "Something went wrong".
                            try:
                                page.wait_for_function(r"""() => {
                                    const loading = document.querySelector('[data-automation-id=applyFlowLoadingPage]');
                                    if (loading && loading.offsetParent !== null) return false;
                                    const main = document.querySelector('main') || document.body;
                                    const text = main.innerText || '';
                                    if (/something went wrong|please refresh the page/i.test(text)) return 'error';
                                    if (!document.querySelector('[data-automation-id=applyFlowReviewPage]')
                                        && text.length < 400) return false;
                                    return !/\bLoading\b/i.test(text);
                                }""", timeout=30000)
                            except PlaywrightTimeout:
                                if live:
                                    raise
                                raise ValueError('Workday Review did not finish loading.') from None
                            check_transient()
                            body = page.locator('main:visible').first
                            if not body.count():
                                body = page.locator('body')
                            text = body.inner_text()
                            if re.search(r'something went wrong|please refresh the page', text, re.I):
                                raise ValueError('Workday Review failed to load.')
                            controls = body.locator('input:visible:not([type=password]),select:visible,textarea:visible')
                            values = controls.evaluate_all("""els=>els.filter(e=>!['button','submit','reset'].includes(e.type)
                                && (!['checkbox','radio'].includes(e.type)||e.checked)).map(e=>
                                [e.labels?.[0]?.innerText || e.getAttribute('aria-label'), e.selectedOptions ?
                                Array.from(e.selectedOptions,o=>o.text).join(', ') : e.value].filter(Boolean).join(' · '))""")
                            result['readback'].append(dict(id='workday-review', label='Workday Review', status='observed',
                                                           value='\n'.join([text, *values]), step=step))
                            capture(shot)
                            if not draft_only and (not guard.saved_sections or guard.failed_sections):
                                raise ValueError('Workday did not accept an application step.')
                            for row in result['readback']:
                                if row.get('candidate_answer'):
                                    if not review_answer_matches(body, row, result['readback'], text):
                                        raise ValueError('Workday Review did not show your answer to ' + row['label'])
                            verify_attachment_names(page, [r['value'] for r in result['readback'] if r.get('sha256')])
                            guard.locked = True
                            if submit:
                                require_dispatch(store, scope, card)
                                submit_review(page, guard, result['readback'], text, result, report)
                            elif draft_only:
                                review_submit_button(page)
                                result.update(status='dry_run_filled', reason='Reached Workday Review with submission disabled.')
                            else:
                                result.update(status='dry_run_filled', reason='Reached Workday Review in the offline fixture.')
                            break
                        next_button = action(page, 'Save and Continue').or_(action(page, 'Next'))
                        next_button.wait_for()
                        folder = Path(tmp) / str(number)
                        folder.mkdir(exist_ok=True)
                        if submit:
                            replace_existing_resume(page, guard, approved_resume)
                        written = {}
                        candidate_answers = confirmed.setdefault(step, set())
                        while True:
                            try:
                                with TemporaryDirectory(dir=folder) as attempt:
                                    rows, gaps, fields, answers = fill_step(page, form, step, store, scope, card,
                                        profile, cfg, facts, Path(attempt), placeholders, originals=live, written=written,
                                        letter_path=Path(tmp) / 'cover-letter.pdf',
                                        letter_policy=letter_policy if card.get('letter_mode') else None)
                            except (PlaywrightError, ValueError):
                                if not page.evaluate(CAPTCHA):
                                    raise
                                wait_for_captcha(page, report)
                                continue
                            check_transient()
                            if not gaps:
                                break
                            if not live and not placeholders and any(f.file_upload for f in gaps):
                                raise ValueError('Workday requires an attachment and dry-run uploads are disabled.')
                            gap_ids = {step + '/' + f.id for f in gaps}
                            pending = [f.model_copy(update={'required':True}) for f in fields if f.id in gap_ids]
                            proposals = {step + '/' + row['id'] for row in rows if row['status'] == 'proposed'}
                            for key in gap_ids - proposals:
                                answers[key]['value'] = None
                            if draft_only:
                                capture(shot)
                            card = await_answer(page, step, card, pending, {key:answers[key] for key in gap_ids})
                            require_dispatch(store, scope, card)
                            candidate_answers.update(gap_ids)
                        if step.casefold().startswith('application question'):
                            # These fields are visible only after the preceding wizard pages are saved.
                            result.setdefault('workday_questions', {}).update({
                                f.id: f.model_dump() for f in fields
                                if not f.file_upload and f.type not in ('hidden', 'unsupported')
                            })
                        for row in rows:
                            row['candidate_answer'] = step + '/' + row['id'] in candidate_answers
                            row['id'] = f"{number}/{row['id']}"
                        result['readback'] = [r for r in result['readback'] if r['step'] != step] + rows
                        capture(shot)
                        if draft_only:
                            page.wait_for_timeout(DRAFT_STEP_PACING_MS)
                        advance_step(page, next_button, step, report, guard, retry_transient=live)
                    else:
                        raise ValueError('Workday wizard exceeded its step limit.')
                except PolicyBlocked as exc:
                    result.update(status='needs_manual', reason=str(exc), authorized_submit=False)
                    break
                except (ValueError, PlaywrightError, WorkdayTransientError) as exc:
                    if guard.sent:
                        result['submit_clicked'] = True
                    if result['status'] == 'verification_pending':
                        if not guard.sent and isinstance(exc, ValueError):
                            result.update(status='needs_manual', reason=str(exc))
                        break
                    if pace and pace.limited:
                        result['reason'] = f'Workday rate limit (HTTP 429) at {step}. Wait before retrying.'
                        break
                    failure = guard.transient_failure
                    if not failure and isinstance(exc, PlaywrightTimeout):
                        failure = 'a timeout'
                    if not failure and isinstance(exc, PlaywrightError) and any(
                            code in str(exc) for code in TRANSIENT_NETWORK):
                        failure = 'a connection timeout or interruption'
                    if live and failure:
                        if delay is None:
                            result['reason'] = (f'Workday paused at {step} after repeated {failure} '
                                                f'({len(RETRY_DELAYS)} retries).')
                            break
                        page.wait_for_timeout(delay * 1000)
                        guard.resuming = True
                        guard.transient_failure = None
                        result['readback'] = [row for row in result['readback'] if row['step'] != 'Review']
                        continue
                    if type(exc) is ValueError:
                        result['reason'] = str(exc)
                    elif isinstance(exc, ValueError):
                        result['reason'] = 'Workday form could not be read.'
                    else:
                        result['reason'] = f'Workday could not verify the next control at {step}.'
                    break
                else:
                    break
            if draft_only:
                result['workday_step'] = step
                result['workday_guard'] = dict(finalize_blocked=guard.finalize_blocked, finalize_sent=int(guard.sent))
                if guard.draft_id:
                    result['workday_draft_id'] = guard.draft_id
            result['screenshot_captured'] = capture(screenshot)
            result['dispatched_at'] = guard.dispatched_at
            if not approved_workday_link(page.url, guard.origin):
                result['final_url'] = page.url
        finally:
            browser.close()
    return result
