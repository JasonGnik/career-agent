"""Drive one approved Workday application on a single browser page. Authentication never enters the application readback."""
import hashlib
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError, sync_playwright

from .deck_answers import load_profile
from .deck_browser import dry_run_placeholder_files, submit_enabled
from .finder.profile import profile_summary
from .workday_accounts import WorkdayAccount
from .workday_dom import REVIEW_ANSWER, SCAN, STEP
from .workday_fields import fill_step, verify_attachment_names
from .workday_guard import WorkdayGuard


VERIFY = r"""() => /(?:verify|confirm|activate) (?:your |the )?(?:email(?: address)?|account)\b|check (?:your )?(?:email|inbox|spam folder)|(?:verification|activation) (?:link|email)|(?:email|link) (?:has been |was )?sent to you|account (?:may )?need[s]? verification/i.test(document.body?.innerText || '')"""
PASSWORD = 'input[type=password]:visible'
EMAIL = 'input[type=email]:visible,input[data-automation-id=email]:visible,[data-automation-id=email] input:visible'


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


def auth_state(page, *, after='', timeout=18000):
    state = f"""() => {{
        if (({VERIFY})()) return 'verify';
        if (({STEP})()) return 'wizard';
        const visible=e=>!!e.getClientRects().length;
        const passwords=[...document.querySelectorAll('input[type=password]')].filter(visible).length;
        if (passwords) return passwords > 1 ? 'create' : 'login';
        const buttons=[...document.querySelectorAll('button,a,[role=button]')].filter(visible);
        if (buttons.some(b=>/^sign in with email$/i.test(b.innerText.trim()))) return 'email';
        if (buttons.some(b=>/^continue application$/i.test(b.innerText.trim()))) return 'resume';
        return '';
    }}"""
    handle = page.wait_for_function(f"""prev => {{const state=({state})();return state !== prev && state}}""",
                                    arg=after, timeout=timeout)
    return handle.json_value()


def authenticate(page, guard, account, event, *, allow_registration=False):
    state = auth_state(page)
    if state == 'wizard':
        return
    exists = account.exists()
    for _ in range(6):
        if state in ('verify', 'wizard', 'resume'):
            break
        if state == 'email':
            action(page, 'Sign In with Email').click()
            state = auth_state(page, after=state)
            continue
        if not exists and not allow_registration:
            raise ValueError('Workday requires an employer account. Continue on the employer site.')
        creating = not exists
        desired = 'create' if creating else 'login'
        if state != desired:
            label, automation = ('Create Account', 'createAccountLink') if creating else ('Sign In', 'signInLink')
            action(page, label, automation).click()
            state = auth_state(page, after=state)
            continue
        email = page.locator(EMAIL)
        email.fill(account.email)
        email.press('Tab')
        controls = page.locator(PASSWORD).all()
        account.fill_password(controls, creating=creating)
        if creating:
            terms = page.locator('input[data-automation-id=createAccountCheckbox], '
                                 '[data-automation-id=createAccountCheckbox] input[type=checkbox]').or_(
                page.get_by_role('checkbox', name=re.compile(r'terms|privacy (?:policy|notice)', re.I))
                .and_(page.locator('[required],[aria-required=true]')))
            for checkbox in terms.all():
                if checkbox.is_visible():
                    checkbox.check()
        guard.auth_action = 'register' if creating else 'login'
        try:
            label, automation = ('Create Account','createAccountSubmitButton') if creating else ('Sign In','signInSubmitButton')
            # Workday sometimes swallows the first click on its overlay. Re-click only while no auth request
            # has left the browser, so an account is never registered twice.
            sent = guard.auth_posts
            for _attempt in range(3):
                action(page, label, automation).click()
                for _ in range(16):
                    if guard.auth_posts != sent:
                        break
                    page.wait_for_timeout(500)
                if guard.auth_posts != sent:
                    break
            state = auth_state(page, after=state)
        except PlaywrightError:
            account.mark('failed')
            raise ValueError('Workday account authentication was not confirmed.') from None
        finally:
            guard.auth_action = None
        if creating and state in ('verify', 'wizard', 'login', 'resume'):
            account.mark('created')
            event('account_created')
            exists = True
        elif not creating and state not in ('verify', 'wizard', 'resume'):
            break
    if state == 'verify':
        if exists:
            account.mark('needs_email_verification')
        event('needs_email_verification')
        raise ValueError(f'Workday account needs email verification ({account.host})')
    if state not in ('resume','wizard'):
        if exists:
            account.mark('failed')
        raise ValueError('Workday account sign-in needs manual attention.')
    if exists:
        account.mark('signed_in')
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


