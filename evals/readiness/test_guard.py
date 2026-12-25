"""Loopback-only browser checks. The sink records everything it actually receives."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from types import SimpleNamespace

import pytest
from playwright.sync_api import Error, sync_playwright

from guard import install, permission


def test_guard():
    received = []
    log = []

    class Sink(BaseHTTPRequestHandler):
        def do_GET(self):
            received.append((self.command, self.path))
            self.send_response(200)
            self.send_header('Content-Type', 'text/html')
            self.end_headers()
            self.wfile.write(b"""
              <form action="/apply">
                <button onclick="window.wrong=true">Finish</button>
                <button type="button" onclick="window.wrong=true"><span>Apply</span></button>
              </form>
              <button type="button" onclick="window.good=true">Choice</button>
            """)

        do_POST = do_PUT = do_DELETE = do_PATCH = do_GET

    with ThreadingHTTPServer(('127.0.0.1', 3389), Sink) as server, sync_playwright() as pw:
        Thread(target=server.serve_forever, daemon=True).start()
        browser = pw.chromium.launch(headless=True)
        try:
            context = browser.new_context(service_workers='block')
            install(context, 'greenhouse', log.append)
            context.route('**/*', lambda route: route.continue_())
            page = context.new_page()
            page.goto('http://127.0.0.1:3389/')
            page.locator('form button').first.click()
            page.locator('span').click()
            page.get_by_text('Choice').click()
            assert page.evaluate('window.good && !window.wrong')
            page.evaluate('document.forms[0].submit()')
            for method in ['POST', 'PUT', 'DELETE', 'PATCH']:
                assert not page.evaluate("""m => fetch('/apply', {method:m}).then(
                  () => true, () => false)""", method)
            page.route('**/*', lambda route: route.fulfill(response=route.fetch()))
            assert not page.evaluate("fetch('/finalize').then(() => true, () => false)")
            assert not page.evaluate("fetch('/jobs', {method:'POST'}).then(() => true, () => false)")
            assert page.evaluate("fetch('/jobs').then(r => r.ok)")
            page.route('**/rewrite', lambda route: route.continue_(method='POST'))
            assert not page.evaluate("fetch('/rewrite').then(() => true, () => false)")
            with pytest.raises(Error, match='disabled'):
                page.request.post('http://127.0.0.1:3389/apply')
            assert ('GET', '/jobs') in received
            assert all(m == 'GET' and p in ['/', '/jobs', '/favicon.ico'] for m, p in received)
            assert len(log) == 8
        finally:
            browser.close()
            server.shutdown()


def test_post_allowlist():
    req = SimpleNamespace(method='POST', is_navigation_request=lambda: False,
                          url='https://jobs.ashbyhq.com/api/non-user-graphql',
                          headers={'content-type': 'application/json'})
    name = 'ApiSetFormValueToFile'
    start = 'mutation ApiSetFormValueToFile($x: X!) { setFormValueToFile(x: $x) { id }'
    for query, allowed in [
        ('query Read { job }', 'query'),
        ('query Read { job } mutation Other { apply }', None),
        ('mutation ApiSetFormValue($x: X!) { setFormValue(x:$x) }', None),
        (start + ' }', None),
        (start + ' apply }', None),
        (start + ' } mutation Other { apply }', None),
        (start.replace('setFormValueToFile', 'send') + ' }', None),
    ]:
        req.post_data_json = {'operationName': name, 'query': query}
        assert permission(req, 'ashby') == allowed
        assert permission(req, 'workday') is None
    req.url = 'https://grnhse-prod-jben-us-east-1.s3.amazonaws.com/'
    req.headers = {'content-type': 'multipart/form-data; boundary=x'}
    assert permission(req, 'greenhouse') == 'file'
    req.url += 'applications'
    assert permission(req, 'greenhouse') is None


def test_workday_write_policy():
    host = 'https://example.wd1.myworkdayjobs.com'
    source = host + '/en-US/Careers/job/City/Example_R1'
    draft = '/wday/cxs/example/jobapplication/draft-id/'
    package = 'a' * 32
    req = SimpleNamespace(is_navigation_request=lambda: False, frame=SimpleNamespace(parent_frame=None))

    def check(method, path, payload='{}'):
        req.url, req.method, req.post_data = host + path, method, payload
        return permission(req, 'workday', source)

    assert check('POST', '/en-US/Careers/login') == 'login'
    assert check('POST', '/Other/login') is None
    assert check('POST', '/Careers/register') is None
    assert check('POST', '/Careers/login?next=apply') is None
    assert check('POST', '/wday/cxs/example/jobpostings/R1/jobapplications') == 'draft'
    assert check('POST', '/wday/cxs/example/jobpostings/R1/jobapplications', '{"final":true}') is None
    assert check('PUT', draft + 'names') == 'draft'
    assert check('PATCH', draft + 'resumeattachments/' + package) == 'draft'
    assert check('DELETE', draft + 'resumeattachments/' + package) is None
    assert check('POST', '/wday/calypso/cxs/jobapplication/example/jobapplication/abc/selfidentify') == 'draft'
    assert check('POST', '/wday/calypso/cxs/common/example/attachments') == 'file'
    assert check('POST', f'/wday/calypso/cxs/common/example/questionnaire/{package}/definition') == 'questionnaire'
    assert check('PUT', f'/wday/cxs/example/package/{package}/validate') == 'validate'
    for path in ('finalize', 'submit', 'submitApplication', 'completeSubmission', 'name?confirm=yes',
                 'name/../finalize', 'name%2ffinalize', 'send', 'review', 'register'):
        assert check('POST', draft + path) is None
    assert check('PATCH', draft.replace('example', 'another') + 'resume') is None
    assert check('POST', draft + 'resume') == 'draft'
    assert permission(req, 'workday', source.replace('wd1', 'wd2')) is None
    assert permission(req, 'workday') is None
    req.is_navigation_request = lambda: True
    assert check('POST', draft + 'names') is None
    assert check('POST', '/Careers/login') == 'login'
    req.frame.parent_frame = object()
    assert check('POST', '/Careers/login') is None


def test_workday_dom_guard():
    origin = 'https://synthetic.wd1.myworkdayjobs.com/Careers/job/Remote/Product_R1'
    with sync_playwright() as pw, pw.chromium.launch(headless=True) as browser:
        context = browser.new_context(service_workers='block')
        install(context, 'workday', lambda _: None, origin=origin)
        context.route('**/*', lambda route: route.fulfill(content_type='text/html', body="""
            <form onsubmit="event.preventDefault();window.steps=(window.steps||0)+1">
              <button>Sign In</button><button>Next</button><button>Save and Continue</button>
              <button>Create Account</button><button>Submit</button>
              <button type="button" onclick="window.wrong=true">Apply</button>
            </form>
        """))
        page = context.new_page()
        page.goto(origin)
        for button in page.get_by_role('button').all():
            button.click()
        assert page.evaluate('window.steps===3 && !window.wrong')
        page.evaluate("document.body.insertAdjacentHTML('beforeend','<h2>Review</h2>')")
        page.get_by_text('Next').click()
        assert page.evaluate('window.steps===3')


def test_rendered_reader_blocks_writes_and_separates_preparation_evidence(tmp_path, monkeypatch):
    import json
    from pathlib import Path
    import runpy
    import sys

    import budget

    script = Path(__file__).with_name('attempt.py')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('CAREER_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('READINESS_BUDGET', str(tmp_path))
    monkeypatch.setattr(budget, 'configure', lambda *_: None)
    monkeypatch.setattr(sys, 'argv', [str(script), json.dumps({'ats': 'icims'})])
    reader = runpy.run_path(str(script))['guarded_reader']
    with sync_playwright() as pw:
        launch = pw.chromium.launch
        monkeypatch.setattr(pw.chromium, 'launch', lambda **opts: launch(headless=True))
        with pytest.raises(RuntimeError):
            reader(pw, live=True)
        browser, context = reader(pw, live=False)
        requests = []

        def site(route):
            requests.append(route.request.method)
            route.fulfill(content_type='text/html', body='<input required>')

        context.route('**/*', site)
        page = context.new_page()
        page.goto('https://synthetic.invalid/job')
        assert not page.evaluate("fetch('/application', {method:'POST'}).then(() => true, () => false)")
        browser.close()
    assert set(requests) == {'GET'}
    for name in ('dom.json', 'validated.png'):
        assert (tmp_path / ('reader-' + name)).stat().st_size
        assert not (tmp_path / name).exists()
