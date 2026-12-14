"""Offline Greenhouse attachment checks at the deck's final readback boundary."""
import hashlib

import pytest
from playwright.sync_api import sync_playwright

from career_agent.ats_drafting import Draft
from career_agent.ats_filler import fill_fields, readback
from career_agent.ats_schema import parse_posting
from career_agent.deck_browser import upload_error, verified_fields
from career_agent.deck_offline import fixture_with_letter


HTML = """
<form id="application-form">
  <div class="file-upload" data-allow-s3="true">
    <label for="resume">Resume/CV *</label>
    <input type="file" id="resume" name="resume" accept=".pdf">
  </div>
  <div class="file-upload" data-allow-s3="true">
    <label for="cover_letter">Cover Letter</label>
    <input type="file" id="cover_letter" name="cover_letter" accept=".pdf">
  </div>
</form>
<script>
fetch('/uncacheable_attributes/presigned_fields').then(response => response.json());
const cv = document.querySelector('#resume');
const letter = document.querySelector('#cover_letter');
function showName(input, name) {
    const chip = document.createElement('span');
    chip.className = 'file-upload__filename';
    chip.textContent = name;
    input.parentElement.append(chip);
}
cv.onchange = () => showName(cv, cv.files[0].name);
function replaceFiles(input, ...files) {
    const transfer = new DataTransfer();
    for (const file of files) transfer.items.add(file);
    input.files = transfer.files;
}
const wrong = new File(['%PDF-1.4 wrong'], 'resume.pdf', {type:'application/pdf'});
</script>
"""


@pytest.fixture
def browser():
    with sync_playwright() as pw:
        chromium = pw.chromium.launch(headless=True, args=[
            '--no-zygote', '--single-process', '--disable-gpu', '--disable-software-rasterizer',
            '--disable-dev-shm-usage', '--disable-crash-reporter',
        ])
        yield chromium
        chromium.close()


@pytest.fixture
def uploaded(browser, tmp_path):
    form = fixture_with_letter(parse_posting('https://job-boards.greenhouse.io/example/jobs/1'))
    form.fields = [field for field in form.fields if field.file_upload]
    draft = Draft(answers={'resume': {'value': 'resume'}, 'cover_letter': {}},
                  required_fields=0, answered_required=0, field_coverage=0)
    path = tmp_path / 'resume.pdf'
    path.write_bytes(b'%PDF-1.4 synthetic resume')
    hashes = {'resume': hashlib.sha256(path.read_bytes()).hexdigest()}
    context = browser.new_context(offline=True, service_workers='block')
    try:
        page = context.new_page()
        page.set_default_timeout(3000)
        page.route('**/*', lambda route: route.abort())
        page.route(form.apply_url, lambda route: route.fulfill(content_type='text/html', body=HTML))
        page.route('**/uncacheable_attributes/presigned_fields', lambda route: route.fulfill(json={}))
        page.goto(form.apply_url)
        page.wait_for_function("performance.getEntriesByType('resource').length > 0", polling=25)
        report = fill_fields(page, form, draft, {'resume': path}, file_hashes=hashes)
        assert not report['failures']
        assert report['verified_values'] == {'resume': ['resume.pdf']}

        # The deck narrows the final readback to approved uploads.
        attachments = form.model_copy(update={'fields': [f for f in form.fields if f.id in hashes]})

        def verified():
            rows = {row['id']: row for row in readback(page, attachments)}
            return verified_fields(attachments, draft, rows, report['verified_values'], hashes,
                                   upload_error(page, form, live=True))

        yield page, verified
    finally:
        context.close()


def test_single_resume(uploaded):
    page, verified = uploaded
    assert page.locator('#cover_letter').evaluate('e => e.files.length') == 0
    assert verified() == {'resume'}


@pytest.mark.parametrize('mutation', [
    pytest.param("cv.value = ''", id='stale-filename'),
    pytest.param("replaceFiles(cv, wrong)", id='same-name-wrong-bytes'),
    pytest.param("cv.multiple = true; replaceFiles(cv, cv.files[0], cv.files[0])", id='duplicate-resume'),
    pytest.param("replaceFiles(letter, cv.files[0])", id='resume-in-both'),
    pytest.param("replaceFiles(letter, wrong)", id='unapproved-cover-file'),
    pytest.param("showName(letter, 'letter.pdf')", id='cover-receipt-only'),
    pytest.param("replaceFiles(letter, cv.files[0]); cv.value = ''", id='resume-only-in-cover'),
    pytest.param("replaceFiles(letter, cv.files[0]); replaceFiles(cv, wrong)", id='swapped-files'),
    pytest.param("const group = cv.parentElement; letter.parentElement.append(cv); group.append(letter)",
                 id='swapped-input-positions'),
])
def test_reject_changed_attachments(uploaded, mutation):
    page, verified = uploaded
    page.evaluate('() => {' + mutation + '}')
    assert page.locator('.file-upload__filename').first.inner_text() == 'resume.pdf'
    assert verified() != {'resume'}


def test_delayed_cover_upload(uploaded):
    page, verified = uploaded
    assert verified() == {'resume'}
    page.evaluate("() => setTimeout(() => replaceFiles(letter, cv.files[0]), 50)")
    page.wait_for_function("() => document.getElementById('cover_letter').files.length === 1", polling=25)
    assert verified() != {'resume'}
