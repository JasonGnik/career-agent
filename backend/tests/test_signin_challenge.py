from playwright.sync_api import sync_playwright

from career_agent import account_gate, challenge


def test_focus_and_resume_same_application_frame(monkeypatch):
    events, focused = [], []
    monkeypatch.setattr(challenge, 'desktop_browser', lambda: True)
    monkeypatch.setattr(challenge, 'show_challenge', focused.append)
    with sync_playwright() as pw, pw.chromium.launch(headless=True) as browser:
        page = browser.new_page()
        page.set_content('<input value="Keep"><iframe srcdoc="<p>Verify you are human</p>"></iframe>')
        flow = object.__new__(account_gate.Wizard)
        flow.page = page

        def report(note, **options):
            events.append(note)
            if note == 'needs_captcha':
                assert options['can_focus']
            if note == 'focus_requested':
                page.frames[1].locator('p').evaluate('e => e.remove()')
                return True

        flow.event = report
        flow.challenge()
        assert focused == [page, page]
        assert events == ['needs_captcha', 'focus_requested', 'captcha_cleared']
        assert page.locator('input').input_value() == 'Keep'