def open_wizard(page, guard, account, event, *, allow_registration=False):
    entry = action(page, 'Continue Application').or_(action(page, 'Apply', 'adventureButton'))
    entry.first.click(timeout=30000)
    manual = action(page, 'Apply Manually', 'applyManually')
    page.wait_for_function(f"""() => ({STEP})() || ({VERIFY})() ||
        document.querySelector('input[type=password]') ||
        [...document.querySelectorAll('button,a')].some(b=>/^(apply manually|sign in with email|continue application)$/i.test(b.innerText.trim()))""")
    if manual.count():
        manual.click()
    if allow_registration:  # The local fixture exercises the account flow.
        with account.signing_in():
            authenticate(page, guard, account, event, allow_registration=True)
    elif auth_state(page) != 'wizard':
        raise ValueError('Workday requires an employer account. Continue on the employer site.')
    for _ in range(20):
        step = page.wait_for_function(STEP, timeout=18000).json_value()
        if step.casefold() == 'my information':
            return
        back = action(page, 'Back').or_(action(page, 'Previous'))
        back.click()
        page.wait_for_function(f"prev => {{const step=({STEP})(); return step && step !== prev}}", arg=step)
    raise ValueError('Workday did not expose the first application step.')


def replace_existing_resume(page, guard):
    page.evaluate(SCAN)
    items = page.locator('[data-career-upload-slot="resumeUpload"] [data-automation-id=file-upload-item]:visible')
    if items.count() == 1:
        guard.replacing_attachment = True
        try:
            items.locator('[data-automation-id=delete-file]').click()
            items.wait_for(state='detached')
        finally:
            guard.replacing_attachment = False


def advance_step(page, button, step):
    advanced = f'prev => {{const next=({STEP})();return next && next !== prev}}'
    button.click()
    try:
        page.wait_for_function(advanced, arg=step, timeout=16000)
    except PlaywrightError:
        settle(page)
        if page.evaluate(STEP) == step:
            button.click()
        page.wait_for_function(advanced, arg=step, timeout=16000)


def submit_review(page, guard, rows, text, result):
    if not guard.observed_draft:
        raise ValueError('Workday application identity could not be verified.')
    resume = [r for r in rows if r.get('sha256') and re.search(r'resume|résumé|\bcv\b', r['label'], re.I)]
    if not resume or not all(r['value'] in text for r in resume):
        raise ValueError('Workday Review did not show the approved resume.')
    button = action(page, 'Submit')
    if button.count() != 1 or not button.is_enabled() or not submit_enabled():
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
        page.wait_for_timeout(250)


