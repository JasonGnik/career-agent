"""Offline Finder UI endpoints through the same worker tick as the daemon."""
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from fastapi.testclient import TestClient

from career_agent.api import LOCAL_SCOPE, create_app
from career_agent.finder.backlog import Backlog
from career_agent.finder.demo import Demo
from career_agent.finder.runtime import DEMO_SCOPE, demo_store
from career_agent.providers import ModelReply
from career_agent.worker import tick


@pytest.fixture
def workspace(tmp_path):
    app = create_app(tmp_path)
    return TestClient(app), app.state.store


def test_criteria_validate_and_survive_api_restart(workspace, tmp_path):
    client, _ = workspace
    initial = client.get('/finder/criteria').json()
    changed = {**initial, 'seed_titles': ['Research Analyst'], 'target_count': 4, 'max_years_required': None}
    assert client.put('/finder/criteria', json=changed).json() == changed
    for invalid in [{'target_count': 0}, {'remote_ok': 'yes'}, {'enabled_routes': ['typo']}, {'surprise': 1}]:
        assert client.put('/finder/criteria', json={**changed, **invalid}).status_code == 422
    assert TestClient(create_app(tmp_path)).get('/finder/criteria').json() == changed


def test_queued_demo_streams_progress_restores_backlog_and_labels(workspace, tmp_path, monkeypatch):
    client, store = workspace
    criteria = client.get('/finder/criteria').json()
    client.put('/finder/criteria', json={**criteria, 'target_count': 3, 'enabled_routes': ['lever_site_search']})
    response = client.post('/finder/runs', json={'dry_run': True})
    assert response.status_code == 202
    run = response.json()
    rid = run['id']
    assert run['status'] == 'queued' and run['dry_run']
    assert client.post('/finder/runs', json={'dry_run': True}).json()['id'] == rid
    assert client.get('/finder/runs/latest?dry_run=true').json() == run
    assert client.get('/finder/runs/latest?dry_run=false').json() is None
    client.put('/finder/criteria', json={**criteria, 'target_count': 1})
    entered, release = Event(), Event()
    generate = Demo.generate
    def delayed(self, messages, tools, system, *, stage, output_limit):
        if stage.startswith('finder_judge/'):
            entered.set()
            assert release.wait(10)
        return generate(self, messages, tools, system, stage=stage, output_limit=output_limit)
    monkeypatch.setattr(Demo, 'generate', delayed)
    url = f'/finder/runs/{rid}/events'
    with ThreadPoolExecutor(1) as executor:
        future = executor.submit(tick, store)
        try:
            assert entered.wait(10)
            current = client.get(url).json()
            assert current['run']['status'] == 'running'
            assert any(e['kind'] == 'rewrite' and e['titles'] for e in current['events'])
            judging = next(e for e in current['events'] if e['kind'] == 'judge_started')
            assert judging['progress']['jobs_found'] >= 1 and judging['title_variant']
            cursor = current['events'][-1]['id']
        finally:
            release.set()
        assert future.result() == (True, True)
    last = client.get(url, params={'after': cursor}).json()
    assert all(e['id'] > cursor for e in last['events'])
    assert last['run']['status'] == 'completed' and last['run']['target_count'] == 3
    final = last['events'][-1]
    assert final['kind'] == 'summary' and final['overall']['good_saved'] == 3
    assert final['routes']['lever_site_search']['cost_usd'] == 0
    assert client.get('/finder/backlog?dry_run=false').json() == []
    endpoint = '/finder/backlog?dry_run=true'
    jobs = client.get(endpoint).json()
    assert len(jobs) == 3 and jobs == sorted(jobs, key=lambda r: -r['rank_score'])
    assert {'location', 'url', 'title', 'company', 'reason', 'tier', 'posted_at', 'score', 'route'} <= jobs[0].keys()
    first, second = [j['id'] for j in jobs[:2]]
    assert client.post(f'/finder/jobs/{first}/feedback?dry_run=false', json={'feedback': 'yes'}).status_code == 404
    assert client.post(f'/finder/jobs/{first}/feedback?dry_run=true', json={'feedback': 'yes'}).json()['status'] == 'saved'
    assert client.post(f'/finder/jobs/{second}/feedback?dry_run=true', json={'feedback': 'no'}).json()['status'] == 'skipped'
    after = client.get(endpoint).json()
    assert {j['id'] for j in after} == {j['id'] for j in jobs} - {second}
    assert next(j for j in after if j['id'] == first)['feedback'] == 'yes'
    assert Backlog(demo_store(tmp_path), DEMO_SCOPE).agreement()['agreement_pct'] == 50
    assert store.run_cost(LOCAL_SCOPE, rid)['charges'] == []


