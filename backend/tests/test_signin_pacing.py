from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from career_agent import signin_pacing as pacing


def test_honor_tenant_limit_across_workers(tmp_path, monkeypatch):
    clock = [100.]
    monkeypatch.setattr(pacing, 'time', lambda: clock[0])
    monkeypatch.setattr(pacing, 'sleep', lambda delay: clock.append(clock.pop() + delay))
    url = 'https://example.invalid/jobs/1'
    with sync_playwright() as pw, pw.chromium.launch() as browser:
        page = browser.new_page()
        calls = []

        def respond(route):
            calls.append((route.request.method, clock[0]))
            if len(calls) < 3:
                return route.fulfill(status=429, headers={'Retry-After': '7'}, body='Wait')
            route.fulfill(status=200, body='Ready')

        page.route('**/*', respond)
        pace = pacing.SignInPace(tmp_path, 'example.invalid')
        page.on('response', pace.observe)
        assert pace.open(page, url).ok
        assert calls == [('GET', 100), ('GET', 107), ('GET', 117)]
        pace.observe(SimpleNamespace(status=429, url=url, request=SimpleNamespace(resource_type='xhr'),
                                     headers={'retry-after': 'Thu, 01 Jan 1970 00:05:00 GMT'}))
        with pytest.raises(ValueError, match='183 seconds'):
            pacing.SignInPace(tmp_path, 'example.invalid').open(page, url)
        assert len(calls) == 3
        assert pacing.SignInPace(tmp_path, 'other.invalid').reserve() == 0
