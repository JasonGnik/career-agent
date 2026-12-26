"""Account-gate invariants without an employer or real credentials."""
import json
from pathlib import Path

import pytest

from career_agent import account_gate
from career_agent.generic_application import parse_deck_posting


JOB = 'https://eeho.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_45001/job/42'
POSTING = parse_deck_posting(JOB)
EMAIL = 'candidate@example.invalid'


def test_off_by_default_and_only_postings(monkeypatch):
    monkeypatch.setattr(account_gate, "adapter", lambda p: object() if p == POSTING else None)
    monkeypatch.delenv('CAREER_CANDIDATE_DRAFT_ONLY', raising=False)
    assert account_gate.prepare(POSTING) is None
    monkeypatch.setenv('CAREER_CANDIDATE_DRAFT_ONLY', '1')
    assert account_gate.is_gate(account_gate.prepare(POSTING))
    for url in (JOB + '/apply', JOB + '?action=submit', JOB.replace('.fa.', '.bogus.'), JOB.replace('oraclecloud.com','example.org')):
        assert account_gate.prepare(parse_deck_posting(url)) is None


def test_never_reregister_a_reserved_identity(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / 'evals/readiness'))
    from candidate import account_for

    ledger = tmp_path / 'ledger.jsonl'
    ledger.touch()
    posting = parse_deck_posting('https://example.taleo.net/careersection/200/jobdetail.ftl?job=01')
    with account_for(tmp_path, posting, EMAIL) as account:
        assert account.status() is None
    assert not ledger.read_text()
    with account_for(tmp_path, posting, EMAIL) as account:
        account.fill_password([], creating=True)
        assert account.status() == 'reserved'
    with account_for(tmp_path, posting, EMAIL) as account:
        with pytest.raises(ValueError, match='already exists'):
            account.fill_password([], creating=True)
    with pytest.raises(ValueError, match='conflict'), account_for(tmp_path, posting, 'other@example.invalid'):
        pass
    assert json.loads(ledger.read_text()) == dict(site=posting.host, email=EMAIL, password_file=str(account.path))


def test_gate_handoff_asks_the_walker_and_returns_drafts(monkeypatch, tmp_path):
    from career_agent import generic_walk
    from career_agent.ats_schema import FormField
    from career_agent.deck_offline import seed
    from career_agent.finder.backlog import Backlog
    from career_agent.store import Store

    monkeypatch.setenv('CAREER_CANDIDATE_DRAFT_ONLY', '1')
    monkeypatch.setattr(account_gate, 'adapter', lambda _: object())
    store = Store(tmp_path / 'deck-offline')
    scope = 'local-candidate'
    Backlog(store, scope)
    seed(store, scope)
    form = account_gate.prepare(POSTING)
    card = dict(files={}, hashes={}, job=dict(title='Operations', company='Example', url=JOB),
                answers={account_gate.EMAIL: dict(value=EMAIL)})
    flow = account_gate.Wizard(store, scope, card, form, None, lambda *args: None)
    flow.page = type('Page', (), {'url': JOB, 'goto': lambda *args, **kwargs: None})()
    monkeypatch.setattr(flow, 'challenge', lambda: None)
    field = FormField(id='0:generic_0', name='email', label='Email', type='email', raw_type='email', required=True)
    monkeypatch.setattr(generic_walk, 'walk', lambda *args, **kwargs: dict(
        status='review', reason='Reached the review page. Nothing was sent.', fields=[field], pages=[], proposals={},
        submit_clicked=False))
    with pytest.raises(account_gate.Handoff, match='Review the drafted answers'):
        flow.handoff_walk()
    assert flow.gaps['status'] == 'needs_you'
    assert flow.gaps['answers']['0:generic_0']['value'] == EMAIL
    assert flow.gaps['answers'][account_gate.EMAIL]['value'] == EMAIL
    assert not flow.gaps['missing']
    assert account_gate.is_gate(form.model_validate(flow.gaps['form']))
    seen = []

    def approved_walk(*args, **kwargs):
        seen.append(kwargs.get('approved') is not None)
        return dict(status='review', reason='Reached the review page. Nothing was sent.',
                    fields=[], pages=[dict(readback=[])], submit_clicked=False)

    monkeypatch.setattr(generic_walk, 'walk', approved_walk)
    flow.card = dict(card, answers=flow.gaps['answers'], form=flow.gaps['form'])
    flow.form = form.model_validate(flow.gaps['form'])
    flow.handoff_walk()
    assert seen == [True] and flow.finished


def test_unsupported_list_returns_to_card_and_keeps_matching_edit(monkeypatch, tmp_path):
    from career_agent.ats_schema import FormField, Option
    from career_agent.deck_offline import seed
    from career_agent.finder.backlog import Backlog
    from career_agent.store import Store

    monkeypatch.setenv('CAREER_CANDIDATE_DRAFT_ONLY', '1')
    monkeypatch.setattr(account_gate, 'adapter', lambda _: object())
    store = Store(tmp_path / 'deck-offline')
    scope = 'local-candidate'
    Backlog(store, scope)
    seed(store, scope)
    form = account_gate.prepare(POSTING)
    card = dict(files={}, hashes={}, job=dict(title='Operations', company='Example', url=JOB),
                answers={account_gate.EMAIL: dict(value=EMAIL)})
    flow = account_gate.Wizard(store, scope, card, form, None, lambda *args: None)
    flow.page = None
    monkeypatch.setattr(flow, 'challenge', lambda: None)
    field = FormField(id='license', name='license', type='single_select', raw_type='select',
                      label='Do you hold a current flight instructor license?', required=True,
                      options=[Option(value=s, label=s) for s in ('Yes', 'No')])
    with pytest.raises(account_gate.Handoff, match='Needs review.*flight instructor'):
        flow.draft([field], 'Qualifications')
    assert flow.gaps['status'] == 'needs_you'
    assert not flow.gaps['answers']['license']['value']
    assert flow.gaps['answers']['license']['needs_review']
    flow.form = form.model_validate(flow.gaps['form'])
    assert account_gate.is_gate(flow.form)
    card.update(flow.gaps)
    card['answers']['license'].update(value='No', source='job_answer')
    assert flow.draft([field], 'Qualifications').answers['license'].value == 'No'


def test_resumed_registration_holds_ledger_lock_before_recovery(tmp_path, monkeypatch):
    import fcntl
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / 'evals/readiness'))
    from candidate import account_for

    (tmp_path / 'ledger.jsonl').touch()
    posting = parse_deck_posting('https://example.taleo.net/careersection/ex/jobdetail.ftl?job=01')
    with account_for(tmp_path, posting, EMAIL) as account:
        account.fill_password([], creating=True)
        account.mark('created')
    with (tmp_path / 'lock').open('a') as lock:
        with account_for(tmp_path, posting, EMAIL) as account:
            with pytest.raises(BlockingIOError):
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            account.mark('signed_in')
        with account_for(tmp_path, posting, EMAIL):
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
