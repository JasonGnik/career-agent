from playwright.sync_api import sync_playwright

from career_agent.workday_dom import REVIEW_ANSWER


def test_rich_review_label_matches_only_its_own_visible_answer():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        label = 'Our process is voluntary.Your choice?'
        question = ('<div><div data-automation-id="richText"><p><b>Our process is voluntary.</b></p>'
                    '<p><strong>Your choice?<abbr>*</abbr></strong></p></div></div>')
        for text, html, expected in [
            (label, question + '<div>No</div>', True),
            (label, question + '<div>Not applicable</div>', False),
            (label, question + '<div>Yes</div><div>Next question?</div><div>No</div>', False),
            (label, (question + '<div>No</div>') * 2, False),
            ('Your choice?', '<p><b>Your choice?<abbr>*</abbr></b></p><p>No</p>', True),
            ('Your choice?', '<p><b>Your choice?<abbr>*</abbr></b></p><p hidden>No</p>', False),
            ('Your choice?', '<p><b>Yourchoice?</b></p><p>No</p>', False),
        ]:
            page.set_content('<main>' + html + '</main>')
            assert page.locator('main').evaluate(REVIEW_ANSWER, dict(label=text, values=['No'])) is expected
        browser.close()
