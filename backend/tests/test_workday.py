import json
import re
from contextlib import contextmanager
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

SCOPE = 'fictional-candidate'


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
    assert card['status'] == 'ready'
    apply_deck.decide(store, SCOPE, 2, action='accept', version=card['version'])
    run = store.claim()
    card = apply_deck.execute_deck(store, run)
    assert card['authorized_submit'] is False
    # Finalize and disallowed methods stay blocked. A draft write (address) may run while the Review summary loads.
    assert not any(path.endswith(('/finalize','/wrong-method')) for _, path in seen)
    assert apply_deck.execute_deck(store, run)['version'] == card['version']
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


@pytest.mark.parametrize('open_posting', [True, False])
def test_public_prep_is_one_get_and_no_writer(store, monkeypatch, open_posting):
    calls = []
    def handle(req):
        calls.append((req.method, str(req.url)))
        return httpx.Response(200, json={'jobPostingInfo':{**DETAILS, 'canApply':open_posting}})
    monkeypatch.setattr(apply_deck, 'metered_calls', lambda *a, **k: pytest.fail('Unexpected model setup'))
    card = prepare(store, offline=False, transport=httpx.MockTransport(handle))
    assert calls == [('GET','https://' + HOST + API)]
    assert card['cost_usd'] == 0
    if open_posting:
        assert card['status'] == 'ready' and card['form']['fields'] == [] and card['letter'] == ''
        assert card['job']['description'] == 'Build reporting tools for fictional instruments.'
        assert 'Workday questions appear after sign-in' in card['flags'][0]
    else:
        assert card['status'] == 'needs_manual' and 'closed' in card['reason']


def test_create_then_sign_in_and_stop_at_review(store, monkeypatch, capfd):
    card, seen = run_browser(store, monkeypatch)
    assert card['status'] == 'dry_run_filled', card['reason']
    assert card['reason'] == 'Reached Workday Review; not submitted (dry run)'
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
    assert repeat['status'] == 'dry_run_filled' and ('POST','/en-US/Careers/login') in seen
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
    assert card['status'] == 'dry_run_filled' and ('POST','/en-US/Careers/login') in seen


def test_required_gaps_recorded_before_continuing(store, monkeypatch):
    label = 'Which instrument certification do you hold?'
    card, seen = run_browser(store, monkeypatch, 'unknown')
    assert card['status'] == 'needs_you' and card['reason'] == 'Workday needs answers: ' + label
    gaps = [r['label'] for r in card['readback'] if r['status'] == 'blank-required']
    assert gaps == [label]
    assert any(f['label'] == label for f in card['form']['fields'])
    assert card['missing']
    bank, = store.all(SCOPE, 'question_bank')
    assert bank['label'] == label and bank['count'] == 1 and bank['finder_id'] == 2
    assert seen.count(('POST','/wday/cxs/example/jobapplication/fictional/source')) == 2


def test_disclosure_terms_auto_checked_on_accept(store, monkeypatch):
    card, seen = run_browser(store, monkeypatch, 'consent')
    assert card['status'] == 'dry_run_filled', card['reason']
    assert not store.all(SCOPE, 'question_bank')
    assert any(r.get('label') == 'I accept the disclosure terms' and r.get('source') == 'accept authorization'
               for r in card['readback'])
    assert seen.count(('POST','/wday/cxs/example/jobapplication/fictional/source')) == 5


@pytest.mark.parametrize('mode', ['choices','consent'])
def test_explicit_choices_and_narrow_disclosure_consent(store, monkeypatch, mode):
    configure(store, standard_answers=[{'match':['hear about us'], 'answer':'Career Fair'},
                                       {'match':['previously employed'], 'answer':'No'}],
              workday_disclosure_consents=['I accept the disclosure terms'])
    card, _ = run_browser(store, monkeypatch, mode)
    assert card['status'] == 'dry_run_filled', card['reason']
    assert not store.all(SCOPE,'question_bank')
    assert any(r.get('source') == ('standard answer' if mode=='choices' else 'profile consent') for r in card['readback'])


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