def test_paused_worker_executes_only_demo_and_live_gate_fails_clearly(workspace, monkeypatch):
    client, store = workspace
    monkeypatch.setenv('CAREER_CONFIG_ENV_ONLY', '1')
    monkeypatch.setenv('CAREER_ALLOW_LIVE', '0')
    refusal = client.post('/finder/runs', json={'dry_run': False})
    assert refusal.status_code == 409 and 'Live calls are disabled' in refusal.json()['detail']
    assert client.post('/finder/runs', json={'dry_run': 'false'}).status_code == 422
    queued = store.enqueue(LOCAL_SCOPE, {'mode': 'anthropic'})
    store.start_experiment_budget(1)
    store.pause_experiment_budget('offline test')
    demo = client.post('/finder/runs', json={}).json()
    assert tick(store) == (True, True)
    assert client.get('/finder/runs/' + demo['id']).json()['status'] == 'completed'
    assert store.get_run(LOCAL_SCOPE, queued)['status'] == 'queued'
    assert client.get('/finder/runs/' + queued + '/events').status_code == 404


def test_events_paging_is_scoped_and_omits_provider_payloads(workspace, tmp_path):
    client, store = workspace
    rid = client.post('/finder/runs', json={}).json()['id']
    demo = demo_store(tmp_path)
    demo.event(DEMO_SCOPE, rid, 'model_request', {'profile': 'test private fact'})
    demo.event('other', rid, 'finder_test', {'reason': 'other scope'})
    store.event(LOCAL_SCOPE, rid, 'finder_test', {'reason': 'wrong database'})
    for _ in range(202):
        demo.event(DEMO_SCOPE, rid, 'finder_search', {'route': 'lever_site_search', 'urls': ['private test URL']})
    path = f'/finder/runs/{rid}/events'
    first = client.get(path).json()
    assert len(first['events']) == 200 and first['has_more']
    assert all(e['kind'] == 'search' and 'urls' not in e for e in first['events'])
    next_page = client.get(path, params={'after': first['events'][-1]['id']}).json()
    assert len(next_page['events']) == 2 and not next_page['has_more']
    assert client.get(path, params={'after': -1}).status_code == 422


