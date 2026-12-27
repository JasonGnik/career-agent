from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import json

from fastapi.testclient import TestClient
import pytest

from career_agent.api import create_app, LOCAL_SCOPE as SCOPE
from career_agent.store import now


@pytest.fixture
def client(tmp_path):
    return TestClient(create_app(tmp_path))


def test_budget_prevents_overbooking_and_recovers_after_settlement(client):
    store = client.app.state.store
    for invalid in (-1, True, '2', 'nan'):
        assert client.put('/costs/budget', json={'cap_usd': invalid}).status_code == 422
    assert client.put('/costs/budget', json={'cap_usd': .25}).is_success

    def reserve(i):
        try:
            return store.reserve(SCOPE, str(i), .25, 5, 5)
        except ValueError as exc:
            assert 'Daily' in str(exc)

    with ThreadPoolExecutor(2) as pool:
        charge, = filter(None, pool.map(reserve, range(2)))
    budget = client.get('/costs/budget').json()
    assert budget['paused'] and budget['settled_usd'] == 0 and budget['held_usd'] == .25
    store.settle(SCOPE, charge, .1)
    assert not client.get('/costs/budget').json()['paused']
    store.settle(SCOPE, store.reserve(SCOPE, 'new', .15, 5, 5), .15)
    assert client.get('/costs/budget').json()['paused']
    assert not client.put('/costs/budget', json={'cap_usd': None}).json()['paused']


def test_report_reconciles_retries_subscriptions_and_submissions(client):
    store = client.app.state.store
    job = dict(company='Example', title='Designer', ats='greenhouse')
    store.put(SCOPE, 'application', 'finder-4', dict(job=job, submitted_at=now()))
    store.put(SCOPE, 'application', 'dry', dict(job=job, status='filled'))
    with store.db() as db:
        db.execute('INSERT INTO runs VALUES (?,?,?,?,?)', ('run', SCOPE, 'done', json.dumps({'finder_id':4}), now()))
    meta = dict(call_id='api', stage='card_extract', model='example', provider='anthropic')
    for i in range(2):
        charge = store.reserve(SCOPE, 'run', .5, 5, 5)
        store.event(SCOPE, 'run', 'request_started', dict(meta, charge_id=charge))
    store.settle(SCOPE, charge, .01234)
    store.event(SCOPE, 'run', 'usage', dict(meta, charge_id=charge, estimated_usd=99, input_tokens=12,
                                            cache_read_input_tokens=3, output_tokens=5))
    cli = dict(provider='codex', model='test', stage='application_navigation', call_id='cli')
    store.event(SCOPE, 'run', 'model_request', cli)
    store.event(SCOPE, 'run', 'usage', dict(cli, input_tokens=30, cached_input_tokens=20, output_tokens=4))
    store.event(SCOPE, 'run', 'model_request', dict(cli, call_id='failed'))
    store.event('other', 'run', 'usage', dict(cli, model='private'))
    report = client.get('/costs').json()
    assert report['submitted'] == 1
    assert all('Example' in r['application'] and r['ats'] == 'greenhouse' for r in report['rows'])
    assert sum(r['calls'] for r in report['rows']) == 4
    assert sum(r['pending'] for r in report['rows']) == 1
    assert sum(r['settled_usd'] or 0 for r in report['rows']) == .01234
    assert all(r['settled_usd'] is None for r in report['rows'] if r['billing'] == 'subscription')
    assert {(r['stage'], r['input_tokens']) for r in report['rows'] if r['input_tokens']} == {
        ('Form fill', 30), ('Fit extraction', 15)}
    week = client.get('/costs?period=week').json()
    start = date.fromisoformat(week['start'])
    assert start.weekday() == 0 and date.fromisoformat(week['end']) == start + timedelta(days=6)
    assert week['rows'] == report['rows']
    assert client.get('/costs?date=2020-01-01').json()['rows'] == []


