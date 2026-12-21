import json
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

import httpx
import pytest

from career_agent.apply_deck import enqueue_prep, execute_deck, transition
from career_agent.deck_offline import fixture_schema, seed
from career_agent.finder.backlog import Backlog
from career_agent.form_retry import recover_preparations
from career_agent.store import Store, now
from career_agent.worker import tick

SCOPE = 'local-candidate'


@pytest.fixture
def store(tmp_path):
    store = Store(tmp_path / 'deck-offline')
    Backlog(store, SCOPE)
    seed(store, SCOPE)
    with store.db() as db:
        for i in (2, 3):
            url = f'https://jobs.ashbyhq.com/example/00000000-0000-0000-0000-00000000000{i}'
            job = dict(company='Example Studio', title='Engineer', url=url, employer_url=url, ats='ashby',
                       location='United States', description='Develop analytical software.')
            db.execute("""INSERT INTO finder_jobs(id,scope,run_id,canonical_url,company_key,route,posting,created_at)
                VALUES (?,?,'fixture',?,'example','fixture',?,?)""", (i, SCOPE, url, json.dumps(job), now()))
    return store


def schema(posting):
    return fixture_schema(posting).model_copy(update={'ats': posting.ats})


def limited(posting, header=''):
    response = httpx.Response(429, headers={'Retry-After': header}, request=httpx.Request('GET', posting.source_url))
    response.raise_for_status()


@pytest.mark.parametrize('as_date', [True, False])
def test_429_waits_across_restart_and_spaces_sibling_jobs_without_blocking_other_boards(store, monkeypatch, as_date):
    stamp = datetime.now(timezone.utc).replace(microsecond=0)
    monkeypatch.setattr('career_agent.store.now', lambda: stamp.isoformat())
    monkeypatch.setattr('career_agent.form_retry.now', lambda: stamp.isoformat())
    deadline = stamp + timedelta(minutes=5)
    header = format_datetime(deadline, usegmt=True) if as_date else '300'
    for i in (2, 3, 1):
        enqueue_prep(store, SCOPE, i)
    first = execute_deck(store, store.claim(), reader=lambda p: limited(p, header))
    assert first['status'] == 'preparing'
    assert first['retry_at'] == deadline.isoformat()
    sibling = execute_deck(store, store.claim(), reader=lambda _: pytest.fail('contacted a rate-limited board'))
    assert sibling['retry_at'] > first['retry_at']
    assert execute_deck(store, store.claim(), reader=schema)['finder_id'] == 1
    store = Store(store.app_path.parent)
    store.recover()
    assert store.claim() is None
    for item in (first, sibling):
        stamp = datetime.fromisoformat(item['retry_at'])
        run = store.claim()
        assert run['payload']['stage'] == 'prepare'
        assert run['id'] == item['prep_run_id']
        ready = execute_deck(store, run, reader=schema)
        assert ready['status'] == 'ready' and not ready.get('reason') and not ready.get('retry_at')
        assert not store.claim()
    assert not store.all(SCOPE, 'submission_attempt')


def test_backoff_grows_then_returns_to_manual_retry(store, monkeypatch):
    stamp = datetime.now(timezone.utc)
    monkeypatch.setattr('career_agent.store.now', lambda: stamp.isoformat())
    monkeypatch.setattr('career_agent.form_retry.now', lambda: stamp.isoformat())
    enqueue_prep(store, SCOPE, 2)
    for seconds in (60, 120, 240, 480):
        item = execute_deck(store, store.claim(), reader=limited)
        stamp += timedelta(seconds=seconds)
        assert item['retry_at'] == stamp.isoformat()
    item = execute_deck(store, store.claim(), reader=limited)
    assert item['status'] == 'needs_manual' and 'limiting' in item['reason']
    recover_preparations(store)
    stamp += timedelta(days=1)
    assert not store.claim()
    assert enqueue_prep(store, SCOPE, 2, retry=True)['status'] == 'preparing'


@pytest.mark.parametrize('block', ['attempt', 'live', 'submitted', 'uncertain', 'skipped', None])
def test_worker_restores_only_unsubmitted_legacy_placeholder_failures(store, block):
    enqueue_prep(store, SCOPE, 2)
    card = execute_deck(store, store.claim(), reader=schema)
    with store.db() as db:
        transition(db, SCOPE, card, 'needs_manual', attachment_mode='placeholder',
                   reason='Dry run blocked the Ashby upload. The attachment could not be verified.',
                   accepted_at=now(), authorized_submit=block == 'live', submit_clicked=None if block == 'uncertain' else False)
        if block == 'skipped':
            db.execute("UPDATE finder_jobs SET status='skipped' WHERE id=2")
    if block == 'attempt':
        store.put(SCOPE, 'submission_attempt', 'finder-2', {'status': 'claimed'})
    if block == 'submitted':
        store.put(SCOPE, 'application', 'finder-2', {'status': 'submitted', 'submitted_at': now()})
    assert tick(store, recover=True) == (False, True)
    result = store.get(SCOPE, 'apply_card', 'finder-2')
    if block:
        assert result['status'] == 'needs_manual'
    else:
        assert result['status'] == 'ready' and result['answers'] == card['answers']
        assert not result['accepted_at'] and not result['authorized_submit'] and not result['apply_run_id']
        assert tick(store, recover=True) == (False, True)
        assert result == store.get(SCOPE, 'apply_card', 'finder-2')
        assert not store.all(SCOPE, 'submission_attempt')


def test_startup_requeues_stale_errors_once_and_never_replays_a_fill(store, monkeypatch):
    monkeypatch.setattr('career_agent.form_retry.settings', lambda _: {'CAREER_ALLOW_LIVE': '1'})
    for i, reason in enumerate(('Prepare stopped (ValidationError).', 'Ashby application form request returned HTTP 429.',
                                'Employer form could not be verified against the approved card.'), 1):
        enqueue_prep(store, SCOPE, i)
        card = execute_deck(store, store.claim(), reader=schema)
        with store.db() as db:
            transition(db, SCOPE, card, 'needs_manual', reason=reason,
                       accepted_at=now() if i == 3 else None, authorized_submit=False, submit_clicked=False)
    recover_preparations(store)
    recover_preparations(store)
    for _ in range(3):
        run = store.claim()
        assert run['payload']['stage'] == 'prepare'
        card = execute_deck(store, run, reader=schema)
        assert not card['accepted_at'] and not card['authorized_submit']
        if card['job']['ats'] == 'ashby':
            assert card['status'] == 'preparing' and card.get('retry_at')
        else:
            assert card['status'] == 'ready'
    assert not store.claim() and not store.all(SCOPE, 'submission_attempt')
