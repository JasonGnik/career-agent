"""Build web with NEXT_PUBLIC_CAREER_DESKTOP=1, then run from backend with
uv run pytest ../web/tests/test_password_recovery.py.
"""
import json
import os
import re
import socket
import threading
import time
from pathlib import Path
from uuid import UUID

import httpx
import pytest
import uvicorn
from playwright.sync_api import expect, sync_playwright

from career_agent.cloud import Supabase
from career_agent.desktop import desktop
from career_agent.hosted import create_hosted
from career_agent.store import Store

EMAIL = 'alex@example.test'
OWNER = str(UUID(int=1))
PASSWORD = 'sample reset'
WEB = Path(__file__).resolve().parents[1] / 'out'


def supabase(request):
    body = json.loads(request.content)
    if request.url.path == '/auth/v1/recover':
        if body['email'] == 'unknown@example.test':
            return httpx.Response(404, json={'error_code': 'user_not_found'})
        if body['email'] == 'limited@example.test':
            return httpx.Response(429, json={'error_code': 'over_request_rate_limit'})
        assert body == {'email': EMAIL}
        return httpx.Response(200, json={})
    if request.url.path == '/auth/v1/verify':
        assert body['type'] == 'recovery' and body['email'] == EMAIL
        if body['token'] != '012345':
            return httpx.Response(403, json={'error_code': 'otp_expired'})
        return httpx.Response(200, json=dict(access_token='fixture', expires_in=3600))
    assert request.method == 'PUT' and request.url.path == '/auth/v1/user'
    assert request.headers['authorization'] == 'Bearer fixture'
    assert body == {'password': PASSWORD}
    return httpx.Response(200, json=dict(id=OWNER, email=EMAIL))


@pytest.fixture
def page(tmp_path, monkeypatch):
    monkeypatch.setenv('CAREER_DATA_DIR', str(tmp_path / 'data'))
    monkeypatch.setenv('CAREER_ISOLATED_PROFILE', '1')
    accounts = tmp_path / 'accounts'
    Store(accounts / OWNER / 'data')
    cloud = Supabase('https://example.test', 'fixture', httpx.MockTransport(supabase))
    with socket.socket() as listener, sync_playwright() as pw:
        listener.bind(('127.0.0.1', 0))
        origin = f'http://127.0.0.1:{listener.getsockname()[1]}'
        gateway = create_hosted(accounts, origin, None, cloud, legacy=tmp_path / 'legacy', worker=False)
        app = desktop(gateway, WEB, 'fixture')
        server = uvicorn.Server(uvicorn.Config(app, access_log=False))
        thread = threading.Thread(target=server.run, kwargs={'sockets': [listener]}, daemon=True)
        thread.start()
        browser = pw.chromium.launch(headless=True)
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(.05)
            assert server.started
            page = browser.new_page(viewport=dict(width=1120, height=800),
                                    extra_http_headers={'x-career-desktop': 'fixture'})
            page.route('**/*', lambda route: route.continue_() if route.request.url.startswith(origin + '/') else route.abort())
            page.goto(origin + '/?sign-in')
            expect(page.get_by_role('button', name='Sign in', exact=True)).to_be_enabled()
            yield page
        finally:
            browser.close()
            server.should_exit = True
            thread.join(timeout=10)


def capture(page, name):
    if folder := os.getenv('RECOVERY_SCREENSHOTS'):
        page.evaluate('document.fonts.ready')
        page.screenshot(path=Path(folder) / f'{name}.png', full_page=True)


def test_reset_and_reopen(page):
    capture(page, 'after')
    email = page.get_by_label('Email', exact=True)
    email.fill(EMAIL)
    page.get_by_role('button', name='Forgot password?').click()
    expect(email).to_have_value(EMAIL)
    capture(page, 'email')
    email.press('Enter')
    code = page.get_by_label('Reset code')
    password = page.get_by_label('New password')
    expect(code).to_be_focused()
    capture(page, 'code')
    code.fill('000000')
    password.fill('short')
    password.press('Enter')
    alert = page.get_by_role('main').get_by_role('alert')
    expect(alert).to_contain_text('12 characters')
    capture(page, 'short')
    password.fill(PASSWORD)
    password.press('Enter')
    expect(alert).to_contain_text('expired')
    capture(page, 'expired')
    page.get_by_role('button', name='Resend code').click()
    expect(page.get_by_role('status')).to_contain_text('latest code')
    expect(password).to_have_value(PASSWORD)
    code.fill('012 345')
    code.press('Enter')
    signed_in = page.get_by_role('button', name=EMAIL + ' · Sign out')
    expect(signed_in).to_be_visible(timeout=20000)
    expect(page.get_by_role('link', name='Set up your search')).to_be_visible()
    capture(page, 'signed-in')
    page.reload()
    expect(signed_in).to_be_visible()


def test_change_email_and_cancel(page):
    page.get_by_role('button', name='Forgot password?').click()
    email = page.get_by_label('Email', exact=True)
    email.fill('limited@example.test')
    email.press('Enter')
    expect(page.get_by_role('main').get_by_role('alert')).to_contain_text('Wait a minute')
    capture(page, 'rate-limit')
    email.fill('unknown@example.test')
    email.press('Enter')
    expect(page.get_by_label('Reset code')).to_be_visible()
    expect(page.get_by_text(re.compile("If there's an account"))).to_be_visible()
    page.get_by_role('button', name='Change email').click()
    expect(email).to_have_value('unknown@example.test')
    email.fill(EMAIL)
    page.get_by_role('button', name='Back to sign in').click()
    expect(email).to_have_value(EMAIL)
    expect(page.get_by_label('Password', exact=True)).to_be_empty()
