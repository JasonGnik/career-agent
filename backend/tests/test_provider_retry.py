import json
from threading import Event

import httpx
import pytest

from career_agent import apply_deck, worker
from career_agent.codex_provider import cli_failure
from career_agent.deck_offline import fixture_schema, seed
from career_agent.finder.backlog import Backlog
from career_agent.finder.criteria import Criteria
from career_agent.finder.demo import Demo
from career_agent.finder.graph import Finder
from career_agent.provider_retry import draft
from career_agent.providers import ProviderLimit, rate_limit
from career_agent.store import Store, ident, now

SCOPE = 'local-candidate'


def background(store, criteria=None):
    rid = ident()
    with store.db() as db:
        payload = dict(agent='finder', criteria=criteria or {})
        db.execute('INSERT INTO runs VALUES (?,?,?,?,?)', (rid, SCOPE, 'queued', json.dumps(payload), now()))
    return rid


def test_yes_jumps_an_older_search_and_promotes_existing_preparation(tmp_path):
    store = Store(tmp_path / 'deck-offline')
    Backlog(store, SCOPE)
    seed(store, SCOPE)
    older = background(store)
    apply_deck.enqueue_prep(store, SCOPE, 1, from_finder=True, from_review=True)
    assert store.claim(priority_only=True) is None
    apply_deck.enqueue_prep(store, SCOPE, 1, from_finder=True)
    card = apply_deck.execute_deck(store, store.claim(), reader=fixture_schema)
    accepted = apply_deck.decide(store, SCOPE, 1, action='accept', version=card['version'], anyway=True)
    assert store.claim()['id'] == accepted['apply_run_id']
    assert store.claim()['id'] == older


def test_yes_during_search_does_not_wait_for_search_to_end(tmp_path, monkeypatch):
    store = Store(tmp_path)
    rid = background(store)
    applied = Event()

    def search(store, run):
        with store.db() as db:
            apply_deck.queue(db, SCOPE, 1, 'fill', True)
        if applied.wait(3):
            store.finish(SCOPE, run['id'], 'completed', {})

    monkeypatch.setattr(worker, 'execute_finder', search)
    monkeypatch.setattr(apply_deck, 'execute_deck', lambda *_: applied.set())
    assert worker.tick(store, keep_tabs=True)[0]
    assert store.get_run(SCOPE, rid)['status'] == 'completed'


def test_finder_runs_without_subscription_or_retry(tmp_path, monkeypatch):
    monkeypatch.setenv('CAREER_MODEL_PROVIDER', 'codex')
    store = Store(tmp_path)
    criteria = Criteria(target_roles=['Analyst'], target_count=3, enabled_routes=['freehire_search'])
    rid = background(store, criteria.model_dump())

    class Limited(Demo):
        name = 'codex'

        def generate(self, messages, *args, **kwargs):
            pytest.fail('Finder must not call the subscription provider')

    def execute(store, scope, run_id, criteria):
        provider = Limited(criteria)
        return Finder(store, scope, run_id, criteria, provider.sources()).run()

    monkeypatch.setattr('career_agent.finder.queue.run_live', execute)
    monkeypatch.setattr(apply_deck, 'queue_found_jobs', lambda *a, **kw: None)
    assert worker.tick(store)[0]
    row = store.get_run(SCOPE, rid)
    assert row['status'] == 'completed'
    assert not worker.tick(Store(tmp_path), recover=True)[0]
    assert not store.get(SCOPE, 'finder_retry', rid)


def test_immediate_draft_only_backs_off_for_real_provider_errors(tmp_path, monkeypatch):
    store = Store(tmp_path)
    calls = []

    def request(store, scope, job_id, *, run_id):
        calls.append(job_id)
        if len(calls) <= 2:
            cli_failure('429 Too many requests')

    monkeypatch.setattr(apply_deck, 'draft_card_answers', request)
    first = draft(store, SCOPE, 8)
    assert draft(store, SCOPE, 8) == first
    assert calls == [8] and first['status'] == 'queued'
    assert not worker.tick(store)[0]
    older = background(store)
    monkeypatch.setattr('career_agent.store.now', lambda: first['retry_at'])
    assert worker.tick(store)[0]
    task = next(r for r in store.runs(SCOPE) if r['agent'] == 'draft_answers')
    assert task['status'] == 'queued'
    assert [e['payload']['delay_seconds'] for e in store.events(SCOPE, task['id'])] == [5, 10]
    monkeypatch.setattr('career_agent.store.now', lambda: task['retry_at'])
    assert worker.tick(store)[0]
    assert calls == [8, 8, 8]
    assert store.get_run(SCOPE, task['id'])['status'] == 'completed'
    assert store.claim()['id'] == older


