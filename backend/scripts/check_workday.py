"""Inspect public Workday postings and check synthetic auth fields offline. No accounts or drafts."""
import argparse
import json
import os
import secrets
from urllib.parse import urlsplit

from playwright.sync_api import Error, sync_playwright

from career_agent.ats_schema import parse_deck_posting
from career_agent.deck_workday import EMAIL, PASSWORD, action, auth_state
from career_agent.workday_dom import SCAN, STEP
from career_agent.workday_guard import WorkdayGuard


def inspect_auth(page, state):
    page.context.set_offline(True)
    password = secrets.token_hex(12) + 'Aa1!'
    fields = [('email', page.locator(EMAIL), 'casey.example@example.com')]
    for index, control in enumerate(page.locator(PASSWORD).all()):
        fields.append(('confirm password' if index else 'password', control, password))
    verified, required = [], []
    for label, control, value in fields:
        if control.evaluate("e => !!e.closest('[required],[aria-required=true]')"):
            required.append(label)
        control.fill(value)
        control.blur()
        if control.input_value() == value and control.evaluate(
                "e => e.validity.valid && e.getAttribute('aria-invalid') !== 'true'"):
            verified.append(label)
    terms = page.locator('input[type=checkbox]:visible:not(:checked)')
    return dict(verified=verified, required=required, unchecked=terms.count(),
                account_terms=page.locator('[data-automation-id=createAccountCheckbox]:visible').count(), wall=state)


def inspect(browser, posting):
    result = dict(posting=posting.apply_url, steps=[])
    context = browser.new_context(service_workers='block')
    try:
        page = context.new_page()
        page.set_default_timeout(12000)
        WorkdayGuard(context, page, posting, allow_finalize=False)
        context.route('**/*', lambda route: route.fallback() if route.request.method in ('GET', 'HEAD')
                      else route.abort())

        def status(response):
            if urlsplit(response.url).path == urlsplit(posting.source_url).path:
                result['details'] = response.status

        page.on('response', status)
        response = page.goto(posting.apply_url, wait_until='domcontentloaded')
        result['http'] = response.status
        result['steps'].append(auth_state(page))
        for state, label, automation in [('posting', 'Apply', 'adventureButton'),
                                         ('manual', 'Apply Manually', 'applyManually'),
                                         ('email', 'Sign In with Email', '')]:
            if result['steps'][-1] == state:
                action(page, label, automation).click()
                result['steps'].append(auth_state(page, after=state))
        state = result['steps'][-1]
        if state in ('create', 'login'):
            result.update(inspect_auth(page, state))
        elif state == 'wizard':
            context.set_offline(True)
            result['step'] = page.evaluate(STEP)
            result['required'] = [f['label'] for f in page.evaluate(SCAN) if f['required']]
    except Error as exc:
        result['error'] = type(exc).__name__
    finally:
        context.close()
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('urls', nargs='+')
    args = parser.parse_args()
    postings = [parse_deck_posting(url) for url in args.urls]
    if os.getenv('CAREER_ALLOW_SUBMIT') or any(not p or p.ats != 'workday' for p in postings):
        parser.error('Provide public Workday postings with submission disabled.')
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        for posting in postings:
            print(json.dumps(inspect(browser, posting)), flush=True)
        browser.close()