def fill_workday(store, scope, card, form, screenshot, event, await_answer, *, allow_registration=False):
    root = store.app_path.parent
    profile, files, cfg = load_profile(store, scope)
    facts = profile_summary(store, scope)['facts']
    account = WorkdayAccount(root, urlsplit(card['job']['employer_url']).hostname, profile.get('email'))
    screenshot.parent.mkdir(parents=True, exist_ok=True)
    if card['status'] != 'filling' or not card.get('accepted_at'):
        raise ValueError('Workday requires approval before opening an application.')
    live = bool(card.get('authorized_submit'))
    if live and not submit_enabled():
        raise ValueError('Live submission was disabled after approval.')
    if not card.get('offline') and not live:
        raise ValueError('Enable live submission before starting a Workday application.')
    card = {**card, 'files':files, 'hashes':{k:hashlib.sha256(Path(v).read_bytes()).hexdigest() for k,v in files.items()}}
    placeholders = not live and dry_run_placeholder_files()
    result = dict(status='needs_manual', reason='', readback=[], submit_clicked=False,
                  attachment_mode='original' if live else 'placeholder' if placeholders else 'skipped')
    with TemporaryDirectory(dir=screenshot.parent) as tmp, sync_playwright() as pw:
        desktop = os.getenv('DISPLAY') or os.getenv('WAYLAND_DISPLAY')
        headed = bool(live and desktop)
        # A background application tab still needs compositor frames for Workday's controls.
        flags = ['--disable-gpu', '--disable-gpu-vsync', '--disable-frame-rate-limit'] if headed else []
        browser = pw.chromium.launch(headless=not headed, args=flags)
        try:
            context = browser.new_context(service_workers='block', accept_downloads=False)
            page = context.new_page()
            page.set_default_timeout(8000)
            screenshots_available = True

            def capture(path):
                nonlocal screenshots_available
                if screenshots_available:
                    try:
                        page.screenshot(path=str(path), full_page=True, timeout=2000)
                        return True
                    except PlaywrightError:
                        # Some virtual displays render the form but cannot capture the surface.
                        screenshots_available = False
                return False

            guard = WorkdayGuard(context, page, form)
            try:
                response = page.goto(form.apply_url, wait_until='domcontentloaded', timeout=30000)
                if not response:
                    raise ValueError('Workday posting is unavailable.')
                if response.status >= 400:
                    raise ValueError(f'Workday posting returned HTTP {response.status} after approval.')
                open_wizard(page, guard, account, event, allow_registration=allow_registration)
                for number in range(1, 21):
                    step = page.wait_for_function(STEP, timeout=18000).json_value()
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
                        except PlaywrightError:
                            raise ValueError('Workday Review did not finish loading.') from None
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
                        if not guard.saved_sections or guard.failed_sections:
                            raise ValueError('Workday did not accept an application step.')
                        for row in result['readback']:
                            if row.get('candidate_answer'):
                                values = row['value'] if isinstance(row['value'], list) else [row['value']]
                                if not body.evaluate(REVIEW_ANSWER, {'label':row['label'], 'values':values}):
                                    raise ValueError('Workday Review did not show your answer to ' + row['label'])
                        verify_attachment_names(page, [r['value'] for r in result['readback'] if r.get('sha256')])
                        guard.locked = True
                        if live:
                            submit_review(page, guard, result['readback'], text, result)
                        else:
                            result.update(status='dry_run_filled', reason='Reached Workday Review in the offline fixture.')
                        break
                    settle(page)
                    next_button = action(page, 'Save and Continue').or_(action(page, 'Next'))
                    next_button.wait_for()
                    folder = Path(tmp) / str(number)
                    folder.mkdir()
                    if live:
                        replace_existing_resume(page, guard)
                    written = {}
                    candidate_answers = set()
                    while True:
                        with TemporaryDirectory(dir=folder) as attempt:
                            rows, gaps, fields, answers = fill_step(page, form, step, store, scope, card,
                                profile, cfg, facts, Path(attempt), placeholders, originals=live, written=written)
                        if not gaps:
                            break
                        if not live and not placeholders and any(f.file_upload for f in gaps):
                            raise ValueError('Workday requires an attachment and dry-run uploads are disabled.')
                        gap_ids = {step + '/' + f.id for f in gaps}
                        pending = [f.model_copy(update={'required':True}) for f in fields if f.id in gap_ids]
                        for key in gap_ids:
                            if answers[key]['source'] not in ('requirement proposal', 'experience draft',
                                                              'eligibility proposal', 'workplace proposal'):
                                answers[key]['value'] = None
                        card = await_answer(page, step, card, pending, {key:answers[key] for key in gap_ids})
                        candidate_answers.update(gap_ids)
                    for row in rows:
                        row['candidate_answer'] = step + '/' + row['id'] in candidate_answers
                        row['id'] = f"{number}/{row['id']}"
                    result['readback'].extend(rows)
                    capture(shot)
                    advance_step(page, next_button, step)
                else:
                    raise ValueError('Workday wizard exceeded its step limit.')
            except ValueError as exc:
                result['reason'] = str(exc) if type(exc) is ValueError else 'Workday form could not be read.'
            except PlaywrightError:
                if guard.sent:
                    result['submit_clicked'] = True
                if result['status'] != 'verification_pending':
                    result['reason'] = 'Workday could not verify the next control or step.'
            finally:
                result['screenshot_captured'] = capture(screenshot)
        finally:
            browser.close()
    return result
