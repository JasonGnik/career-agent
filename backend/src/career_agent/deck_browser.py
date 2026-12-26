"""Fresh browser per accepted card. Arm one dispatch only after final readback."""
import hashlib
import os
import re
from contextlib import nullcontext
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from urllib.parse import parse_qs, urljoin, urlsplit

from playwright.sync_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeout, sync_playwright

from . import greenhouse_guard
from .challenge import (CAPTCHA, DESKTOP_WAIT_MS, HEADLESS_CHALLENGE, INSTRUCTIONS, desktop_browser, minimize,
                        show_challenge, wait_for_clearance)
from .autonomy import PolicyBlocked
from .application_submission import confirmation, verification_required
from .verification_inbox import VerificationInbox
from .ats_filler import SUBMIT_GUARD, equivalent, fill_fields, has_invalid_controls, prepare_route, readback
from .ats_schema import ASHBY, GREENHOUSE, LEVER, required_groups, uses_dom
from .employer_network import employer_proxy
from .deck_writing import letter_pdf
from .submission_mode import submit_enabled

HANDOFF = re.compile(r'(?:sign|log) in to (?:apply|continue)|create an account to (?:apply|continue)|'
                     r'no longer accepting applications|position has been filled|job (?:is closed|not found)', re.I)


# Letter answers whose pasted-text twin is redundant once the same letter PDF is attached.
LETTER_REASONS = ('Generated cover letter.', 'Reviewed letter.', 'Candidate template with selected proof point.',
                  'Candidate cover letter template.', 'Saved cover letter choice.')

DRY_RUN_RESUME = """Alex Example
alex@example.invalid | +1 312-555-0142 | Chicago, IL

Experience
Software Engineer, Example Studio | January 2020 - Present
Built web applications and maintained automated tests.

Education
Example University | BS in Computer Science | 2019

Skills
Python, SQL, TypeScript

Synthetic resume for application testing only."""

UPLOAD_ERROR = re.compile(
    r"upload (?:didn['’]t finish|failed)|(?:failed|unable) to (?:upload|parse|read)|error (?:uploading|parsing)|"
    r"(?:could not|couldn['’]t|cannot) (?:upload|(?:auto[- ]?)?(?:read|parse) (?:your |the )?r[eé]sum[eé])|"
    r"r[eé]sum[eé] (?:parsing failed|rejected|could not be (?:read|parsed|uploaded))", re.I)


CHALLENGE_WAIT_S = 10
RECEIPT_WAIT_S = 25
EMAIL_VERIFICATION_REASON = 'Greenhouse requested an email security code before showing a submission receipt.'
UNCONFIRMED_REASON = 'The submission request was attempted. Check for an employer receipt before taking further action.'


def browser_mode(*, live):
    headed = live and (desktop_browser() or os.getenv('CAREER_BROWSER_HEADED') == '1' and bool(os.getenv('DISPLAY')))
    return {'headed': headed, 'persistent_profile': bool(live and profile_dir())}


def profile_dir():
    root = os.getenv('CAREER_DATA_DIR')
    return Path(root) / 'browser-profile' if root and os.getenv('CAREER_BROWSER_PROFILE', '1') != '0' else None


def open_browser(pw, *, live, proxy=None):
    """Dry runs: a fresh throwaway browser. Approved live runs: a full Chromium (not the stripped
    headless shell), headed when a display is configured, with a persistent profile so the
    employer's own reCAPTCHA sees an ordinary returning browser. No fingerprint masking."""
    if not live:
        return pw.chromium.launch(headless=True), None
    mode = browser_mode(live=True)
    folder = profile_dir()
    if folder:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        context = pw.chromium.launch_persistent_context(str(folder), proxy=proxy, channel='chromium', headless=not mode['headed'],
                                                         service_workers='block', viewport={'width': 1280, 'height': 900})
        return None, context
    browser = pw.chromium.launch(channel='chromium', headless=not mode['headed'])
    return browser, browser.new_context(service_workers='block', proxy=proxy)


