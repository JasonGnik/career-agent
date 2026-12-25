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
