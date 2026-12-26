"""Show a human check in the browser that already holds the approved form."""
import os
import sys
from time import monotonic

from playwright.sync_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeout


DESKTOP_WAIT_MS = 5 * 60 * 1000
HEADLESS_CHALLENGE = 'The employer needs a human check. No browser window is available on this device.'
INSTRUCTIONS = ('Complete the security check in the browser window within 5 minutes. '
                'Leave the window open. We’ll continue automatically. You don’t need to click Submit.')


def desktop_browser():
    return os.getenv('CAREER_DESKTOP') == '1' and (
        sys.platform in ('darwin', 'win32') or bool(os.getenv('DISPLAY') or os.getenv('WAYLAND_DISPLAY')))


def set_window(page, state):
    session = page.context.new_cdp_session(page)
    try:
        window = session.send('Browser.getWindowForTarget')
        session.send('Browser.setWindowBounds', {'windowId': window['windowId'], 'bounds': {'windowState': state}})
    finally:
        session.detach()


def minimize(page):
    if desktop_browser():
        try:
            set_window(page, 'minimized')
        except PlaywrightError:
            pass


def show_challenge(page):
    try:
        set_window(page, 'normal')
    except PlaywrightError:
        pass
    try:
        page.bring_to_front()
    except PlaywrightError:
        raise ValueError('We couldn’t open the security check. Check for a receipt before trying again.') from None


def challenged(page):
    for attempt in range(3):
        try:
            return any(frame.evaluate(CAPTCHA) for frame in page.frames
                       if frame == page.main_frame or not frame.is_detached() and frame.frame_element().is_visible())
        except PlaywrightError as exc:
            if attempt == 2 or not any(msg in str(exc) for msg in ('Execution context was destroyed', 'Frame was detached')):
                raise
            page.wait_for_load_state('domcontentloaded')


def wait_for_clearance(page, timeout, *, event=None):
    deadline = monotonic() + timeout / 1000
    try:
        while challenged(page):
            if monotonic() >= deadline:
                raise PlaywrightTimeout('challenge')
            if event and event('focus_requested'):
                show_challenge(page)
            page.wait_for_timeout(350)
        if page.is_closed():
            raise PlaywrightError('closed')
    except PlaywrightTimeout:
        raise ValueError('Time ran out for the security check (CAPTCHA). Check for a receipt before trying again.') from None
    except PlaywrightError:
        raise ValueError('The browser closed during the security check. Check for a receipt before trying again.') from None


CAPTCHA = r"""() => {
    const visible = frame => frame.checkVisibility({visibilityProperty: true, opacityProperty: true})
        && frame.offsetWidth && frame.offsetHeight;
    if ([...document.querySelectorAll('iframe[src*="/recaptcha/"][src*="bframe"], iframe[title*="captcha challenge" i]')]
        .some(visible)) return true;
    // A solved checkbox can remain visible after the employer receives its response.
    if ([...document.querySelectorAll('[name="g-recaptcha-response"],[name="h-captcha-response"],[name="cf-turnstile-response"]')]
        .some(input => input.value)) return false;
    return [...document.querySelectorAll('iframe[title*="recaptcha" i]:not(.grecaptcha-badge iframe,[src*="size=invisible"]),'
        + 'iframe[src*="hcaptcha.com"][title*="checkbox" i],iframe[src*="challenges.cloudflare.com"]')].some(visible)
        || /^(?:security check|checking your browser|just a moment\.\.\.)$/im.test(document.body?.innerText || '')
        || /verify (?:that )?(?:you are|you.re) human|complete the captcha|captcha required/i.test(document.body?.innerText || '');
}"""