def dry_run_placeholder_files():
    return os.getenv('CAREER_DRY_RUN_PLACEHOLDER_FILES', '1').strip().casefold() not in {'0','false','off','no'}


def dry_run_attachments(form, draft, folder, placeholders):
    """Build an upload map without opening a candidate document or using its filename."""
    copy = draft.model_copy(deep=True)
    files, hashes = {}, {}
    for field in form.fields:
        answer = copy.answers[field.id]
        role = answer.value
        if not field.file_upload or not isinstance(role, str) or not role:
            continue
        if not placeholders:
            answer.value = None
            continue
        if role in files:
            continue
        descriptor = (field.name + ' ' + field.label).casefold().replace('_',' ')
        if 'resume' in descriptor or 'résumé' in descriptor or role == 'resume':
            kind = 'resume'
        elif 'cover letter' in descriptor or role == 'cover_letter':
            kind = 'cover letter'
        else:
            kind = 'attachment'
        directory = folder / str(len(files))
        directory.mkdir()
        path = directory / ('dry-run-' + kind.replace(' ', '-') + '.pdf')
        content = letter_pdf(DRY_RUN_RESUME if kind == 'resume' else f'Placeholder {kind} - dry run')
        path.write_bytes(content)
        files[role] = path
        hashes[role] = hashlib.sha256(content).hexdigest()
    return copy, files, hashes


def upload_error(page, form, *, local_files=False):
    if (UPLOAD_ERROR.search(page.locator('body').inner_text()) or
            page.locator('[data-state=failed]:visible, .resume-upload-failure:visible, .resume-upload-oversize:visible').count()):
        if local_files:
            return 'The employer reported a file error during the dry run. Check the attachment before retrying.'
        return 'The employer reported an upload or resume parsing failure.'
    if (form.ats == 'lever' and not local_files and page.locator('.resume-upload-success').count()
            and not page.locator('.resume-upload-success:visible').count()):
        return 'Lever did not confirm the resume upload.'
    return ''


def verified_fields(form, draft, observed, expected, hashes, upload_failure):
    good = set()
    for field in form.fields:
        row = observed.get(field.id, {})
        if field.id not in expected or not equivalent(field, row.get('raw_value'), expected[field.id]):
            continue
        if form.ats == 'greenhouse' and greenhouse_guard.survey(field):
            approved = greenhouse_guard.survey_value(field, draft.answers[field.id])
            if not equivalent(field, row['raw_value'], approved):
                continue
        if field.file_upload:
            role = draft.answers[field.id].value
            if form.ats == 'greenhouse' and (not greenhouse_guard.attachment_slot(field, role)
                                              or len(row['raw_value']) != 1):
                continue
            if upload_failure or not row.get('sha256') or row['sha256'] != hashes.get(role):
                continue
        good.add(field.id)
    return good


def blocker(page):
    text = page.locator('body').inner_text(timeout=5000)
    match = HANDOFF.search(text)
    if match:
        return match.group()
    if page.evaluate(CAPTCHA) or page.locator('input[type=password]:visible, iframe[title*="challenge" i]:visible, '
                    'input[autocomplete=one-time-code]:visible').count() or verification_required(text):
        return 'Employer requires a login or human verification.'
    return ''


def wait_for_captcha(page, result, event):
    if not page.evaluate(CAPTCHA):
        return False
    result['captcha'] = 'image_challenge'
    headed = result['browser']['headed']
    if headed:
        show_challenge(page)
    if event:
        event('needs_captcha', reason=INSTRUCTIONS if headed else HEADLESS_CHALLENGE)
    timeout = int(os.getenv('CAREER_CAPTCHA_WAIT_MS', DESKTOP_WAIT_MS)) if headed else CHALLENGE_WAIT_S * 1000
    if not 0 < timeout <= 2_147_483_647:
        raise ValueError('The time limit for the security check is invalid.')
    wait_for_clearance(page, timeout)
    result['captcha'] = 'image_challenge_cleared'
    if event:
        event('captcha_cleared')
    return True


