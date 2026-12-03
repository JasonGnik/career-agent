import json
import re
from contextlib import contextmanager

from fastapi.testclient import TestClient
from career_agent.api import create_app
from career_agent.deck_writing import letter_pdf
from stat import S_IMODE

import httpx
import pytest

from career_agent import apply_deck, workday_offline
from career_agent.ats_schema import parse_deck_posting, parse_posting
from career_agent.deck_offline import seed
from career_agent.finder.backlog import Backlog
from career_agent.store import Store
from career_agent.workday_accounts import WorkdayAccount
from career_agent.workday_offline import API, DETAILS, HOST, URL, local_wizard, seed_workday

SCOPE = 'local-candidate'


@pytest.fixture
def store(tmp_path):
    store = Store(tmp_path / 'deck-offline')
    Backlog(store, SCOPE)
    seed(store, SCOPE)
    seed_workday(store, SCOPE)
    return store


def prepare(store, *, offline=True, refresh=False, transport=None):
    apply_deck.enqueue_prep(store, SCOPE, 2, offline=offline, refresh=refresh)
    return apply_deck.execute_deck(store, store.claim(), transport=transport)


def run_browser(store, monkeypatch, mode='normal', refresh=False):
    seen = []

    @contextmanager
    def wizard():
        with local_wizard(mode) as (url, requests):
            yield url, requests
            seen.extend(requests)

    monkeypatch.setattr(workday_offline, 'local_wizard', wizard)
    card = prepare(store, refresh=refresh)
    assert not any(path.endswith(('/finalize','/wrong-method')) for _, path in seen)
    return card, seen


def configure(store, **changes):
    path = store.app_path.parent / 'apply-profile.json'
    path.write_text(json.dumps({**json.loads(path.read_text()), **changes}))


@pytest.mark.parametrize('url', [URL, URL.replace('/en-US',''), URL.replace('.wd42',''), URL+'?source=fixture'])
def test_posting_identity(url):
    posting = parse_deck_posting(url)
    assert posting.ats == 'workday' and posting.job_id == 'Sample-City/Engineer_J42'
    assert urlsplit_path(posting.source_url) == API
    assert parse_posting(url) is None  # Other executors cannot acquire Workday submission support.


def urlsplit_path(url):
    from urllib.parse import urlsplit
    return urlsplit(url).path


@pytest.mark.parametrize('url', [URL.replace('.com/', '.com.example.org/'), URL.replace('https:', 'http:'),
                                 URL.replace('/job/', '/search/'), URL.replace('/job/', '/job/%2e%2e/'),
                                 URL.replace(HOST, 'user@' + HOST), URL.replace('/job/', '/job/%2F/')])
def test_untrusted_workday_identity(url):
    assert parse_deck_posting(url) is None


def test_closed_posting_never_starts_wizard(store):
    calls = []
    def handle(req):
        calls.append((req.method, str(req.url)))
        return httpx.Response(200, json={'jobPostingInfo':{**DETAILS, 'canApply':False}})
    card = prepare(store, offline=False, transport=httpx.MockTransport(handle))
    assert calls == [('GET','https://' + HOST + API)]
    assert card['status'] == 'needs_manual' and 'closed' in card['reason']


def test_create_then_sign_in_and_stop_at_review(store, monkeypatch, capfd):
    card, seen = run_browser(store, monkeypatch)
    assert card['status'] == 'ready', card['reason']
    assert card['workday_reviewed'] and card['workday_draft_id'] == 'fictional'
    assert card['answers']['My Information/legalNameSection_firstName']['value'] == 'Example'
    assert apply_deck.deck(store, SCOPE)['cards'][0]['job']['web_fill_supported']
    assert seen.count(('POST','/en-US/Careers/register')) == 1
    assert seen.count(('POST','/wday/cxs/example/jobapplication/fictional/source')) == 5
    review = card['readback'][-1]['value']
    for value in ['Submit clicks 0','Example','candidate@example.invalid','dry-run-resume.pdf',
                  'I do not wish to answer','I do not want to answer']:
        assert value in review
    root = store.app_path.parent
    vault = root / 'private' / 'workday-accounts.json'
    assert S_IMODE(vault.stat().st_mode) == 0o600
    assert S_IMODE(vault.parent.stat().st_mode) == 0o700
    record = json.loads(vault.read_text())[HOST]
    assert record['status'] == 'signed_in' and record['signed_in_at'] >= record['created_at']
    # Test only predicates that cannot expose a credential in pytest failure output.
    strong = len(record['password']) >= 20 and all(re.search(p,record['password']) for p in ('[a-z]','[A-Z]','[0-9]',r'\W|_'))
    assert strong
    for suffix in ['', *(f'-step{n}' for n in range(1,7))]:
        assert (root / 'apply-screenshots' / f'finder-2{suffix}.png').read_bytes().startswith(b'\x89PNG')
    repeat, seen = run_browser(store, monkeypatch, refresh=True)
    assert repeat['status'] == 'ready' and ('POST','/en-US/Careers/login') in seen
    assert ('POST','/en-US/Careers/register') not in seen
    application = store.get(SCOPE, 'application','finder-2')
    assert sum('account_created' in e['note'] for e in application['events']) == 1
    out, err = capfd.readouterr()
    leaked = record['password'] in out + err + json.dumps([application, card, repeat])
    assert not leaked


