from playwright.sync_api import sync_playwright

from career_agent.applications import get_application_profile
from career_agent.ats_preparation import prepare_ats_page
from career_agent.ats_schema import FormField, Posting
from career_agent.deck_offline import fixture_with_letter
from career_agent.letter_policy import LetterChoice, save_choice
from test_applications import SCOPE, setup


def test_selector_preparation_uses_saved_letter_over_old_writer_file(tmp_path):
    store = setup(tmp_path)
    posting = Posting('greenhouse', 'example', '1', 'job-boards.greenhouse.io')
    form = fixture_with_letter(posting)
    job = dict(id='job1', url=posting.apply_url, company='Example', title='Engineer')
    doc = store.get(SCOPE, 'document', 'resume1')
    profile = get_application_profile(store, SCOPE)
    html = """<form><label>First name<input id="first" required></label>
        <label>Resume<input type=file id="resume"></label>
        <label>Cover letter<input type=file id="cover_letter"></label></form>"""
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(service_workers='block')
        page.route('**/*', lambda route: route.fulfill(body=html, content_type='text/html'))
        for required, optional in [(True, False), (False, False), (False, True)]:
            policy = save_choice(store, SCOPE, LetterChoice(mode='blank', optional=optional))
            form.fields[-1].required = required
            steps = []
            result = prepare_ats_page(store, SCOPE, 'dry', {}, job, doc, profile, {}, posting,
                page, 1, steps, {'cover_letter': {'filename': 'old.pdf'}}, None, None, reader=lambda _: form)
            assert not result['submitted'] and not result['failures']
            assert any(s['action'] == 'upload_resume' for s in steps)
            raw = page.locator('#cover_letter').evaluate(
                'async e => e.files.length ? Array.from(new Uint8Array(await e.files[0].arrayBuffer())) : []')
            assert bytes(raw) == (policy.pdf(store) if required or optional else b'')
        form.fields[-1].required = True
        form.fields[-1].alternative_group = 'letter'
        form.fields.append(FormField(id='paste', name='paste', label='Cover letter', type='textarea',
                                     raw_type='textarea', required=True, alternative_group='letter'))
        save_choice(store, SCOPE, LetterChoice(mode='text', text='For {company}'))
        result = prepare_ats_page(store, SCOPE, 'dry', {}, job, doc, profile, {}, posting,
            page, 1, [], {}, None, None, reader=lambda _: form)
        assert not result['failures'] and not result['missing_required']
        assert page.locator('#cover_letter').evaluate('e => e.files.length') == 1
        browser.close()