def test_http_429_honors_retry_after_but_not_other_errors():
    request = httpx.Request('POST', 'https://example.invalid')
    error = rate_limit(httpx.HTTPStatusError('busy', request=request,
            response=httpx.Response(429, headers={'Retry-After': '90'})))
    assert error.retry_after == 90
    assert rate_limit(httpx.HTTPStatusError('invalid', request=request, response=httpx.Response(400))) is None


def test_rate_limited_audit_reuses_paid_draft_and_run_budget(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from career_agent.deck_writing import AUDIT, WRITE_ANSWERS
    from career_agent.grounded_writing import grounded_run

    store = Store(tmp_path)
    generated = []
    def generate(store, scope, run_id, provider, tool, *args):
        generated.append(tool['name'])
        if len(generated) == 2:
            raise ProviderLimit(60)
        if tool['name'] == 'draft_apply_answers':
            charge = store.reserve(scope, run_id, 0.5, 1, 0.5)
            store.settle(scope, charge, 0.5)
            return {'responses': []}
        return {'supported_indices': []}

    monkeypatch.setattr('career_agent.claim_checker.create_provider', lambda *a, **kw: SimpleNamespace())
    monkeypatch.setattr('career_agent.claim_checker.structured_result', generate)
    def request(store, scope, job_id, *, run_id):
        with grounded_run(store, scope, {'id': job_id}, 'facts', run_id,
                          result_type='answer_draft', summary='test') as call:
            WRITE_ANSWERS.run(call, {})
            AUDIT.run(call, {})

    monkeypatch.setattr(apply_deck, 'draft_card_answers', request)
    first = draft(store, SCOPE, 8)
    monkeypatch.setattr('career_agent.store.now', lambda: first['retry_at'])
    assert worker.tick(Store(tmp_path), recover=True)[0]
    assert generated == ['draft_apply_answers', 'check_apply_card', 'check_apply_card']
    writing, = [r for r in store.runs(SCOPE) if r['agent']=='writing']
    assert writing['status'] == 'completed'
    assert store.run_cost(SCOPE, writing['id'])['estimated_usd'] == 0.5
    assert not store.all(SCOPE, 'draft_retry')


def test_finder_yes_prioritizes_prep_and_draft_without_spending_on_card_open(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from career_agent.api import create_app

    root = tmp_path / 'deck-offline'
    app = create_app(root)
    store = app.state.store
    seed(store, SCOPE)
    client = TestClient(app)
    older = background(store)
    calls = []
    monkeypatch.setattr(apply_deck, 'can_draft', lambda: True)
    monkeypatch.setattr(apply_deck, 'draft_card_answers', lambda store, scope, job_id, **kw: calls.append(job_id))
    apply_deck.enqueue_prep(store, SCOPE, 1, from_finder=True, from_review=True)
    assert client.get('/apply-deck').is_success
    assert store.claim(priority_only=True) is None
    for _ in range(2):
        assert client.post('/finder/jobs/1/feedback', json={'feedback':'yes'}).is_success
    run = store.claim()
    assert run['payload']['stage'] == 'prepare'
    assert store.claim(priority_only=True) is None
    apply_deck.execute_deck(store, run, reader=fixture_schema)
    assert worker.tick(store)[0]
    assert calls == [1] and store.claim()['id'] == older


def test_clear_stops_followup_calls_and_late_draft_retries(tmp_path, monkeypatch):
    from career_agent.grounded_writing import grounded_run
    from career_agent.provider_retry import request_after_prep

    store = Store(tmp_path / 'deck-offline')
    Backlog(store, SCOPE)
    seed(store, SCOPE)
    monkeypatch.setattr(apply_deck, 'can_draft', lambda: True)
    card = dict(finder_id=1, status='ready')
    store.put(SCOPE, 'apply_card', 'finder-1', card)
    request_after_prep(store, SCOPE, card)
    run = store.claim()
    rid = run['payload']['draft_run_id']

    def request(store, scope, job_id, *, run_id):
        with grounded_run(store, scope, {'id': 'finder-1'}, {}, run_id,
                          result_type='answer_draft', summary='test'):
            charge = store.reserve(scope, run_id, 0.5, 2, 2)
            assert apply_deck.clear_found_jobs(store, scope, 'default', 1) == 1
            store.settle(scope, charge, 0.2)
            with pytest.raises(ValueError, match='cleared'):
                store.reserve(scope, run_id, 0.5, 2, 2)
            raise ProviderLimit(60)

    monkeypatch.setattr(apply_deck, 'draft_card_answers', request)
    draft(store, SCOPE, 1, run)
    request_after_prep(store, SCOPE, card)
    store.recover()
    assert store.claim() is None
    assert store.get_run(SCOPE, rid)['status'] == 'interrupted'
    assert store.get_run(SCOPE, run['id'])['status'] == 'interrupted'
    assert store.run_cost(SCOPE, rid)['estimated_usd'] == 0.2
    assert not [r for r in store.runs(SCOPE) if r['status'] == 'queued']