def test_verification_handoff_then_resume(store, monkeypatch):
    card, seen = run_browser(store, monkeypatch, 'verification')
    assert card['status'] == 'needs_manual' and card['reason'] == f'Workday account needs email verification ({HOST})'
    assert card['readback'] == [] and card['screenshot']
    assert not any('/jobapplication/' in path for _, path in seen)
    vault = store.app_path.parent / 'private' / 'workday-accounts.json'
    assert json.loads(vault.read_text())[HOST]['status'] == 'needs_email_verification'
    notes = [e['note'] for e in store.get(SCOPE,'application','finder-2')['events']]
    assert f'account_created ({HOST})' in notes and f'needs_email_verification ({HOST})' in notes
    card, seen = run_browser(store, monkeypatch, refresh=True)
    assert card['status'] == 'ready' and ('POST','/en-US/Careers/login') in seen


def test_required_gaps_recorded_before_continuing(store, monkeypatch):
    label = 'Which instrument certification do you hold?'
    card, seen = run_browser(store, monkeypatch, 'unknown')
    assert card['status'] == 'needs_input' and card['reason'] == 'Workday needs answers: ' + label
    gaps = [r['label'] for r in card['readback'] if r['status'] == 'blank-required']
    assert gaps == [label]
    assert any(f['label'] == label for f in card['form']['fields'])
    assert card['missing']
    bank, = [q for q in store.all(SCOPE, 'question_bank') if q['label'] == label]
    assert bank['label'] == label and bank['count'] == 1 and bank['finder_id'] == 2
    assert seen.count(('POST','/wday/cxs/example/jobapplication/fictional/source')) == 2


def test_disclosure_needs_candidate_answer_before_preparation_continues(store, monkeypatch):
    card, seen = run_browser(store, monkeypatch, 'consent')
    assert card['status'] == 'needs_input', card['reason']
    field, = (f for f in card['form']['fields'] if f['label'] == 'I accept the disclosure terms')
    with pytest.raises(ValueError):
        apply_deck.decide(store, SCOPE, 2, action='accept', version=card['version'])
    pending = apply_deck.decide(store, SCOPE, 2, action='save', version=card['version'], edits={field['id']:'Yes'})
    assert pending['status'] == 'preparing'
    ready = apply_deck.execute_deck(store, store.claim())
    assert ready['status'] == 'ready' and ready['answers'][field['id']]['value'] == 'Yes'


@pytest.mark.parametrize('mode', ['choices','consent'])
def test_explicit_choices_and_narrow_disclosure_consent(store, monkeypatch, mode):
    configure(store, standard_answers=[{'match':['hear about us'], 'answer':'Career Fair'},
                                       {'match':['previously employed'], 'answer':'No'}],
              workday_disclosure_consents=['I accept the disclosure terms'])
    card, _ = run_browser(store, monkeypatch, mode)
    assert card['status'] == 'ready', card['reason']
    assert not card['missing']
    assert any(r.get('source') == ('standard answer' if mode=='choices' else 'profile consent') for r in card['readback'])


