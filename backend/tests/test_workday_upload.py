from playwright.sync_api import sync_playwright

from career_agent.workday_dom import SCAN


def test_shared_resume_and_optional_letter_slot_keeps_its_identity_after_upload():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.set_content("""
            <section><h3>Resume/CV and Cover Letter (if applicable)</h3>
                <div data-automation-id="formField-files">
                    <label>Upload a file (5MB max)*<input type="file"></label>
                </div>
            </section>
            <section><h3>Cover Letter</h3>
                <div data-automation-id="formField-coverLetter"><input type="file"></div>
            </section>
        """)
        assert [f['id'] for f in page.evaluate(SCAN)] == ['resumeUpload', 'coverLetterUpload']
        page.locator('input').first.evaluate("""input => {
            input.outerHTML = '<span data-automation-id="file-upload-item-name">resume.pdf</span>'
        }""")
        by_id = {f['id']:f for f in page.evaluate(SCAN)}
        assert by_id['resumeUpload']['required']
        assert by_id['resumeUpload']['label'] == 'Resume/CV'
        assert by_id['coverLetterUpload']['label'] == 'Cover letter'
        browser.close()
