"""Prepare and replay a candidate’s saved Workday draft. Authentication never enters the application readback."""
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError, sync_playwright

from .deck_answers import load_profile
from .deck_browser import dry_run_placeholder_files, submit_enabled
from .finder.profile import profile_summary
from .workday_accounts import WorkdayAccount
from .workday_dom import SCAN, STEP
from .ats_filler import _attr
from .workday_fields import fill_step, verify_attachment_names, verify_saved_step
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


def authenticate(page, guard, account, event):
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


def open_wizard(page, guard, account, event):
    entry = action(page, 'Continue Application').or_(action(page, 'Apply', 'adventureButton'))
    entry.first.click(timeout=30000)
    manual = action(page, 'Apply Manually', 'applyManually')
    page.wait_for_function(f"""() => ({STEP})() || ({VERIFY})() ||
        document.querySelector('input[type=password]') ||
        [...document.querySelectorAll('button,a')].some(b=>/^(apply manually|sign in with email|continue application)$/i.test(b.innerText.trim()))""")
    if manual.count():
        manual.click()
    authenticate(page, guard, account, event)
    for _ in range(20):
        step = page.wait_for_function(STEP, timeout=18000).json_value()
        if step.casefold() == 'my information':
            return
        back = action(page, 'Back').or_(action(page, 'Previous'))
        back.click()
        page.wait_for_function(f"prev => {{const step=({STEP})(); return step && step !== prev}}", arg=step)
    raise ValueError('Workday could not reopen the first step of the saved draft.')


def clear_reviewed_uploads(page, guard, card, step, *, replay):
    if not guard.observed_draft or replay and card.get('workday_draft_id') != guard.draft_id:
        return
    page.evaluate(SCAN)
    for row in card.get('readback', []):
        name = row.get('value')
        placeholder = row.get('sha256') and name in ('dry-run-resume.pdf', 'dry-run-cover-letter.pdf',
                                                      'dry-run-attachment.pdf')
        if row.get('step') != step or not (placeholder or replay and row.get('saved_attachment') == name and name):
            continue
        field_id = row['id'].split('/', 1)[-1]
        if row['label'] == 'Resume/CV':
            field_id = 'resumeUpload'
        slot = page.locator(_attr('data-career-upload-slot', field_id))
        item = slot.locator('[data-automation-id=file-upload-item]').filter(has=page.get_by_text(name, exact=True))
        if replay and (slot.count() != 1 or item.count() != 1):
            raise ValueError('Workday saved attachment changed since review.')
        if item.count() == 1:
            guard.replacing_attachment = True
            try:
                item.locator('[data-automation-id=delete-file]').click()
                item.wait_for(state='detached')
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


def submit_review(page, guard, card, rows, text, result):
    if not guard.observed_draft or guard.draft_id != card.get('workday_draft_id'):
        raise ValueError('Workday saved draft identity changed.')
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