@pytest.mark.parametrize('mode, final', [('normal', 'submitted'), ('unconfirmed', 'verification_pending'), ('lost_edit', 'needs_manual'), ('occupied','submitted')])
def test_yes_resumes_saved_draft_and_uses_approved_answers_once(store, monkeypatch, mode, final):
    monkeypatch.setenv('CAREER_ALLOW_SUBMIT', '1')
    pdf = store.app_path.parent / 'candidate.pdf'
    pdf.write_bytes(letter_pdf('Fixture resume'))
    configure(store, resume_pdf=str(pdf))
    client = TestClient(create_app(store.app_path.parent))
    # Use the normal HTTP decision and worker. Substitute only the employer origin and public feed.
    with local_wizard(mode) as (url, requests):
        def employer(store, scope, card, form, shot, event):
            from career_agent.deck_workday import fill_workday
            result = fill_workday(store, scope, card, form.model_copy(update={'apply_url':url}), shot, event)
            if 'form' in result:
                result['form']['apply_url'] = form.apply_url
            return result
        monkeypatch.setattr(apply_deck, 'fill_workday', employer)
        apply_deck.enqueue_prep(store, SCOPE, 2, from_review=True)
        card = apply_deck.execute_deck(store, store.claim(), transport=httpx.MockTransport(workday_offline.posting_response))
        assert card['status'] == 'ready', card['reason']
        assert 'Submit clicks 0' in card['readback'][-1]['value']
        before = 'older-resume.pdf' if mode == 'occupied' else 'dry-run-resume.pdf'
        assert before in card['readback'][-1]['value']
        assert card['answers']['My Experience/resumeUpload']['value'] == 'resume'
        assert not any(path.endswith('/finalize') for _, path in requests)
        assert apply_deck.deck(store, SCOPE)['cards'][0]['job']['web_fill_supported']
        body = dict(action='accept', version=card['version'], live=True,
                    edits={'My Information/legalNameSection_firstName':'Edited'})
        response = client.post('/apply-deck/2/decision', json=body)
        assert response.status_code == 200, response.text
        assert client.post('/apply-deck/2/decision', json=body).status_code == 409
        run = store.claim()
        result = apply_deck.execute_deck(store, run)
        assert result['status'] == final, result['reason']
        if mode == 'lost_edit':
            assert 'did not retain' in result['reason'] and not result['submit_clicked']
            assert not any(path.endswith('/finalize') for _,path in requests)
            return
        assert result['attachment_mode'] == 'original' and result['submit_clicked']
        review = result['readback'][-1]['value']
        assert f'candidate-{card["hashes"]["resume"][:16]}.pdf' in review and 'Edited' in review and 'dry-run-' not in review
        assert apply_deck.execute_deck(store, run)['status'] == final
        assert sum(path.endswith('/finalize') for _, path in requests) == 1
        tracked = store.get(SCOPE, 'application', 'finder-2')
        assert bool(tracked.get('submitted_at')) == (final == 'submitted')
        if final == 'submitted':
            assert result['evidence']['application_id'] == 'fixture-receipt'


def test_second_finder_card_cannot_submit_same_workday_requisition(store):
    old_url = URL.replace('/en-US', '').replace('/Careers/', '/External/').replace('/Sample-City/', '/Alternate-Location/')
    store.put(SCOPE, 'application','finder-9', dict(status='verification_pending',
        job={'employer_url':old_url}, events=[]))
    with store.db() as db, pytest.raises(ValueError, match='unresolved attempt'):
        apply_deck.check_prior_attempt(db, SCOPE, {'finder_id':2,'job':{'employer_url':URL}})


def test_saved_extra_file_is_never_implicitly_approved(store, monkeypatch):
    card, requests = run_browser(store, monkeypatch, 'extra_file')
    assert card['status'] == 'needs_manual' and 'additional saved attachment' in card['reason']
    assert not card['workday_reviewed'] and not any(p.endswith('/finalize') for _,p in requests)


def test_disabled_dry_run_uploads_give_actionable_handoff(store, monkeypatch):
    monkeypatch.setenv('CAREER_ALLOW_SUBMIT', '1')
    monkeypatch.setenv('CAREER_DRY_RUN_PLACEHOLDER_FILES', '0')
    card, _ = run_browser(store, monkeypatch)
    assert card['status'] == 'needs_manual' and 'dry-run uploads are disabled' in card['reason']


def test_duplicate_reconciliation_blocks_workday_preparation_before_sign_in(store, monkeypatch):
    monkeypatch.setenv('CAREER_ALLOW_SUBMIT', '1')
    old_url = URL.replace('/en-US', '').replace('/Sample-City/', '/Another-Site/')
    store.put(SCOPE, 'application','finder-9', dict(status='verification_pending', job={'employer_url':old_url}, events=[]))
    monkeypatch.setattr(apply_deck, 'run_workday', lambda *args: pytest.fail('Prior attempt opened'))
    with pytest.raises(ValueError, match='unresolved attempt'):
        prepare(store, offline=False, transport=httpx.MockTransport(workday_offline.posting_response))
    assert store.claim() is None


def test_accepted_dry_run_does_not_block_other_card(store):
    store.put(SCOPE, 'application','finder-9', dict(status='needs_manual', accepted_at='today', job={'employer_url':URL}, events=[]))
    store.put(SCOPE, 'apply_card', 'finder-9', dict(authorized_submit=False))
    with store.db() as db:
        apply_deck.check_prior_attempt(db, SCOPE, {'finder_id':2, 'job':{'employer_url':URL}})


def test_signed_in_live_preparation_requires_launch_opt_in(store, monkeypatch):
    monkeypatch.delenv('CAREER_ALLOW_SUBMIT', raising=False)
    monkeypatch.setattr(apply_deck, 'run_workday', lambda *args: pytest.fail('Unexpected account action'))
    card = prepare(store, offline=False, transport=httpx.MockTransport(workday_offline.posting_response))
    assert card['status'] == 'needs_manual' and '--live-submit' in card['reason']


