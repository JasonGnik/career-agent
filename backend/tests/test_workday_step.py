from playwright.sync_api import sync_playwright

from career_agent import deck_workday
from career_agent.workday_dom import STEP


def test_answers_bound_to_mounted_question_page(monkeypatch):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.set_content('<h2>Application Questions</h2><div aria-busy="true">Loading</div>')

        def mount_questions(page):
            assert page.evaluate(STEP) == 'Application Questions'
            page.set_content('<div data-automation-id="applyFlowPrimaryQuestionsPage">'
                             '<h2>Application Questions</h2><textarea required></textarea></div>')

        monkeypatch.setattr(deck_workday, 'settle', mount_questions)
        step = deck_workday.ready_step(page)
        assert step == 'Application Questions 1'
        # The deck checks the current step again when the candidate returns an answer.
        assert page.evaluate(STEP) == step
        page.set_content('<div data-automation-id="applyFlowSecondaryQuestionsPage">Other questions</div>')
        assert page.evaluate(STEP) != step
        browser.close()