def fill_workday(store, scope, card, form, screenshot, event):
    root = store.app_path.parent
    profile, _, cfg = load_profile(store, scope)
    facts = profile_summary(store, scope)['facts']
    account = WorkdayAccount(root, urlsplit(card['job']['employer_url']).hostname, profile.get('email'))
    screenshot.parent.mkdir(parents=True, exist_ok=True)
    replay = card['status'] == 'filling'
    live = bool(replay and card.get('authorized_submit') and submit_enabled())
    if replay and card.get('authorized_submit') and not live:
        raise ValueError('Live submission was disabled after approval.')
    placeholders = not live and dry_run_placeholder_files()
    captured, answers = {}, {}
    verifying = False
    verified = set()
    result = dict(status='needs_manual', reason='', readback=[], submit_clicked=False,
                  attachment_mode='original' if live else 'placeholder' if placeholders else 'skipped')
    with TemporaryDirectory(dir=screenshot.parent) as tmp, sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        try:
            context = browser.new_context(service_workers='block', accept_downloads=False)
            page = context.new_page()
            page.set_default_timeout(8000)
            guard = WorkdayGuard(context, page, form, card.get('workday_draft_id'))
            try:
                response = page.goto(form.apply_url, wait_until='domcontentloaded', timeout=30000)
                if not response or response.status >= 400:
                    raise ValueError('Workday posting is unavailable.')
                open_wizard(page, guard, account, event)
                for number in range(1, 41 if live else 21):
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
                        page.screenshot(path=str(shot), full_page=True)
                        page.screenshot(path=str(screenshot), full_page=True)
                        if not captured or not guard.saved_sections or guard.failed_sections:
                            raise ValueError('Workday saved draft could not be verified.')
                        if replay and set(captured) != {f.id for f in form.fields}:
                            raise ValueError('Workday questions changed since review.')
                        if live and not verifying:
                            # A step can advance even when Workday retained the previous answer.
                            # Discard client state and inspect the persisted draft on a fresh page load.
                            verifying = True
                            page.goto(form.apply_url, wait_until='domcontentloaded', timeout=30000)
                            open_wizard(page, guard, account, event)
                            continue
                        verify_attachment_names(page, [r['value'] for r in result['readback']
                                                       if r.get('sha256') or r.get('saved_attachment')])
                        guard.locked = True
                        if live:
                            if verified != set(captured):
                                raise ValueError('Workday could not verify every saved answer.')
                            submit_review(page, guard, card, result['readback'], text, result)
                        elif replay:
                            result.update(status='dry_run_filled', reason='Reached Workday Review; not submitted (dry run)')
                        else:
                            resumes = [f for f in captured.values() if f.file_upload and re.search(
                                r'resume|résumé|\bcv\b', f.name + ' ' + f.label, re.I)]
                            if not resumes:
                                raise ValueError('Workday did not expose a resume upload slot in the saved draft.')
                            if not any(answers[f.id]['value'] for f in resumes):
                                for f in resumes:
                                    answers[f.id]['needs_review'] = True
                                result.update(status='needs_input', reason='Choose a resume to complete Workday preparation.')
                            else:
                                result.update(status='ready', workday_reviewed=True)
                        break
                    settle(page)
                    next_button = action(page, 'Save and Continue').or_(action(page, 'Next'))
                    next_button.wait_for()
                    if verifying:
                        verified.update(verify_saved_step(page, step, form, card))
                        advance_step(page, next_button, step)
                        continue
                    clear_reviewed_uploads(page, guard, card, step, replay=live)
                    folder = Path(tmp) / str(number)
                    folder.mkdir()
                    rows, gaps, fields, step_answers = fill_step(page, form, step, store, scope, card,
                        profile, cfg, facts, folder, placeholders, originals=live)
                    captured.update({f.id: f for f in fields})
                    answers.update(step_answers)
                    for row in rows:
                        row['id'] = f"{number}/{row['id']}"
                    result['readback'].extend(rows)
                    page.screenshot(path=str(shot), full_page=True)
                    if gaps:
                        if not live and not placeholders and any(f.file_upload for f in gaps):
                            raise ValueError('Workday requires an attachment and dry-run uploads are disabled.')
                        if not replay and all(f.type != 'unsupported' for f in gaps):
                            result['status'] = 'needs_input'
                        raise ValueError('Workday needs answers: ' + ', '.join(f.label for f in gaps))
                    advance_step(page, next_button, step)
                else:
                    raise ValueError('Workday wizard exceeded its step limit.')
            except ValueError as exc:
                result['reason'] = str(exc) if type(exc) is ValueError else 'Workday form could not be read.'
            except PlaywrightError:
                if result['status'] != 'verification_pending':
                    result['reason'] = 'Workday could not verify the next control or step.'
            finally:
                if not replay:
                    result.update(form=form.model_copy(update={'fields': list(captured.values())}).model_dump(),
                                  answers=answers, workday_draft_id=guard.draft_id)
                try:
                    page.screenshot(path=str(screenshot), full_page=True, timeout=12000)
                except PlaywrightError:
                    pass
        finally:
            browser.close()
    return result