def test_persisted_files_are_bound_to_their_own_slots():
    from playwright.sync_api import sync_playwright
    from career_agent.ats_schema import ApplicationForm, FormField
    from career_agent.workday_dom import SCAN
    from career_agent.workday_fields import verify_saved_step
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.set_content(''.join(f'<section><h3>{label}</h3><span data-automation-id="file-upload-item-name">{name}</span></section>'
                                 for label,name in [('Resume/CV','letter-'+'b'*16+'.pdf'), ('Cover letter','cv-'+'a'*16+'.pdf')]))
        fields = [FormField(**data, section='My Experience') for data in page.evaluate(SCAN)]
        assert [f.id for f in fields] == ['resumeUpload','coverLetterUpload']
        for f in fields:
            f.id = f.section + '/' + f.id
        form = ApplicationForm(ats='workday',board='example',job_id='1',title='Role',source_url=URL,apply_url=URL,fields=fields)
        card = dict(files={'resume':'cv.pdf','cover_letter':'letter.pdf'}, hashes={'resume':'a'*64,'cover_letter':'b'*64},
                    answers={f.id:{'value':role} for f,role in zip(fields, ('resume','cover_letter'))})
        with pytest.raises(ValueError, match='approved attachment'):
            verify_saved_step(page,'My Experience',form,card)
        browser.close()


def test_legacy_workday_verification_can_retry_after_non_submitting_accept(store):
    job = dict(company='Example Instruments', title='Engineer', ats='workday', url=URL, employer_url=URL)
    card = dict(finder_id=2, job=job, version=4, status='needs_manual', accepted_at='yesterday',
                authorized_submit=False, reason='Workday account needs email verification', offline=True)
    store.put(SCOPE, 'apply_card', 'finder-2', card)
    store.put(SCOPE, 'application', 'finder-2', dict(job=job, status='needs_manual', accepted_at='yesterday', events=[]))
    client = TestClient(create_app(store.app_path.parent))
    assert client.post('/apply-deck/2/retry').status_code == 202
    assert store.claim()['payload']['stage'] == 'prepare'
    assert not store.get(SCOPE,'apply_card','finder-2').get('accepted_at')


@pytest.mark.parametrize('mode', ['unsaved','lost_save'])
def test_review_without_successful_draft_save_is_not_ready(store, monkeypatch, mode):
    card, requests = run_browser(store, monkeypatch, mode)
    assert card['status'] == 'needs_manual' and not card.get('workday_reviewed')
    assert 'saved draft could not be verified' in card['reason']
    assert not any(path.endswith('/finalize') for _,path in requests)


def test_legacy_failed_dry_run_can_prepare_but_not_a_live_attempt():
    card = {'job':{'ats':'workday'}, 'accepted_at':'yesterday', 'status':'needs_manual', 'authorized_submit':False}
    assert apply_deck.legacy_workday_draft(card)
    assert not apply_deck.legacy_workday_draft({**card, 'authorized_submit':True})


def test_attachment_replacement_leaves_other_slots_alone():
    from types import SimpleNamespace
    from playwright.sync_api import sync_playwright
    from career_agent.deck_workday import clear_reviewed_uploads
    guard = SimpleNamespace(observed_draft=True, draft_id='fixture')
    card = dict(workday_draft_id='fixture', readback=[dict(step='Experience', id='2/resumeUpload', label='Resume/CV',
                value='dry-run-resume.pdf', sha256='fixture')])
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.set_content(''.join(f'<section><h3>{label}</h3><div data-automation-id="file-upload-item">'
            f'<span data-automation-id="file-upload-item-name">{name}</span>'
            '<button data-automation-id="delete-file" onclick="this.parentNode.remove()">Remove</button></div></section>'
            for label,name in [('Resume/CV','other.pdf'),('Cover letter','dry-run-resume.pdf')]))
        with pytest.raises(ValueError, match='attachment changed'):
            clear_reviewed_uploads(page, guard, card, 'Experience', replay=True)
        assert page.locator('[data-automation-id=file-upload-item]').count() == 2
        browser.close()


def test_unique_secrets_and_redacted_exception(tmp_path):
    class BrokenControl:
        def get_attribute(self, _):
            return 'password'
        def fill(self, value):
            raise RuntimeError(value)
    for host in (HOST, 'example2.wd5.myworkdayjobs.com'):
        account = WorkdayAccount(tmp_path, host, 'fixture@example.invalid')
        with pytest.raises(ValueError, match='^Workday password control unavailable.$'):
            account.fill_password([BrokenControl()], creating=True)
    records = json.loads(account.path.read_text()).values()
    unique = len({v['password'] for v in records}) == 2
    assert unique