def code_inputs(page):
    """The emailed security-code boxes: inputs grouped under the 'Security code' label."""
    single = page.locator('input[autocomplete="one-time-code"]:visible:not([maxlength="1"])')
    if single.count():
        return single
    return page.locator('xpath=//*[normalize-space(text())="Security code"]'
                        '/ancestor::*[count(.//input)>=6][1]//input[not(@type="hidden")]').filter(visible=True)


def enter_code(page, code):
    boxes = code_inputs(page)
    boxes.first.click(timeout=5000)
    page.keyboard.type(code, delay=60)
    if ''.join(boxes.evaluate_all('els=>els.map(e=>e.value)')) != code:
        for i, ch in enumerate(code if boxes.count() == len(code) else ''):
            boxes.nth(i).fill(ch, timeout=3000)
    if ''.join(boxes.evaluate_all('els=>els.map(e=>e.value)')) != code:
        raise ValueError('Security code did not stick; not submitted.')


def carries_code(request, code):
    body = request.post_data_buffer or b''
    mime = request.headers.get('content-type', '').split(';', 1)[0].lower()
    if mime == 'application/x-www-form-urlencoded':
        try:
            groups = parse_qs(body.decode(), keep_blank_values=True)
        except ValueError:
            return False
        return any(values == [code] or values == list(code) for values in groups.values())
    if mime == 'multipart/form-data':
        return b'\r\n\r\n' + code.encode() + b'\r\n--' in body
    if mime == 'application/json':
        return bool(re.search(rb':\s*"' + code.encode() + rb'"', body))
    return False


def submit_hosts(form):
    """Hosts that may receive the armed submission and serve its receipt."""
    netloc = urlsplit(form.apply_url).netloc
    # Greenhouse's job-boards page posts the application to the legacy boards host, same path.
    if form.ats == 'greenhouse' and netloc in GREENHOUSE:
        legacy = netloc.removeprefix('job-')
        return {legacy, 'job-' + legacy}
    return {netloc}


def submit_destination(request, form):
    p, expected = urlsplit(request.url), urlsplit(form.apply_url)
    # Greenhouse's job-boards page posts the application to the legacy boards host, same path.
    if p.scheme != expected.scheme or p.netloc not in submit_hosts(form) or request.method != 'POST':
        return False
    if form.greenhouse_embedded:
        return p.path == '/embed' + expected.path
    # Tenant-hosted forms use the reviewed job path or Ashby’s GraphQL submission operation.
    if form.ats == 'ashby' and p.path == '/api/non-user-graphql':
        try:
            data = request.post_data_json
            # Single-form postings use ApiSubmitSingleApplicationFormAction; postings with an
            # attached survey (e.g. EEO) submit application + survey via ApiSubmitMultipleFormsAction.
            name = str(data.get('operationName', '')) if isinstance(data, dict) else ''
            return name in ('ApiSubmitSingleApplicationFormAction', 'ApiSubmitMultipleFormsAction')
        except (ValueError, PlaywrightError):
            return False
    return p.path.rstrip('/') in {expected.path.rstrip('/'), expected.path.rstrip('/') + '/submit',
                                   expected.path.removesuffix('/apply')}


def submission_confirmed(form, text, company, url):
    if not form.greenhouse_embedded:
        return confirmation(text, company, url, form.apply_url)
    actual, embedded = urlsplit(url), urlsplit(form.browser_url)
    query = parse_qs(actual.query)
    return (actual.scheme == embedded.scheme and actual.netloc in submit_hosts(form)
            and actual.path == embedded.path + '/confirmation'
            and all(query.get(key) == value for key, value in parse_qs(embedded.query).items())
            and confirmation(text, company, form.apply_url, form.apply_url))