def test_incremental_job_decisions_explain_each_branch_outcome(workspace, tmp_path, monkeypatch):
    client, store = workspace
    route = 'lever_site_search'
    title = 'Data Analyst'
    criteria = {**client.get('/finder/criteria').json(), 'seed_titles': [title],
                'enabled_routes': [route], 'target_count': 2, 'backlog_cap': 1}
    assert client.put('/finder/criteria', json=criteria).status_code == 200
    # A malformed rewrite falls back to one seed, giving the example a stable order.
    judgment = {'tier': 'stretch', 'score': 68, 'reason': 'Relevant reporting experience.'}
    def generate(self, messages, tools, system, *, stage, output_limit):
        reply = {} if stage == 'finder_rewrite' else judgment
        return ModelReply([{'type': 'text', 'text': json.dumps(reply)}])

    def feed(self, ats, board, *, title, eu=False):
        row = {'company': board, 'title': title, 'location': 'Chicago', 'description': 'SQL. Sample source text.',
               'url': f'https://jobs.lever.co/{board}/opening-1'}
        return [{**row, 'title': 'Senior ' + title, 'url': row['url'] + '-senior',
                 'description': row['description'] + ' Requires 8+ years of experience.'},
                row, {**row, 'url': row['url'] + '-other'}], []

    monkeypatch.setattr(Demo, 'generate', generate)
    monkeypatch.setattr(Demo, 'feed', feed)
    run = client.post('/finder/runs', json={'dry_run': True}).json()
    assert run['target_roles'] == criteria['target_roles']
    assert tick(store) == (True, True)
    path = f"/finder/runs/{run['id']}/events"
    batch = client.get(path).json()
    events = batch['events']
    decisions = [e for e in events if e['kind'] in ('found', 'dedupe_skip', 'filter_reject', 'judge', 'save')]
    assert {e['kind'] for e in decisions} == {'found', 'dedupe_skip', 'filter_reject', 'judge', 'save'}
    assert all(e['route'] == route and e['title_variant'] == title and e['company'] and title in e['job_title']
               for e in decisions)
    assert all('description' not in e for e in decisions)
    assert next(e['reason'] for e in decisions if e['kind'] == 'dedupe_skip') == 'company already in backlog'
    assert '8 years' in next(e['reason'] for e in decisions if e['kind'] == 'filter_reject')
    assert [(e['tier'], e['score']) for e in decisions if e['kind'] == 'judge'] == [('stretch', 68)] * 2
    saves = [e for e in decisions if e['kind'] == 'save']
    assert [e['position'] for e in saves] == [1, 2] and len({e['job_id'] for e in saves}) == 2
    counts = next(e['progress'] for e in events if e['kind'] == 'branch_stop')
    assert [counts[k] for k in ('jobs_found', 'dedupe_skips', 'filter_rejects', 'judged', 'good_saved')] == [5, 1, 2, 2, 2]
    assert [e['kind'] for e in events[-3:]] == ['rank_started', 'rank', 'summary']
    assert events[-2]['ranked_count'] == 1
    cursor = saves[0]['id']
    assert client.get(path, params={'after': cursor}).json()['events'] == [e for e in events if e['id'] > cursor]
    end = client.get(path, params={'after': events[-1]['id']}).json()
    assert end['events'] == [] and not end['has_more'] and end['run']['status'] == 'completed'
    with demo_store(tmp_path).db() as db:
        payloads = [r[0] for r in db.execute('SELECT payload FROM events WHERE run_id=?', (run['id'],))]
    assert not any('Sample source text' in p for p in payloads)


def test_demo_delay_can_be_enabled_or_disabled_without_waiting(monkeypatch):
    calls = []
    monkeypatch.setattr('career_agent.finder.demo.time.sleep', calls.append)
    Demo(None).pause()  # Tests run with zero delay.
    assert calls == []
    monkeypatch.setenv('CAREER_FINDER_DEMO_DELAY_MS', '150')
    Demo(None).pause()
    assert calls == [.15]


def test_worker_rechecks_live_gate_and_restart_reports_interruption(workspace, monkeypatch):
    client, store = workspace
    # Permit enqueue, then exercise the real execution-time gate with live access paused.
    monkeypatch.setattr('career_agent.finder.queue.require_live', lambda: None)
    monkeypatch.setenv('CAREER_CONFIG_ENV_ONLY', '1')
    monkeypatch.setenv('CAREER_ALLOW_LIVE', '0')
    rid = client.post('/finder/runs', json={'dry_run': False}).json()['id']
    assert tick(store) == (True, True)
    failed = client.get(f'/finder/runs/{rid}').json()
    assert failed['status'] == 'failed' and 'Live calls are disabled' in failed['message']
    assert store.run_cost(LOCAL_SCOPE, rid)['charges'] == []
    demo = client.post('/finder/runs', json={'dry_run': True}).json()['id']
    assert store.claim()['id'] == demo
    assert tick(store, recover=True) == (False, True)
    interrupted = client.get('/finder/runs/latest?dry_run=true').json()
    assert interrupted['status'] == 'interrupted' and 'stopped' in interrupted['message']
