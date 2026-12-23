from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from career_agent.letter_policy import LetterPolicy


FORM = """
<div role="dialog" class="jobs-easy-apply-modal">
  <h2>Apply to Example</h2>
  <label>Resume * <input type="file" required></label>
  <fieldset><legend>Cover letter</legend><input type="file" id="document" hidden></fieldset>
  <button>Submit application</button>
</div>
<script>
  window.events = [];
  document.addEventListener('change', event => events.push(event.target.id));
  document.addEventListener('click', () => events.push('clicked'));
</script>
"""


def test_easy_apply_pdf_toolbar_action(tmp_path):
    original = LetterPolicy(mode='blank').pdf(None)
    extension = Path(__file__).resolve().parents[2] / 'linkedin-upload'
    with sync_playwright() as playwright:
        context = playwright.chromium.launch_persistent_context(
            tmp_path, channel='chromium', headless=True, ignore_default_args=['--disable-extensions'],
            args=['--enable-unsafe-extension-debugging', '--host-resolver-rules=MAP * ~NOTFOUND'])
        job = context.pages[0]
        job.route('**/*', lambda route: route.fulfill(body=FORM, content_type='text/html'))
        job.goto('https://www.linkedin.com/jobs/view/1')
        cdp = context.browser.new_browser_cdp_session()
        extension_id = cdp.send('Extensions.loadUnpacked', {'path': str(extension)})['id']
        tab, = cdp.send('Target.getTargets', {'filter': [{'type': 'tab'}]})['targetInfos']
        cdp.send('Extensions.triggerAction', {'id': extension_id, 'targetId': tab['targetId']})
        popup = context.new_page()
        popup.goto(f'chrome-extension://{extension_id}/popup.html')
        job.bring_to_front()

        letter = job.locator('#document')
        status = popup.get_by_role('status')
        attach = popup.get_by_role('button', name='Attach PDF')
        popup.get_by_label('Choose a PDF').set_input_files({
            'name': 'original.pdf', 'mimeType': 'application/pdf', 'buffer': original})
        attach.click()
        expect(status).to_contain_text('Skipped')
        assert job.evaluate('events') == []
        assert letter.evaluate('input => input.files.length') == 0

        for required in (True, False):
            job.reload()
            popup.reload()
            if required:
                letter.evaluate("input => input.setAttribute('aria-required', 'true')")
            else:
                popup.get_by_role('checkbox').check()
            attach.click()
            expect(status).to_contain_text('PDF selected')
            content = letter.evaluate('async input => Array.from(new Uint8Array(await input.files[0].arrayBuffer()))')
            assert bytes(content) == original
            assert job.get_by_label('Resume').evaluate('input => input.files.length') == 0
            assert job.evaluate('events') == ['document']
            attach.click()
            expect(status).to_contain_text('already attached')

        job.locator('fieldset').evaluate('field => field.remove()')
        attach.click()
        expect(status).to_contain_text('Open a single')
        assert job.evaluate('events') == ['document']
        job.goto('https://example.invalid/jobs/view/2')
        attach.click()
        expect(status).to_contain_text('Open Easy Apply on LinkedIn')
        assert job.evaluate('events') == []
        popup.get_by_role('button', name='Forget PDF').click()
        expect(attach).to_be_disabled()
        context.close()