def fill_approved(form, draft, files, hashes, company, screenshot, *, authorized=False, verify_schema=None,
                  data_dir=None, automatic=False, before_submit=None, event=None, offline=False):
    if form.ats == 'workday':
        raise ValueError('Workday requires the signed-in wizard.')
    screenshot = Path(screenshot)
    screenshot.parent.mkdir(parents=True, exist_ok=True)
    result = dict(status='needs_manual', reason='', readback=[], submit_clicked=False)
    can_submit = bool(authorized and submit_enabled())
    if authorized and not can_submit:
        return {**result, 'reason': 'Live submission was disabled after approval.'}
    if uses_dom(form.ats):
        from .generic_application import fill_application
        return fill_application(form, draft, files, hashes, screenshot, result, authorized=can_submit, event=event)
    if verify_schema:
        try:
            current = verify_schema()
        except Exception:
            return {**result, 'reason': 'We couldn’t recheck the employer’s form. Retry preparation before approving again.'}
        if current is None:
            return {**result, 'reason': 'Employer form changed since review.'}
        form = current
    browser_url = form.browser_url
    uploads = {f.id for f in form.fields if f.file_upload and draft.answers[f.id].value}
    placeholders = dry_run_placeholder_files()
    network = nullcontext() if urlsplit(browser_url).hostname == '127.0.0.1' else employer_proxy()
    with TemporaryDirectory(dir=screenshot.parent) as folder, sync_playwright() as pw, network as proxy:
        if not can_submit:
            fixture_letter = (offline and placeholders and urlsplit(browser_url).hostname == '127.0.0.1'
                              and 'cover_letter' in files and any(draft.answers[key].source == 'letter preference'
                              and draft.answers[key].value == 'cover_letter' for key in uploads))
            originals, approved = files, hashes
            draft, files, hashes = dry_run_attachments(form, draft, Path(folder), placeholders)
            if fixture_letter:
                files['cover_letter'] = originals['cover_letter']
                hashes['cover_letter'] = approved['cover_letter']
        result['attachment_mode'] = 'original' if can_submit else ('placeholder' if placeholders else 'skipped')
        browser, context = open_browser(pw, live=can_submit, proxy=proxy)
        if context is None:
            context = browser.new_context(service_workers='block', proxy=proxy)
        result['browser'] = browser_mode(live=can_submit)
        try:
            page = context.pages[0] if context.pages else context.new_page()
            if can_submit:
                minimize(page)
            inflight = set()
            page.on('request', lambda r: r.method != 'GET' and inflight.add(r))
            page.on('requestfinished', lambda r: inflight.discard(r))
            page.on('requestfailed', lambda r: inflight.discard(r))
            armed = sent = redirected = False
            dispatched_at = None
            code = None

            def guarded_transfer(route, *, receipt=False):
                nonlocal redirected
                try:
                    response = route.fetch(max_redirects=0)
                    if receipt and response.status in (302, 303):
                        location = urljoin(route.request.url, response.headers.get('location', ''))
                        origin, target = urlsplit(form.apply_url), urlsplit(location)
                        if target.scheme == origin.scheme and target.netloc in submit_hosts(form) and not target.username:
                            response.dispose()
                            response = context.request.get(location, max_redirects=0)
                    if 300 <= response.status < 400:
                        redirected = True
                        route.abort()
                    else:
                        route.fulfill(response=response)
                    response.dispose()
                except PlaywrightError:
                    route.abort()

            def guard(route):
                nonlocal sent, redirected, dispatched_at
                req = route.request
                if armed and not sent and submit_enabled() and submit_destination(req, form):
                    sent = True
                    if dispatched_at is not None and (not code or not carries_code(req, code)):
                        result.update(status='verification_pending', security_code='blocked',
                                      reason='The verification request omitted the expected code. No further request was sent.')
                        route.abort()
                        return
                    if dispatched_at is None:
                        dispatched_at = datetime.now(timezone.utc)
                        result['dispatched_at'] = dispatched_at.isoformat()
                    else:
                        result['verification_dispatched_at'] = datetime.now(timezone.utc).isoformat()
                    result['status'] = 'submission_unconfirmed'
                    guarded_transfer(route, receipt=True)
                    return
                if req.is_navigation_request() and req.frame == page.main_frame:
                    target, origin = urlsplit(req.url), urlsplit(browser_url)
                    if req.method != 'GET' or target.scheme != origin.scheme or target.netloc not in (
                            submit_hosts(form) if sent else {origin.netloc}) or (
                            req.url.split('#')[0] != browser_url and not sent):
                        redirected = True
                        route.abort()
                        return
                    # Playwright only routes the first request in a server redirect chain.
                    guarded_transfer(route)
                    return
                prepare_route(route, browser_url, allowed_write=guarded_transfer,
                              ashby_live=can_submit and form.ats == 'ashby',
                              live_captcha=can_submit)

            def wait_for_form(ready):
                while True:
                    page.wait_for_function(f'() => ({CAPTCHA})() || ({ready})()', timeout=12000)
                    if not wait_for_captcha(page, result, event):
                        return

            context.route('**/*', guard)
            context.add_init_script(SUBMIT_GUARD)
            host = urlsplit(browser_url).hostname
            local_files = not can_submit and ((form.ats == 'ashby' and host == ASHBY)
                                               or (form.ats == 'lever' and host in LEVER))
            if local_files:
                # Keep the placeholder in FileList for byte verification without triggering autosave.
                context.add_init_script("""for (const event of ['input', 'change']) {
                    window.addEventListener(event, e => {
                        if (e.target.matches?.('input[type=file]')) e.stopImmediatePropagation();
                    }, true);
                }""")
            try:
                response = page.goto(browser_url, wait_until='domcontentloaded', timeout=30000)
                if not response or (response.status >= 400 and not page.evaluate(CAPTCHA)):
                    raise ValueError('The employer form is closed or unavailable.')
                wait_for_form("""()=>!!document.querySelector('input:not([type=hidden]),textarea,select') ||
                    /no longer accepting|has been filled|sign in|log in/i.test(document.body.innerText)""")
                if reason := blocker(page):
                    raise ValueError(reason)
                if form.ats == 'greenhouse':
                    form, draft = greenhouse_guard.hosted_surveys(page, form, draft)
                alternate_text = {f.id for f in form.fields if f.type == 'textarea' and f.alternative_group and
                                  draft.answers[f.id].reason in LETTER_REASONS}
                report = fill_fields(page, form, draft, files, file_hashes=hashes, alternate_text=alternate_text,
                                     allow_private_eeo=True)
                try:
                    wait_for_form("""()=>![...document.querySelectorAll('[data-state=uploading],[data-state=pending],.resume-upload-working')]
                        .some(e=>e.getClientRects().length)""")
                except PlaywrightTimeout:
                    raise ValueError('The employer did not finish processing the upload.') from None
                observed = {f['id']: f for f in readback(page, form)}
                readback_at = monotonic()
                mismatch = False
                upload_failure = upload_error(page, form, local_files=local_files) if uploads else ''
                good = verified_fields(form, draft, observed, report['verified_values'], hashes, upload_failure)
                attached = {f.alternative_group for f in form.fields if f.file_upload and f.id in good and f.alternative_group}
                for field in form.fields:
                    if field.type == 'hidden':
                        continue
                    answer = draft.answers[field.id].value
                    row = observed.get(field.id, {})
                    raw = row.get('raw_value')
                    blank = not (any(raw) if isinstance(raw, list) else raw)
                    if (form.ats == 'greenhouse' and field.name == 'race' and not row
                            and not field.required and 'hispanic_ethnicity' in good
                            and not page.locator('#race, [name="race"]').count()):
                        state = 'intentionally blank'
                    elif field.id in good:
                        state = 'filled'
                    elif field.id in uploads:
                        state = 'upload unverified'
                        upload_failure = upload_failure or f'The employer did not confirm the upload for {field.label or field.name}.'
                    elif (form.ats == 'greenhouse' and greenhouse_guard.survey(field)
                          and ((not row and field.options) or greenhouse_guard.survey_value(field, draft.answers[field.id]))):
                        state = 'mismatch'
                        mismatch = True
                    elif blank and (answer is None or field.id in report['unused_alternatives']):
                        alternative = field.type == 'textarea' and field.alternative_group in attached
                        state = 'intentionally blank' if alternative or (field.survey and not field.required) else 'blank'
                    else:
                        state = 'mismatch'
                        mismatch = True
                    item = dict(id=field.id, label=field.label or field.section or field.name, status=state, value=raw)
                    if field.file_upload:
                        item['sha256'] = row.get('sha256')
                    result['readback'].append(item)
                if upload_failure:
                    raise ValueError(upload_failure)
                if mismatch or any(not group & good for group in required_groups(form.fields)):
                    raise ValueError('Required answers are blank or approved values differ on readback.')
                if has_invalid_controls(page, form, report['verified_values']):
                    raise ValueError('The employer has an additional required or invalid control.')
                if page.locator('[aria-invalid=true]:visible, [role=checkbox][aria-required=true][aria-checked=false]:visible').count():
                    raise ValueError('The employer reports an invalid or unanswered control.')
                if redirected or page.url.split('#')[0] != browser_url:
                    raise ValueError('Unexpected employer redirect.')
                if reason := blocker(page):
                    raise ValueError(reason)
                if can_submit and submit_enabled():
                    before = page.locator('body').inner_text()
                    if form.ats == 'ashby':
                        # Ashby's hosted form has no <form> element; its submit is a styled button.
                        button = page.locator('button.ashby-application-form-submit-button:visible')
                    else:
                        root = 'form#application-form' if form.greenhouse_embedded else 'form'
                        button = page.locator(f'{root} button:is([type=submit],:not([type])):visible, {root} input[type=submit]:visible')
                        if form.ats == 'lever':
                            # Lever also binds a script to its named application button.
                            lever = page.locator('form#application-form button[data-qa="btn-submit"][type=button]:visible')
                            button = button.or_(lever.and_(page.get_by_role('button', name=re.compile(r'^Submit application$', re.I))))
                    if button.count() != 1 or confirmation(before, company, page.url, form.apply_url):
                        raise ValueError('Cannot identify a unique submission action and fresh confirmation.')
                    # Let autosaves and file attachments finish; Ashby ignores a click while a
                    # value is still being saved. Then submit promptly.
                    settle = monotonic() + 10
                    while inflight and monotonic() < settle:
                        page.wait_for_timeout(100)
                    page.wait_for_timeout(600)
                    if before_submit:
                        before_submit()
                    surveys = {f.id for f in form.fields if form.ats == 'greenhouse'
                               and f.type != 'hidden' and greenhouse_guard.survey(f)}
                    recheck = uploads | surveys
                    if recheck:
                        checks = form.model_copy(update={'fields': [f for f in form.fields if f.id in recheck]})
                        final = {row['id']: row for row in readback(page, checks)}
                        if any(final.get(k, {}).get('raw_value') != observed.get(k, {}).get('raw_value') for k in surveys):
                            raise ValueError('A survey answer changed before submission.')
                        failure = upload_error(page, form) if uploads else ''
                        verified = verified_fields(checks, draft, final, report['verified_values'], hashes, failure)
                        if verified != (uploads | (surveys & good)):
                            raise ValueError(failure or 'An approved upload could not be verified before submission.')
                    armed = True
                    page.evaluate('window.__careerSubmitOnce=true')
                    result['readback_to_click_s'] = round(monotonic() - readback_at, 2)
                    button.click(timeout=5000)
                    result['submit_clicked'] = True
                    clicked = monotonic()
                    deadline = clicked + RECEIPT_WAIT_S
                    while monotonic() < deadline:
                        if result.get('security_code') == 'blocked':
                            break
                        if wait_for_captcha(page, result, event):
                            deadline = monotonic() + RECEIPT_WAIT_S
                        text = page.locator('body').inner_text(timeout=3000)
                        if (sent and form.ats == 'greenhouse' and result['status'] == 'submission_unconfirmed'
                                and not code and verification_required(text) and code_inputs(page).count()):
                            result.update(status='verification_pending', reason=EMAIL_VERIFICATION_REASON)
                            if automatic:
                                break
                            result['security_code'] = 'requested'
                            root = data_dir if data_dir is not None else screenshot.parent.parent

                            def pending():
                                return submit_enabled() and not page.is_closed() and code_inputs(page).count() in (1, 8)

                            inbox = VerificationInbox(root, event=event, active=pending)
                            code, reason = inbox.greenhouse(
                                company, dispatched_at, code_file=os.getenv('CAREER_SECURITY_CODE_FILE'))
                            if not code:
                                result['reason'] = f'{EMAIL_VERIFICATION_REASON} {reason}'
                                break
                            if not pending():
                                result['reason'] = 'Verification stopped before code entry.'
                                break
                            try:
                                enter_code(page, code)
                            except PlaywrightError:
                                raise ValueError('Greenhouse security code could not be entered.') from None
                            result['security_code'] = 'entered'
                            sent = False
                            page.evaluate('window.__careerSubmitOnce=true')
                            verification = code_inputs(page).first.locator('xpath=ancestor::form[1]')
                            verification.locator('button:is([type=submit],:not([type])):visible, input[type=submit]:visible').click(timeout=5000)
                            deadline = monotonic() + RECEIPT_WAIT_S
                            continue
                        # Local fixture uses the same URL and an explicit company receipt.
                        local = urlsplit(form.apply_url).hostname in ('127.0.0.1', 'localhost')
                        if sent and (submission_confirmed(form, text, company, page.url) or
                                local and page.url == form.apply_url and confirmation(text, company)):
                            if code:
                                text = text.replace(code, '[redacted]')
                            receipt_url = page.url.replace(code, '[redacted]') if code else page.url
                            result.update(status='submitted', reason='', evidence={'kind': 'browser_confirmation',
                                           'text': text[:2500], 'url': receipt_url},
                                          click_to_confirmation_s=round(monotonic() - clicked, 2))
                            result.setdefault('captcha', 'none_visible')
                            break
                        page.wait_for_timeout(150)
                    else:
                        if code and result['status'] == 'submission_unconfirmed' and verification_required(text):
                            result.update(status='verification_pending', reason='Greenhouse did not confirm the security code.')
                        elif result['status'] == 'needs_manual':
                            result['reason'] = 'The employer form did not send a submission request.'
                else:
                    result.update(status='dry_run_filled', reason='Filled, not submitted (dry run)')
            except PolicyBlocked:
                raise
            except ValueError as exc:
                result['reason'] = str(exc)
            except PlaywrightError:
                result['reason'] = 'Unexpected employer redirect.' if redirected else 'Employer form unavailable or browser control timed out.'
            finally:
                result['final_url'] = page.url.replace(code, '[redacted]') if code else page.url
                armed = False
                if result['status'] == 'submission_unconfirmed':
                    result['reason'] = UNCONFIRMED_REASON
                try:
                    # Code entry can leave the value visible even if the employer refuses it.
                    if not code or (result['status'] == 'submitted' and code not in page.locator('body').inner_text()):
                        page.screenshot(path=str(screenshot), full_page=True, timeout=12000,
                                        mask=[code_inputs(page)] if code else [])
                except PlaywrightError:
                    pass
        finally:
            try:
                (browser or context).close()
            except PlaywrightError:
                # The browser can disconnect after a dispatch, before returning the result.
                pass
    return result
