import pytest
from playwright.sync_api import sync_playwright

from career_agent.workday_dom import SCAN


@pytest.mark.parametrize('keep_input', [True, False])
def test_shared_resume_and_optional_letter_slot_keeps_its_identity_after_upload(keep_input):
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
        page.locator('input').first.evaluate("""(input, keep) => {
            input.insertAdjacentHTML('afterend', '<span data-automation-id="file-upload-item-name">resume.pdf</span>');
            if (!keep) input.remove();
        }""", keep_input)
        by_id = {f['id']:f for f in page.evaluate(SCAN)}
        assert page.locator('[data-career-field=resumeUpload]').inner_text() == 'resume.pdf'
        assert by_id['resumeUpload']['required']
        assert by_id['resumeUpload']['label'] == 'Resume/CV'
        assert by_id['coverLetterUpload']['label'] == 'Cover letter'
        browser.close()


def test_checkbox_distinguishes_no_from_missing():
    from career_agent.ats_schema import FormField
    from career_agent.workday_fields import observed

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.set_content('<input type=checkbox><input type=file><p>Successfully uploaded</p>')
        checkbox = page.locator('[type=checkbox]')
        field = FormField(**page.evaluate(SCAN)[0])
        assert observed(checkbox, field) == 'No'
        checkbox.check()
        assert observed(checkbox, field) == 'Yes'
        checkbox.evaluate('e=>e.remove()')
        assert observed(checkbox, field) is None
        browser.close()


@pytest.mark.parametrize('stale', [False, True])
def test_local_selection_is_not_upload_confirmation(tmp_path, stale):
    import hashlib

    from career_agent.ats_drafting import Answer
    from career_agent.ats_schema import FormField
    from career_agent.workday_fields import observed, write_control

    path = tmp_path / 'resume.pdf'
    path.write_bytes(b'pdf')
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.set_content("""<section><h3>Resume/CV</h3><input type=file></section>
            <p>Successfully uploaded</p>""")
        if stale:
            page.locator('input').evaluate("""e => {
                e.insertAdjacentHTML('afterend', '<span hidden data-automation-id="file-upload-item-name">resume.pdf</span>');
                e.onchange = () => e.nextElementSibling.hidden = false;
            }""")
        upload = page.locator('input')
        field = FormField(**page.evaluate(SCAN)[0])
        with pytest.raises(ValueError, match='confirm'):
            write_control(upload, field, Answer(value='resume'), {'resume': path},
                          {'resume': hashlib.sha256(b'pdf').hexdigest()}, originals=False)
        assert not observed(upload, field)
        assert upload.evaluate("e => e.files.length") == (0 if stale else 1)
        browser.close()
