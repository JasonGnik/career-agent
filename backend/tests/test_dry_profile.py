"""A rejected card stays out of the browser. Only a synthetic second card reaches local readback."""
import hashlib
import json
from contextlib import contextmanager
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from career_agent import deck_browser, deck_offline
from career_agent.apply_deck import decide, deck, enqueue_prep, execute_deck
from career_agent.ats_drafting import Draft
from career_agent.ats_filler import fill_fields, readback
from career_agent.ats_schema import ApplicationForm, coverage
from career_agent.deck_writing import letter_pdf
from career_agent.finder.backlog import Backlog
from career_agent.profile_facts import profile_facts
from career_agent.store import Store, now

SCOPE = 'local-candidate'


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.delenv('CAREER_ALLOW_SUBMIT', raising=False)
    monkeypatch.setenv('CAREER_DRY_RUN_PLACEHOLDER_FILES', '1')
    root = tmp_path / 'deck-offline'
    store = Store(root)
    Backlog(store, SCOPE)
    deck_offline.seed(store, SCOPE)
    resume = root / 'profile-resume.pdf'
    resume.write_bytes(letter_pdf('Example resume'))
    profile = root / 'apply-profile.json'
    profile.write_text(json.dumps({**json.loads(profile.read_text()), 'resume_pdf': str(resume)}))
    return store


def prepare(store, job_id):
    enqueue_prep(store, SCOPE, job_id, offline=True)
    return execute_deck(store, store.claim())


def test_rejection_to_profile_and_local_dry_run(store, monkeypatch):
    job = dict(company='Coast', title='Manager', url='https://job-boards.greenhouse.io/coast/jobs/2',
               location='United States', description='Build reporting software.', employment_type='Contract')
    with store.db() as db:
        db.execute("""INSERT INTO finder_jobs(id,scope,run_id,canonical_url,company_key,route,posting,created_at,status)
            VALUES (2,?,'fixture',?,'coast','fixture',?,?,'saved')""", (SCOPE, job['url'], json.dumps(job), now()))
    manager = prepare(store, 2)
    key = 'preferences.rejection.2'
    assert not any(f['key'] == key for f in profile_facts(store, SCOPE))
    note = 'No manager roles'
    rejected = decide(store, SCOPE, 2, action='reject', version=manager['version'], note=note)
    assert rejected['status'] == 'rejected_by_user'
    fact, = [f for f in profile_facts(store, SCOPE) if f['key'] == key]
    assert (fact['source_kind'], fact['source_ref'], fact['quote']) == ('card_rejection', 'finder-2', note)
    assert fact['value']['title'] == job['title']
    assert not deck(store, SCOPE)['cards']
    with pytest.raises(ValueError):
        decide(store, SCOPE, 2, action='accept', version=rejected['version'])
    with pytest.raises(ValueError):
        enqueue_prep(store, SCOPE, 2, offline=True, refresh=True)
    assert store.claim() is None

    # Observe both the local endpoint and actual temporary PDFs without replacing the browser or filler.
    local_form, attachments = deck_offline.local_form, deck_browser.dry_run_attachments
    requests, expected = [], {}

    @contextmanager
    def monitored_form():
        with local_form() as (url, activity):
            yield url, activity
        requests.append(activity)

    def track_attachments(*args):
        draft, files, hashes = attachments(*args)
        expected.update({role: hashlib.sha256(path.read_bytes()).hexdigest() for role, path in files.items()})
        return draft, files, hashes

    monkeypatch.setattr(deck_offline, 'local_form', monitored_form)
    monkeypatch.setattr(deck_browser, 'dry_run_attachments', track_attachments)
    card = prepare(store, 1)
    card = decide(store, SCOPE, 1, action='accept', version=card['version'])
    result = execute_deck(store, store.claim())
    assert result['status'] == 'dry_run_filled'
    assert result['attachment_mode'] == 'placeholder'
    assert not result['browser']['headed'] and not result['browser']['persistent_profile']
    assert not result['submit_clicked'] and requests == [[]]
    assert not store.all(SCOPE, 'submission_attempt')
    assert not any(a.get('submitted_at') for a in store.all(SCOPE, 'application'))
    rows = {row['id']: row for row in result['readback']}
    assert set(rows) == {'first', 'resume', 'cover_letter'}
    assert all(row['status'] == 'filled' for row in rows.values())
    assert rows['first']['value'] == 'Example'
    for role in ('resume', 'cover_letter'):
        assert rows[role]['sha256'] == expected[role] != card['hashes'][role]


def test_original_synthetic_pdfs_match_local_browser_bytes(store):
    """Independently check the actual prepared documents on an isolated fixture without a submit path."""
    card = prepare(store, 1)
    card = decide(store, SCOPE, 1, action='accept', version=card['version'])
    files = {role: Path(path) for role, path in card['files'].items()}
    form = ApplicationForm.model_validate(card['form'])
    draft = Draft(answers=card['answers'], **coverage(form.fields, set(card['answers'])))
    with deck_offline.local_form() as (url, activity), sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(service_workers='block')
        page.route('**/*', lambda r: r.continue_() if r.request.url == url and r.request.method == 'GET' else r.abort())
        page.goto(url)
        form.apply_url = url
        report = fill_fields(page, form, draft, files, file_hashes=card['hashes'])
        rows = {row['id']: row for row in readback(page, form)}
        browser.close()
    assert not activity and not report['submitted'] and not report['failures']
    assert deck_browser.verified_fields(form, draft, rows, report['verified_values'], card['hashes'], '') == {
        'first', 'resume', 'cover_letter'}
    assert rows['first']['value'] == 'Example'
    for role in ('resume', 'cover_letter'):
        assert rows[role]['value'] == files[role].name
        assert rows[role]['sha256'] == hashlib.sha256(files[role].read_bytes()).hexdigest()
