import pytest

from career_agent import deck_browser
from career_agent.ats_drafting import Draft
from career_agent.ats_schema import parse_posting
from career_agent.deck_offline import fixture_schema, local_form


@pytest.fixture
def dry_run(tmp_path, monkeypatch):
    def run(challenge, on_pause=None, *, trigger='input'):
        pages = []
        events = []

        def open_browser(pw, *, live, proxy=None):
            assert not live
            browser = pw.chromium.launch(headless=True)
            context = browser.new_context()
            context.add_init_script(f"""document.addEventListener('{trigger}', () => {{
                document.body.insertAdjacentHTML('beforeend', '{challenge}')
            }}, {{once: true}})""")
            context.on('page', lambda page: pages.append(page))
            return browser, context

        def event(note, **kwargs):
            events.append(note)
            if note == 'needs_captcha' and on_pause:
                if trigger == 'input':
                    assert pages[0].locator('#first').input_value() == 'Example'
                on_pause(pages[0])

        monkeypatch.setattr(deck_browser, 'open_browser', open_browser)
        form = fixture_schema(parse_posting('https://job-boards.greenhouse.io/example/jobs/1'))
        draft = Draft(answers={'first': {'value': 'Example'}, 'resume': {'value': None}},
                      field_coverage=1, required_fields=1, answered_required=1)
        with local_form() as (url, activity):
            form.apply_url = url
            result = deck_browser.fill_approved(form, draft, {}, {}, 'Example Studio', tmp_path/'shot.png', event=event)
            assert not activity and not result['submit_clicked']
        assert len(pages) == 1
        return result, events

    return run


def test_captcha_pauses_then_resumes_same_form(dry_run):
    result, events = dry_run('<iframe title="reCAPTCHA challenge"></iframe>',
                             lambda page: page.evaluate("setTimeout(() => document.querySelector('iframe').remove(), 150)"))
    assert events == ['needs_captcha', 'captcha_cleared']
    assert result['status'] == 'dry_run_filled'
    assert result['readback'][0]['value'] == 'Example'


def test_readback_catches_edits_during_pause(dry_run):
    def change_answer(page):
        page.locator('#first').fill('Changed')
        page.locator('p').evaluate('el => el.remove()')

    result, events = dry_run('<p>Complete the CAPTCHA</p>', change_answer)
    assert events == ['needs_captcha', 'captcha_cleared']
    assert result['status'] == 'needs_manual'
    assert result['readback'][0]['status'] == 'mismatch'


def test_headless_challenge_stops_without_clearance(dry_run, monkeypatch):
    monkeypatch.setattr(deck_browser, 'CHALLENGE_WAIT_S', 0.5)
    result, events = dry_run('<p>Verify you are human</p>')
    assert events == ['needs_captcha']
    assert result['status'] == 'needs_manual'
    assert 'CAPTCHA' in result['reason']


def test_invisible_badge_does_not_pause(dry_run):
    result, events = dry_run('<div class="grecaptcha-badge"><iframe title="reCAPTCHA"></iframe></div>')
    assert not events
    assert result['status'] == 'dry_run_filled'


def test_challenge_on_forbidden_response(dry_run, monkeypatch):
    from http.server import BaseHTTPRequestHandler

    respond = BaseHTTPRequestHandler.send_response
    monkeypatch.setattr(BaseHTTPRequestHandler, 'send_response', lambda self, code: respond(self, 403))
    result, events = dry_run('<p>Security check</p>', lambda page: page.locator('p').evaluate('el => el.remove()'),
                             trigger='DOMContentLoaded')
    assert events == ['needs_captcha', 'captcha_cleared']
    assert result['status'] == 'dry_run_filled'
    result, events = dry_run('', trigger='DOMContentLoaded')
    assert not events
    assert result['status'] == 'needs_manual'


def test_solved_checkbox_can_remain_visible(dry_run):
    challenge = '<iframe title="reCAPTCHA"></iframe><textarea name="g-recaptcha-response" hidden></textarea>'
    result, events = dry_run(challenge, lambda page: page.locator('textarea').evaluate("el => el.value = 'fixture'"))
    assert events == ['needs_captcha', 'captcha_cleared']
    assert result['status'] == 'dry_run_filled'