def test_subscription_counted_on_start_day_with_late_usage(client):
    from career_agent.costs import midnight
    store = client.app.state.store
    today = date.today()
    yesterday = today - timedelta(days=1)
    meta = dict(provider='codex', call_id='one', model='test', stage='essay',
                application_job_id='finder-7', reasoning_effort='medium')
    store.event(SCOPE, 'overnight', 'model_request', meta)
    with store.db() as db:
        db.execute("UPDATE events SET created_at=? WHERE run_id='overnight'", (midnight(yesterday),))
    store.event(SCOPE, 'overnight', 'usage', dict(meta, input_tokens=10, cached_input_tokens=4,
                                                  output_tokens=5, reasoning_output_tokens=2))
    assert not client.get('/costs').json()['rows']
    row, = client.get(f'/costs?date={yesterday}').json()['rows']
    assert row['application'] == 'finder-7' and row['reasoning_effort'] == 'medium'
    assert (row['input_tokens'], row['cached_input_tokens']) == (10, 4)
    assert (row['output_tokens'], row['reasoning_output_tokens']) == (5, 2)


def test_zero_cap_stops_cli_before_login_and_resets_daily(client, monkeypatch):
    from career_agent import codex_provider, providers
    from career_agent.costs import midnight
    store = client.app.state.store
    monkeypatch.setenv('CAREER_MODEL_PROVIDER', 'codex')
    monkeypatch.setenv('CAREER_ALLOW_LIVE', '1')
    monkeypatch.setattr(codex_provider.shutil, 'which', lambda _: '/fake/codex')
    provider = providers.create_provider(store, SCOPE, 'run')
    monkeypatch.setattr(provider, 'login', lambda *a, **kw: pytest.fail('CLI invoked'))
    client.put('/costs/budget', json={'cap_usd': 0})
    with pytest.raises(providers.BudgetStop, match='Daily'):
        provider.generate([], [], 'fixture')
    assert not store.events(SCOPE, 'run')
    client.put('/costs/budget', json={'cap_usd': 1})
    store.reserve(SCOPE, 'run', 1, 5, 5)
    assert client.get('/costs/budget').json()['paused']
    with store.db() as db:
        db.execute('UPDATE charges SET created_at=?', (midnight(date.today() - timedelta(days=1)),))
    assert not client.get('/costs/budget').json()['paused']


def test_all_time_counts_distinct_milestones_and_scopes_legacy_records(client):
    store = client.app.state.store
    prior = (date.today() - timedelta(days=2)).isoformat() + 'T12:00:00+00:00'
    events = [dict(status='submitted', occurred_at=prior), dict(status='interview', occurred_at=now())]
    store.put(SCOPE, 'application', 'one', dict(status='offer', events=events + events))
    store.put(SCOPE, 'application', 'legacy', dict(status='interview'))
    store.put(SCOPE, 'application', 'practice', dict(status='dry_run_filled'))
    store.put('other', 'application', 'private', dict(status='interview'))
    historical = client.get('/costs?period=all').json()
    assert historical['submitted'] == historical['interviews'] == 2
    today = client.get('/costs?period=day').json()
    assert today['submitted'] == 1 and today['interviews'] == 2


def test_invalid_paid_answers_still_count_tokens(client, monkeypatch):
    from career_agent import answer_fill

    def invalid(*args, **kwargs):
        raise answer_fill.InvalidAnswers(dict(input_tokens=11, output_tokens=3))

    provider = ('meta', 'medium')
    monkeypatch.setattr(answer_fill, 'settings', lambda _: dict(
        CAREER_TOTAL_CAP_USD=5, CAREER_RUN_CAP_USD=1, META_MODEL_API_KEY=''))
    monkeypatch.setattr(answer_fill, 'answer_provider', lambda _: provider)
    monkeypatch.setattr(answer_fill, 'request_answers', invalid)
    with pytest.raises(answer_fill.InvalidAnswers):
        answer_fill.fill(client.app.state.store, SCOPE, 'run', provider, [], [], {}, date.today())
    row, = client.get('/costs').json()['rows']
    assert row['calls'] == 1 and row['settled_usd'] > 0
    assert (row['input_tokens'], row['output_tokens']) == (11, 3)


