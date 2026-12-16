import hashlib
import json

import pytest
from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright

from career_agent.api import LOCAL_SCOPE, create_app
from career_agent.apply_deck import enqueue_prep, execute_deck
from career_agent.ats_filler import fill_fields, readback
from career_agent.ats_schema import FormField
from career_agent.deck_offline import fixture_schema, seed
from career_agent.deck_writing import letter_pdf
from career_agent.finder.backlog import Backlog
from career_agent.store import Store


@pytest.mark.parametrize(('ats', 'url', 'field_id'), [
    ('ashby', 'https://jobs.ashbyhq.com/example/00000000-0000-0000-0000-000000000001', '_systemfield_resume'),
    ('greenhouse', 'https://job-boards.greenhouse.io/example/jobs/1', 'resume'),
])
def test_interview_text_resume_fills_application_attachment(tmp_path, ats, url, field_id):
    root = tmp_path / 'deck-offline'
    store = Store(root)
    Backlog(store, LOCAL_SCOPE)
    seed(store, LOCAL_SCOPE)
    client = TestClient(create_app(root))
    with store.db() as db:
        db.execute("UPDATE finder_jobs SET posting=json_set(posting, '$.url', ?) WHERE id=1", (url,))

    field = FormField(id=field_id, name=field_id, label='Resume', type='file', raw_type='file',
                      file_upload=True, required=True)

    def schema(posting):
        return fixture_schema(posting).model_copy(update={'ats': ats, 'fields': [field]})

    def prepare(*, refresh=False):
        enqueue_prep(store, LOCAL_SCOPE, 1, refresh=refresh)
        execute_deck(store, store.claim(), reader=schema)
        return client.get('/apply-deck/1/detail').raise_for_status().json()

    assert prepare()['missing_labels'] == [['Resume']]

    original = 'Renée Example\nrenee@example.invalid\n\nExperience\nBuilt a synthetic project using SQL & Python.\n'.encode()
    client.post('/profile/intake/resume', files={'file': ('interview.txt', original, 'text/plain')}).raise_for_status()
    details = {
        'legal_name': 'Renée Example', 'email': 'renee@example.invalid', 'phone': '3125550100', 'city': 'Chicago',
        'target_roles': ['QA Engineer'], 'levels.keep': ['associate'], 'employment_types': ['full_time'],
        'degree.held': 'bachelor', 'work_modes': ['remote'], 'locations.tiers': [['remote_us']],
        'pay.minimum_annual_usd': 75000, 'travel.cut_above': 't11_25', 'travel.rank_lower_above': 't0_10',
        'work_authorization.status': 'us_citizen', 'work_authorization.needs_sponsorship': False,
        'clearance.held': 'none', 'clearance.will_obtain': False, 'start_date': '2030-06-01',
        'notice_period': '2 weeks', 'willing_to_relocate': False, 'period': 'week', 'picks': 5,
        'years.experience': 2, 'experience_summary': 'Built synthetic projects with SQL and Python.',
    }
    draft = client.post('/profile/intake', json={'edits': details}).raise_for_status().json()
    assert not draft['missing'] and not draft['issues'], (draft['missing'], draft['issues'])
    assert client.post('/profile/intake', json={'confirm': True}).raise_for_status().json()['confirmed']
    selected = store.get(LOCAL_SCOPE, 'settings', 'finder_resume')
    source = store.get(LOCAL_SCOPE, 'document', selected['document_id'])['original_file']
    def approve_and_read(view, material, *, edits=None):
        browser_result = {}

        def fill(form, draft, files, hashes, _company, _shot, *, authorized, verify_schema):
            assert not authorized
            assert verify_schema() == form
            html = f'<label>Resume<input name="{field_id}" type="file" accept=".pdf,.txt" required></label>'
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True)
                context = browser.new_context(service_workers='block')
                context.tracing.start(screenshots=True, snapshots=True)
                page = context.new_page()
                page.route(form.apply_url, lambda route: route.fulfill(content_type='text/html', body=html)
                           if route.request.method == 'GET' else route.abort())
                page.route(lambda request_url: request_url != form.apply_url, lambda route: route.abort())
                page.goto(form.apply_url)
                report = fill_fields(page, form, draft, files, file_hashes=hashes)
                read = readback(page, form)[0]
                page.screenshot(path=tmp_path / f'{material}.png')
                context.tracing.stop(path=tmp_path / f'{material}.zip')
                browser.close()
            browser_result.update(browser_file=read['raw_value'], browser_sha256=read['sha256'],
                                  missing_required=report['missing_required'], submitted=report['submitted'])
            if report['missing_required']:
                return {'status': 'needs_manual', 'reason': 'Required answers are blank.'}
            return {'status': 'dry_run_filled'}

        decision = client.post('/apply-deck/1/decision', json={
            'action': 'accept', 'version': view['version'], 'edits': edits or {}, 'anyway': True,
        })
        assert decision.raise_for_status().json()['status'] == 'filling'
        finished = execute_deck(store, store.claim(), reader=schema, filler=fill)
        (tmp_path / f'{material}.json').write_text(json.dumps({
            'ats': ats, 'card_status': view['status'], 'attachments': view['attachments'],
            'missing': view['missing_labels'], 'final_status': finished['status'], 'reason': finished['reason'],
            **browser_result,
        }, indent=2))
        assert finished['status'] == 'dry_run_filled', (finished['reason'], browser_result)
        assert browser_result['submitted'] is False
        assert not store.all(LOCAL_SCOPE, 'submission_attempt')
        return browser_result

    view = prepare(refresh=True)
    read = approve_and_read(view, 'resume')
    assert view['status'] == 'ready'
    assert view['attachments']['resume'].endswith('.txt')
    assert read['browser_file'] == [view['attachments']['resume']]
    assert read['browser_sha256'] == hashlib.sha256(original).hexdigest()

    view = prepare(refresh=True)
    replacement = letter_pdf('Synthetic résumé replacement')
    token = client.post(f'/apply-deck/1/attachment?field={field_id}',
                        files={'file': ('replacement.pdf', replacement, 'application/pdf')}).raise_for_status().json()['token']
    read = approve_and_read(view, 'replacement', edits={field_id: token})
    assert read['browser_file'] == [token + '.pdf']
    assert read['browser_sha256'] == hashlib.sha256(replacement).hexdigest()
    assert (root / 'uploads' / source['storage_key']).read_bytes() == original
