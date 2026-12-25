from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from career_agent import gate_icims
from career_agent.challenge import CAPTCHA
from career_agent.generic_application import parse_deck_posting


ORIGIN = 'https://careers-example.icims.com'
JOB = ORIGIN + '/jobs/42/engineer/job'
POSTING = parse_deck_posting(JOB)


@pytest.mark.parametrize('url', [
    'https://different.icims.com/jobs/42/login',
    'https://careers-example.icims.com.other.test/jobs/42/login',
    'https://candidate@careers-example.icims.com/jobs/42/login',
    ORIGIN + '/jobs/43/login',
    ORIGIN + '/jobs/42/login?redirect=elsewhere',
    ORIGIN + '/jobs/42/login?in_iframe=1&action=submit',
    ORIGIN + '/jobs/42/%2e%2e/login',
    ORIGIN + '/jobs/42/%2Fsubmit/login',
    ORIGIN + '/jobs/42/submit',
])
def test_job_scope_excludes_another_employer_job_or_final_action(url):
    assert not gate_icims.step(url, POSTING)


@pytest.fixture(scope='module')
def browser():
    with sync_playwright() as pw, pw.chromium.launch(headless=True) as browser:
        yield browser


@pytest.mark.parametrize('document, expected', [
    ('<form><input type=email><button>Continue</button></form>', 'email address'),
    ('<input type=password>', 'candidate account'),
    ('<form id=application><input required><button>Submit</button></form>', 'another step'),
    ('<input autocomplete=one-time-code>', 'verification code'),
    ('<p>Verify you are human</p>', 'needs_captcha'),
    ('<form id=application><label>Name<input required></label><button>Submit application</button></form>', 'ready'),
])
def test_job_frame_follows_only_its_entry_and_stops_before_submission(browser, document, expected):
    destination = {'ready': 'application', 'another step': 'candidate'}.get(expected, 'login')
    target = ORIGIN + '/jobs/42/' + destination + '?in_iframe=1'
    documents = {
        JOB: f'<iframe src="{JOB}?in_iframe=1"></iframe>',
        JOB + '?in_iframe=1': f'<a href="/jobs/45/login">Apply now</a><a href="{target}">Apply for this job online</a>',
        target: document,
    }
    requests = []

    def serve(route):
        req = route.request
        requests.append((req.method, req.url))
        if req.method != 'GET' or req.url not in documents:
            return route.abort()
        return route.fulfill(content_type='text/html', body=documents[req.url])

    def stop(reason):
        raise ValueError(reason)

    def check():
        if any(frame.evaluate(CAPTCHA) for frame in page.frames):
            stop('needs_captcha')

    def fill(frame, title):
        frame.get_by_label('Name').fill('Candidate')

    def finish(frame):
        assert frame.get_by_label('Name').input_value() == 'Candidate'
        assert frame.get_by_role('button', name='Submit application').is_enabled()
        return 'ready'

    with browser.new_context(service_workers='block') as context:
        context.route('**/*', serve)
        page = context.new_page()
        page.goto(JOB)
        def handoff_walk():
            frame = page.frames[-1] if page.frames[-1] != page.main_frame else page.main_frame
            fill(frame, 'Application')
            return finish(frame)

        flow = SimpleNamespace(page=page, posting=POSTING, challenge=check, stop=stop, fill=fill,
                               finish=finish, handoff_walk=handoff_walk)
        if expected == 'ready':
            assert gate_icims.run(flow) == expected
        else:
            with pytest.raises(ValueError, match=expected):
                gate_icims.run(flow)
        assert requests == [('GET', url) for url in documents]