def test_overlapping_answer_usage_matches_charge(client):
    from career_agent.costs import calls

    store = client.app.state.store
    charges = [store.reserve(SCOPE, 'run', 1, 5, 5) for _ in range(2)]
    for charge, amount in zip(charges, [.1, .2]):
        store.event(SCOPE, 'run', 'request_started', dict(charge_id=charge, tool='fill_answers'))
        store.settle(SCOPE, charge, amount)
    for charge, tokens in zip(charges, [11, 22]):
        store.event(SCOPE, 'run', 'answer_usage', dict(charge_id=charge, provider='meta',
                                                      usage=dict(input_tokens=tokens)))
    with store.db() as db:
        result = {amount: meta.get('input_tokens') for _, _, amount, meta in calls(db, SCOPE, '', 'z')}
    assert result == {.1: 11, .2: 22}


def test_answer_settlement_is_atomic_and_idempotent(client):
    import sqlite3

    store = client.app.state.store
    charge = store.reserve(SCOPE, 'run', 1, 5, 5)
    usage = dict(provider='meta', usage=dict(input_tokens=11))
    with store.db() as db:
        db.execute("""CREATE TRIGGER interrupt BEFORE INSERT ON events
                      BEGIN SELECT RAISE(ABORT, 'interrupted'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        store.settle(SCOPE, charge, .1, answer_usage=usage)
    assert store.usage(SCOPE) == {'held': 1, 'actual': 0}
    with store.db() as db:
        db.execute('DROP TRIGGER interrupt')
    for _ in range(2):
        store.settle(SCOPE, charge, .1, answer_usage=usage)
    event, = store.events(SCOPE, 'run')
    assert event['payload'] == dict(usage, charge_id=charge)


@pytest.mark.parametrize('count', [1, 2])
def test_legacy_answer_usage_requires_unambiguous_charge(client, count):
    store = client.app.state.store
    for _ in range(count):
        charge = store.reserve(SCOPE, 'run', 1, 5, 5)
        store.event(SCOPE, 'run', 'request_started', dict(charge_id=charge, tool='fill_answers'))
        store.settle(SCOPE, charge, .1)
    store.event(SCOPE, 'run', 'answer_usage', dict(provider='meta', usage=dict(input_tokens=11)))
    rows = client.get('/costs').json()['rows']
    assert sum(row['input_tokens'] or 0 for row in rows) == (11 if count == 1 else 0)


def test_costs_budget_and_tracker_share_local_day_across_dst(client, monkeypatch):
    import time
    from career_agent.applications import tracker_summary
    from career_agent.costs import daily_budget

    if not hasattr(time, 'tzset'):
        pytest.skip('requires POSIX timezone switching')
    store = client.app.state.store
    stamp = '2026-03-09T06:30:00+00:00'  # Sunday in California, Monday in Chicago.
    row = dict(id='boundary', status='submitted', submitted_at=stamp,
               events=[dict(status='submitted', occurred_at=stamp, origin='browser_confirmation')])
    store.put(SCOPE, 'application', 'boundary', row)
    charge = store.reserve(SCOPE, 'boundary', .25, 5, 5)
    store.settle(SCOPE, charge, .15)
    with store.db() as db:
        db.execute('UPDATE charges SET created_at=? WHERE id=?', (stamp, charge))
    try:
        with monkeypatch.context() as patch:
            patch.setenv('TZ', 'America/Los_Angeles')
            time.tzset()
            assert store.preferences(SCOPE)['timezone'] == 'America/Chicago'
            with store.db() as db:
                budget = daily_budget(db, SCOPE, stamp)
            assert budget['today'] == date(2026, 3, 8) and budget['settled_usd'] == .15
            sunday = client.get('/costs?date=2026-03-08').json()
            monday = client.get('/costs?date=2026-03-09').json()
            assert sunday['submitted'] == 1 and [r['settled_usd'] for r in sunday['rows']] == [.15]
            assert monday['submitted'] == 0 and not monday['rows']
            assert tracker_summary(store, SCOPE, rows=[row])['daily'] == [
                dict(date='2026-03-08', submitted=1, dry_run_filled=0)]
    finally:
        time.tzset()
