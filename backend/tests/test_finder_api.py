"""Offline Finder UI endpoints through the same worker tick as the daemon."""
import json
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from career_agent.api import LOCAL_SCOPE, create_app
from career_agent.finder.backlog import Backlog
from career_agent.finder.criteria import Criteria
from career_agent.finder.demo import Demo
from career_agent.finder import runtime
from career_agent.providers import AnthropicProvider, BudgetStop, ModelReply
from career_agent.tavily_search import metered_search
from career_agent.worker import tick


@pytest.fixture
def workspace(tmp_path):
    app = create_app(tmp_path)
    example = Path(__file__).parents[1] / 'criteria.example.yaml'
    app.state.store.put(LOCAL_SCOPE, 'settings', 'finder_criteria', {'criteria': Criteria.load(example).model_dump()})
    with app.state.store.db() as db:
        db.execute("""INSERT INTO profile_facts VALUES ('example',?,'skills','skills.sql','"SQL"','resume','example',
                      'SQL',1,'active','today','today')""", (LOCAL_SCOPE,))
    return TestClient(app), app.state.store


def test_criteria_validate_and_survive_api_restart(workspace, tmp_path):
    client, _ = workspace
    initial = client.get('/finder/criteria').json()
    changed = {**initial, 'seed_titles': ['Research Analyst'], 'target_count': 4, 'max_years_required': None,
               'excluded_title_terms': ['director'], 'salary_min': 70000}
    assert client.put('/finder/criteria', json=changed).json() == changed
    for invalid in [{'target_count': -1}, {'remote_ok': 'yes'}, {'enabled_routes': ['typo']},
                    {'salary_min': -1}, {'excluded_title_terms': [' ']}, {'surprise': 1}]:
        assert client.put('/finder/criteria', json={**changed, **invalid}).status_code == 422
    assert TestClient(create_app(tmp_path)).get('/finder/criteria').json() == changed


def test_apply_decision_uses_configured_loopback_origins(tmp_path, monkeypatch):
    monkeypatch.setenv('CAREER_WEB_PORT', '43981')
    monkeypatch.setenv('CAREER_API_PORT', '43980')
    client = TestClient(create_app(tmp_path))
    url = '/apply-deck/149/decision'
    body = {'action': 'accept', 'version': 1, 'live': True}
    for origin in ('http://127.0.0.1:43981', 'http://localhost:43981', 'http://127.0.0.1:43980'):
        response = client.post(url, headers={'Origin': origin}, json=body)
        assert response.status_code == 409
        assert response.json()['detail'] == 'Apply card not found.'
    for origin in ('http://127.0.0.1:3000', 'http://127.0.0.1:43982', 'https://example.test'):
        assert client.post(url, headers={'Origin': origin}, json=body).status_code == 403


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv('CAREER_CONFIG_ENV_ONLY', '1')
    for key, value in {'CAREER_ALLOW_LIVE': '1', 'CAREER_RUN_CAP_USD': '1', 'CAREER_TOTAL_CAP_USD': '3',
                       'CAREER_INPUT_USD_PER_MTOK': '.1', 'CAREER_OUTPUT_USD_PER_MTOK': '.5',
                       'CAREER_SEARCH_PROVIDER': 'tavily', 'ANTHROPIC_API_KEY': 'test', 'TAVILY_API_KEY': 'test'}.items():
        monkeypatch.setenv(key, value)


@pytest.fixture
def offline_runner(monkeypatch, configured):
    def execute(store, scope, run_id, criteria):
        runtime.require_live(criteria.enabled_routes)
        return runtime.run_finder(store, scope, run_id, criteria, dry_run=True)
    monkeypatch.setattr('career_agent.finder.queue.run_live', execute)


@pytest.mark.parametrize('board', ['greenhouse_site_search', 'ashby_site_search'])
def test_status_and_enqueue_check_saved_or_submitted_routes(workspace, configured, monkeypatch, board):
    client, _ = workspace
    monkeypatch.delenv('TAVILY_API_KEY')
    selection = client.get('/finder/criteria?view=selections').json()
    direct = {**selection, 'routes': ['freehire_search']}
    mixed = {**direct, 'routes': ['freehire_search', board]}
    for saved, ready in [(direct, True), (mixed, False)]:
        assert client.put('/finder/criteria', json=saved).status_code == 200
        status = client.get('/finder/status').json()
        assert status['ready'] is ready
        if ready:
            denied = client.post('/finder/runs', json={'criteria': mixed})
        else:
            assert 'Tavily API key' in status['message']
            denied = client.post('/finder/runs', json={})
        assert denied.status_code == 409
        assert board.split('_')[0].title() in denied.json()['detail'] and 'Tavily API key' in denied.json()['detail']
    started = client.post('/finder/runs', json={'criteria': direct})
    assert started.status_code == 202 and started.json()['routes'] == direct['routes']
    assert client.get('/finder/status').json()['ready']


@pytest.mark.parametrize('route', ['freehire_search', 'linkedin_guest_search'])
def test_direct_run_executes_without_search_credentials(workspace, configured, monkeypatch, route):
    client, store = workspace
    monkeypatch.delenv('TAVILY_API_KEY')
    monkeypatch.setenv('CAREER_SEARCH_PROVIDER', 'tavily' if route == 'freehire_search' else 'anthropic')
    cfg = {**client.get('/finder/criteria').json(), 'enabled_routes': [route]}
    assert client.put('/finder/criteria', json=cfg).status_code == 200
    assert client.get('/finder/status').json()['ready']
    model = Demo(Criteria(**cfg))
    monkeypatch.setattr('anthropic.Anthropic', lambda **_: object())
    monkeypatch.setattr(AnthropicProvider, 'generate', lambda self, *a, **kw: model.generate(*a, **kw))
    monkeypatch.setattr('career_agent.tavily_search.metered_search', lambda *a, **kw: pytest.fail('Unexpected Tavily call'))
    adapter = 'Freehire' if route == 'freehire_search' else 'LinkedInGuest'
    monkeypatch.setattr('career_agent.finder.sources.' + adapter + '.search', lambda *args: ())
    started = client.post('/finder/runs', json={})
    assert started.status_code == 202
    assert tick(store) == (True, True)
    assert client.get('/finder/runs/' + started.json()['id']).json()['status'] == 'completed'
    monkeypatch.delenv('ANTHROPIC_API_KEY')
    status = client.get('/finder/status').json()
    assert not status['ready'] and 'Anthropic API key' in status['message']


def test_queued_run_streams_and_saves_labels(workspace, monkeypatch, offline_runner):
    client, store = workspace
    criteria = {**client.get('/finder/criteria').json(), 'target_count': 3, 'enabled_routes': ['greenhouse_site_search']}
    response = client.post('/finder/runs', json={'criteria': criteria})
    assert response.status_code == 202
    run = response.json()
    rid = run['id']
    assert run['status'] == 'queued' and 'dry_run' not in run
    assert client.post('/finder/runs', json={}).json()['id'] == rid
    assert client.get('/finder/runs/latest').json() == run
    assert client.get('/finder/criteria').json() == criteria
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
    while last['has_more']:
        last = client.get(url, params={'after': last['events'][-1]['id']}).json()
    assert last['run']['status'] == 'completed' and last['run']['target_count'] == 3
    final = last['events'][-1]
    assert final['kind'] == 'summary' and final['overall']['judged'] == 3
    assert final['routes']['greenhouse_site_search']['cost_usd'] == 0
    endpoint = '/finder/backlog'
    jobs = client.get(endpoint).json()
    assert len(jobs) == final['overall']['good_saved'] > 3
    assert jobs == sorted(jobs, key=lambda r: -(r['overall'] or 0))
    assert {'location', 'url', 'title', 'company', 'strengths', 'gaps', 'scores', 'band', 'posted_at', 'overall', 'route'} <= jobs[0].keys()
    deck = client.get('/apply-deck').json()
    picked = min(len(jobs), 100)
    assert deck['counts'] == {'preparing': picked}
    assert {card['finder_id'] for card in deck['cards']} == {job['id'] for job in jobs[:picked]}
    assert deck['unprepared'] == len(jobs) - picked
    assert last['run']['preparation'] == {'found': len(jobs), 'picked': picked}
    assert deck['weekly']['picked'] == picked
    assert deck['weekly']['found'] == len(jobs)
    first, second = [j['id'] for j in jobs[:2]]
    assert client.post(f'/finder/jobs/{first}/feedback?dry_run=false', json={'feedback': 'yes'}).status_code == 422
    assert client.post(f'/finder/jobs/{first}/feedback', json={'feedback': 'yes'}).json()['status'] == 'saved'
    assert client.post(f'/finder/jobs/{second}/feedback', json={'feedback': 'no'}).json()['status'] == 'skipped'
    after = client.get(endpoint).json()
    assert {j['id'] for j in after} == {j['id'] for j in jobs} - {second}
    assert next(j for j in after if j['id'] == first)['feedback'] == 'yes'
    assert Backlog(store, LOCAL_SCOPE).agreement()['agreement_pct'] == 50
    assert store.run_cost(LOCAL_SCOPE, rid)['charges'] == []


def test_live_off_and_legacy_requests_never_enqueue(workspace, monkeypatch):
    client, store = workspace
    monkeypatch.setenv('CAREER_CONFIG_ENV_ONLY', '1')
    monkeypatch.setenv('CAREER_ALLOW_LIVE', '0')
    monkeypatch.delenv('CAREER_RUN_CAP_USD', raising=False)
    assert client.get('/finder/status').json() == {'live_enabled': False, 'ready': False, 'run_cap_usd': 1, 'message': ''}
    assert client.post('/finder/runs', json={}).status_code == 409
    assert client.post('/finder/runs', json={'dry_run': True}).status_code == 422
    assert client.post('/finder/runs?dry_run=true').status_code == 422
    assert store.claim() is None


def test_finder_default_cap_is_shared_by_model_and_search(workspace, configured, monkeypatch):
    client, store = workspace
    monkeypatch.delenv('CAREER_RUN_CAP_USD')
    monkeypatch.setattr('anthropic.Anthropic', lambda **_: object())
    model = AnthropicProvider(store, LOCAL_SCOPE, 'bounded', model_key='CAREER_FINDER_MODEL')
    assert client.get('/finder/status').json()['run_cap_usd'] == model.run_cap == 1
    store.reserve(LOCAL_SCOPE, 'bounded', .999, model.total_cap, model.run_cap)
    monkeypatch.setattr('career_agent.tavily_search.search', lambda *a, **k: pytest.fail('Search exceeded cap'))
    with pytest.raises(BudgetStop, match='Spending cap reached'):
        metered_search(model, 'test', [], None, store, LOCAL_SCOPE, 'bounded')


def test_backend_env_loaded_and_process_override(workspace, tmp_path, monkeypatch):
    client, _ = workspace
    monkeypatch.delenv('CAREER_CONFIG_ENV_ONLY', raising=False)
    for key in ('CAREER_ALLOW_LIVE', 'CAREER_RUN_CAP_USD'):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr('career_agent.config.ROOT', tmp_path)
    (tmp_path / 'backend').mkdir()
    (tmp_path / '.env').write_text('CAREER_ALLOW_LIVE=0')
    (tmp_path / 'backend/.env').write_text('CAREER_ALLOW_LIVE=1\nCAREER_RUN_CAP_USD=.75')
    status = client.get('/finder/status').json()
    assert status['live_enabled'] and status['run_cap_usd'] == .75
    monkeypatch.setenv('CAREER_ALLOW_LIVE', '0')
    assert not client.get('/finder/status').json()['live_enabled']


def test_events_paging_is_scoped_and_omits_provider_payloads(workspace, configured):
    client, store = workspace
    rid = client.post('/finder/runs', json={}).json()['id']
    store.event(LOCAL_SCOPE, rid, 'model_request', {'profile': 'test private fact'})
    store.event('other', rid, 'finder_test', {'reason': 'other scope'})
    for _ in range(202):
        store.event(LOCAL_SCOPE, rid, 'finder_search', {'route': 'greenhouse_site_search', 'urls': ['private test URL']})
    path = f'/finder/runs/{rid}/events'
    first = client.get(path).json()
    assert len(first['events']) == 200 and first['has_more']
    assert all(e['kind'] == 'search' and 'urls' not in e for e in first['events'])
    next_page = client.get(path, params={'after': first['events'][-1]['id']}).json()
    assert len(next_page['events']) == 2 and not next_page['has_more']
    assert client.get(path, params={'after': -1}).status_code == 422


def test_incremental_job_decisions_explain_each_branch_outcome(workspace, monkeypatch, offline_runner):
    client, store = workspace
    route = 'greenhouse_site_search'
    title = 'Data Analyst'
    criteria = {**client.get('/finder/criteria').json(), 'seed_titles': [title],
                'enabled_routes': [route], 'target_count': 2, 'backlog_cap': 1, 'posted_within_days': 10}
    assert client.put('/finder/criteria', json=criteria).status_code == 200
    # A malformed rewrite falls back to one seed, giving the example a stable order.
    judgment = {'scores': dict(technical=68, experience=68, behavioral=68, career=68),
                'strengths': ['Relevant reporting experience.'], 'gaps': ['Industry unclear.'],
                'summary': 'Build reporting tools.', 'employment_type': 'Full-time', 'salary': '$99k',
                'brief': 'Build reports.', 'required_skills': [], 'preferred_skills': [],
                'criteria_checks': [{'criterion': 'Role match', 'met': False, 'note': 'Reporting is incidental'}]}
    def generate(self, messages, tools, system, *, stage, output_limit):
        reply = {} if stage == 'finder_rewrite' else judgment
        return ModelReply([{'type': 'text', 'text': json.dumps(reply)}])

    def feed(self, ats, board, *, title, eu=False):
        row = {'company': board, 'title': title, 'location': 'Chicago', 'description': 'SQL. Full-time. Sample source text.',
               'source_posted_at': datetime.now(timezone.utc).date().isoformat(),
               'url': f'https://job-boards.greenhouse.io/{board}/jobs/111'}
        return [{**row, 'title': 'Senior ' + title, 'url': row['url'] + '2',
                 'description': row['description'] + ' Requires 8+ years of experience.'},
                row, {**row, 'url': row['url'] + '3'}], []

    monkeypatch.setattr(Demo, 'generate', generate)
    monkeypatch.setattr(Demo, 'feed', feed)
    run = client.post('/finder/runs', json={}).json()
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
    assert next(e['reason'] for e in decisions if e['kind'] == 'dedupe_skip') == 'already in your list'
    assert '8 years' in next(e['reason'] for e in decisions if e['kind'] == 'filter_reject')
    assert [e['overall_score'] for e in decisions if e['kind'] == 'judge'] == [68] * 2
    assert all((e['scanned'], e['title_matches']) == (3, 3) for e in events if e['kind'] == 'feed_fetch')
    saves = [e for e in decisions if e['kind'] == 'save']
    assert [e['position'] for e in saves] == list(range(1, 16)) and len({e['job_id'] for e in saves}) == 15
    counts = next(e['progress'] for e in events if e['kind'] == 'branch_stop')
    assert [counts[k] for k in ('jobs_found', 'dedupe_skips', 'filter_rejects', 'judged', 'good_saved')] == [45, 15, 15, 2, 15]
    assert [e['kind'] for e in events[-3:]] == ['rank_started', 'rank', 'summary']
    assert events[-2]['ranked_count'] == 15
    cursor = saves[0]['id']
    assert client.get(path, params={'after': cursor}).json()['events'] == [e for e in events if e['id'] > cursor]
    end = client.get(path, params={'after': events[-1]['id']}).json()
    assert end['events'] == [] and not end['has_more'] and end['run']['status'] == 'completed'
    card = client.get('/finder/backlog').json()[0]
    checks = {c['criterion']: c for c in card['criteria_checks']}
    assert card['posting_level'] == saves[0]['posting_level'] == end['run']['preview']['posting_level']
    assert checks['Location and remote work']['source'] == 'rules'
    assert checks['Up to 4 years required']['met'] is None
    assert checks['Posted within 10 days']['met'] and 'Exclude overnight shift' not in checks
    assert checks['Role match'] == {'criterion': 'Role match', 'met': False, 'source': 'model', 'note': 'Reporting is incidental'}
    assert card['mismatch_flag'] == 'Role match · Reporting is incidental'
    assert card['summary'] == 'Build reporting tools.' and card['salary'] is None and card['employment_type'] == 'Full-time'
    with store.db() as db:
        payloads = [r[0] for r in db.execute('SELECT payload FROM events WHERE run_id=?', (run['id'],))]
    assert not any('Sample source text' in p for p in payloads)


def test_worker_rechecks_live_gate_and_restart_reports_interruption(workspace, monkeypatch):
    client, store = workspace
    # Permit enqueue, then exercise the real execution-time gate with live access paused.
    monkeypatch.setattr('career_agent.finder.queue.require_live', lambda routes: None)
    monkeypatch.setenv('CAREER_CONFIG_ENV_ONLY', '1')
    monkeypatch.setenv('CAREER_ALLOW_LIVE', '0')
    rid = client.post('/finder/runs', json={}).json()['id']
    assert tick(store) == (True, True)
    failed = client.get(f'/finder/runs/{rid}').json()
    assert failed['status'] == 'failed' and 'Live calls are disabled' in failed['message']
    assert store.run_cost(LOCAL_SCOPE, rid)['charges'] == []
    next_run = client.post('/finder/runs', json={}).json()['id']
    assert store.claim()['id'] == next_run
    assert tick(store, recover=True) == (False, True)
    interrupted = client.get('/finder/runs/latest').json()
    assert interrupted['status'] == 'interrupted' and 'stopped' in interrupted['message']

def test_budget_pause_after_enqueue_reports_partial_and_leaves_other_work_queued(workspace, configured):
    client, store = workspace
    rid = client.post('/finder/runs', json={}).json()['id']
    other = store.enqueue(LOCAL_SCOPE, {'agent': 'opportunity'})
    store.start_experiment_budget(1)
    store.pause_experiment_budget('offline test')
    assert tick(store) == (False, True)
    result = client.get(f'/finder/runs/{rid}/events').json()['run']
    assert result['status'] == 'partial' and 'spending allowance' in result['message']
    assert store.get_run(LOCAL_SCOPE, other)['status'] == 'queued'
    assert not client.get('/finder/status').json()['ready']


def test_older_finder_jobs_preserve_original_evidence(workspace, tmp_path):
    _, store = workspace
    with store.db() as db:
        db.execute('ALTER TABLE finder_jobs DROP COLUMN assessment')
        posting = {'company': 'Old Co', 'title': 'Analyst', 'location': 'Chicago',
                   'url': 'https://job-boards.greenhouse.io/old/jobs/1', 'posted_at': None}
        db.execute("""INSERT INTO finder_jobs (scope,run_id,canonical_url,company_key,route,posting,
            tier,score,reason,created_at) VALUES (?,?,?,?,?,?,?,?,?,?)""", (LOCAL_SCOPE, 'old-run',
            posting['url'], 'oldco', 'greenhouse_site_search', json.dumps(posting), 'fit', 80, 'Original reason', '2026-01-01'))
    card, = TestClient(create_app(tmp_path)).get('/finder/backlog').json()
    assert card['summary'] == 'Original reason' and card['criteria_checks'] == [] and card['mismatch_flag'] is None


@pytest.mark.parametrize('bad_calls,invalid_jobs,status', [(1, 0, 'completed'), (2, 1, 'completed'),
                                                         (6, 3, 'partial'), (10, 5, 'partial')])
def test_retry_and_invalid_judgments_in_final_run(workspace, monkeypatch, offline_runner, bad_calls, invalid_jobs, status):
    client, store = workspace
    cfg = {**client.get('/finder/criteria').json(), 'seed_titles': ['Data Analyst'],
           'enabled_routes': ['greenhouse_site_search'], 'per_branch_search_budget': 1}
    monkeypatch.setattr(Demo, 'search', lambda *a: ([f'https://job-boards.greenhouse.io/demo-{i}' for i in range(5)], 0))
    original_feed = Demo.feed
    def unique_companies(self, ats, board, **kwargs):
        jobs, errors = original_feed(self, ats, board, **kwargs)
        return [{**job, 'company': board} for job in jobs], errors
    monkeypatch.setattr(Demo, 'feed', unique_companies)
    attempts = 0
    def generate(self, messages, tools, system, *, stage, output_limit):
        nonlocal attempts
        if stage == 'finder_rewrite':
            return ModelReply([{'type': 'text', 'text': '{}'}])
        attempts += 1
        if attempts <= bad_calls:
            return ModelReply([{'type': 'thinking'}, {'type': 'text', 'text': '{"scores":'}],
                              cost=.01, stop_reason='max_tokens')
        checks = json.loads(messages[0]['content'])['requested_checks']
        verdict = {'scores': dict(technical=20, experience=20, behavioral=20, career=20),
                   'strengths': ['Some reporting.'], 'gaps': ['Limited overlap.'], 'summary': 'Reporting.',
                   'brief': 'Build reports.', 'required_skills': [], 'preferred_skills': [],
                   'criteria_checks': [dict(criterion=k, met=False, note='Weak fit.') for k in checks],
                   'employment_type': None, 'salary': None}
        return ModelReply([{'type': 'tool_use', 'name': tools[0]['name'], 'input': verdict}], stop_reason='tool_use')

    monkeypatch.setattr(Demo, 'generate', generate)
    rid = client.post('/finder/runs', json={'criteria': cfg}).json()['id']
    assert tick(store) == (True, True)
    batch = client.get(f'/finder/runs/{rid}/events').json()
    assert batch['run']['status'] == status
    assert ('unreadable' in batch['run']['message']) == (status == 'partial')
    invalid = [e for e in batch['events'] if e['kind'] == 'judge_invalid']
    retries = [e for e in batch['events'] if e['kind'] == 'judge_retry']
    assert len(invalid) == invalid_jobs and len(retries) == (bad_calls + 1) // 2
    assert attempts == 5 + len(retries)
    assert all(e['stop_reason'] == 'max_tokens' and e['reason'] == 'Output limit reached' for e in invalid)
    summary = batch['events'][-1]
    for counts in (summary['overall'], summary['routes']['greenhouse_site_search']):
        assert (counts['judge_invalid'], counts['judged'], counts['good_saved']) == (invalid_jobs, 5, 5)
        assert counts['llm_usd'] == pytest.approx(.01 * bad_calls)


def test_finished_search_explains_scans_rejections_and_failed_feeds(workspace, monkeypatch, offline_runner):
    client, store = workspace
    cfg = {**client.get('/finder/criteria').json(), 'enabled_routes': ['greenhouse_site_search'],
           'seed_titles': ['Analyst'], 'per_branch_search_budget': 1}
    monkeypatch.setattr(Demo, 'generate', lambda *a, **kw: ModelReply([{'type': 'text', 'text': '{}'}]))
    monkeypatch.setattr(Demo, 'search', lambda *a: (['https://job-boards.greenhouse.io/good', 'https://job-boards.greenhouse.io/gone',
                                                     'https://job-boards.greenhouse.io/slow'], 0))
    def feed(self, ats, board, *, title, eu=False):
        if board == 'gone':
            return [], [{'board': board, 'reason': 'HTTP 404'}]
        if board == 'slow':
            return [], [{'board': board, 'reason': 'Source unavailable', 'error_type': 'ReadTimeout'}]
        return [dict(company=board, title=t, location='Berlin', description='SQL', url=f'https://job-boards.greenhouse.io/good/jobs/{i}')
                for i, t in enumerate(['Sales', 'Design', 'Data Analyst'])], []
    monkeypatch.setattr(Demo, 'feed', feed)
    rid = client.post('/finder/runs', json={'criteria': cfg}).json()['id']
    assert tick(store) == (True, True)
    batch = client.get(f'/finder/runs/{rid}/events').json()
    run = client.get('/finder/runs/latest').json()
    assert batch['run'] == run
    assert run['outcome'] == {'scanned': 3, 'judged': 0, 'saved': 0, 'cost_usd': 0,
                              'feeds': 3, 'failed_feeds': 2, 'title_matched': 1,
                              'reason_counts': {'title outside selected roles': 2, 'location outside configured locations': 1},
                              'top_reasons': ['title outside selected roles', 'location outside configured locations']}
    assert run['message'] == '2 of 3 employer feeds could not be read.'
    failures = [e for e in batch['events'] if e['kind'] == 'feed_error']
    assert [(e['route'], e['board_token'], e['http_status'], e['error_type']) for e in failures] == [
        ('greenhouse_site_search', 'gone', 404, None), ('greenhouse_site_search', 'slow', None, 'ReadTimeout')]


def test_historical_finished_summary_uses_scoped_trace_without_replaying_it_in_browser(workspace, configured):
    client, store = workspace
    rid = client.post('/finder/runs', json={}).json()['id']
    for board, failed in [('first', True), ('first', False), ('second', True), ('second', True)]:
        store.event(LOCAL_SCOPE, rid, 'finder_feed_fetch', {'board': board, 'route': 'greenhouse_site_search',
                    'errors': [{'reason': 'HTTP 404'}] if failed else []})
    for reason in ['title outside configured roles and seed titles'] * 3 + ['location outside configured locations'] * 2:
        store.event(LOCAL_SCOPE, rid, 'finder_filter_reject', {'reason': reason})
    store.event('other', rid, 'finder_filter_reject', {'reason': 'missing required keyword: SQL'})
    store.event(LOCAL_SCOPE, rid, 'finder_summary', {'overall': {
        'jobs_found': 12941, 'judged': 63, 'good_saved': 0, 'cost_usd': .633}})
    store.finish(LOCAL_SCOPE, rid, 'partial', {'summary': 'Some employer feeds could not be read. Available matches were kept.'})
    run = client.get('/finder/runs/latest').json()
    assert run['message'] == '1 of 2 employer feeds could not be read.'
    assert run['outcome'] == {'scanned': 12941, 'judged': 63, 'saved': 0, 'cost_usd': .633,
                              'title_matched': 12938, 'reason_counts': {'title outside configured roles and seed titles': 3,
                              'location outside configured locations': 2}, 'feeds': 2, 'failed_feeds': 1,
                              'top_reasons': ['title outside configured roles and seed titles', 'location outside configured locations']}


def test_empty_profile_and_incomplete_criteria_block_a_search(tmp_path, configured, monkeypatch):
    app = create_app(tmp_path)
    client = TestClient(app)
    criteria = client.get('/finder/criteria').json()
    assert not criteria['target_roles'] and criteria['remote_ok'] and criteria['remote_regions'] == ['US']
    assert criteria['locations'][0] == 'Chicago' and 'New York' in criteria['locations']
    assert criteria['posted_within_days'] == 30 and criteria['preferred_posting_days'] == 7
    assert criteria['enabled_routes'] == ['freehire_search']
    assert client.get('/finder/profile').json()['facts'] == []
    message = 'Upload your resume first. The fit judge needs it.'
    assert client.get('/finder/status').json()['ready'] is False
    assert client.get('/finder/status').json()['message'] == message
    request = client.post('/finder/runs', json={'criteria': {**criteria, 'target_roles': ['Engineer'], 'remote_ok': True}})
    assert (request.status_code, request.json()['detail']) == (409, message)
    monkeypatch.setenv('CAREER_ALLOW_LIVE', '0')
    identity = b'Example Candidate\nexample@example.test\n(312) 555-0100'
    assert client.post('/profile/import/resume', files={'file': ('header.txt', identity, 'text/plain')}).status_code == 200
    assert client.get('/finder/profile').json()['facts'] == []
    assert client.get('/finder/status').json()['message'] == message
    assert app.state.store.runs(LOCAL_SCOPE) == []


def test_resume_upload_and_replacement_feed_exactly_the_disclosed_facts_to_judge(tmp_path, configured, monkeypatch):
    app = create_app(tmp_path)
    store, client = app.state.store, TestClient(app)
    monkeypatch.setenv('CAREER_ALLOW_LIVE', '0')
    old = b'Synthetic Applicant\nSkills\nObsoleteSkill'
    fresh = b"""Synthetic Applicant
applicant@example.test | (312) 555-0100
Experience
Data Analyst at Sample Co
January 2020 - January 2022
- Built reports. Contact applicant@example.test or (312) 555-0100. Other office: +44 20 7946 0123.
Skills
SQL, Python
Education
Example University
Bachelor of Science
"""

    def upload(name, document):
        response = client.post('/profile/import/resume', files={'file': (name, document, 'text/plain')})
        assert response.status_code == 200, response.text
        return client.get('/finder/profile').json()

    assert 'ObsoleteSkill' in str(upload('older.txt', old)['facts'])
    visible = upload('current.txt', fresh)
    assert visible['resume_name'] == 'current.txt' and visible['imported_at'] and visible['updated_at']
    assert set(visible['counts']) >= {'document', 'experience', 'education', 'skills', 'identity'}
    with store.db() as db:
        assert db.execute("SELECT count(*) FROM profile_facts WHERE scope=? AND category='identity' AND key='identity.email'",
                          (LOCAL_SCOPE,)).fetchone()[0] == 1
    rendered = json.dumps(visible['facts'])
    for expected in ('Data Analyst', 'Sample Co', 'January 2020', 'January 2022', 'Built reports.', 'SQL', 'Example University'):
        assert expected in rendered
    for private in ('identity.', 'applicant@example.test', 'applicant-example-test', '(312) 555-0100', '7946 0123', 'ObsoleteSkill'):
        assert private not in rendered

    monkeypatch.setenv('CAREER_ALLOW_LIVE', '1')
    assert client.get('/finder/status').json()['ready']
    criteria = client.get('/finder/criteria').json()
    for incomplete in ({}, {'target_roles': ['Data Analyst'], 'remote_ok': False, 'locations': []}, {'remote_ok': True}):
        result = client.post('/finder/runs', json={'criteria': {**criteria, **incomplete}})
        assert (result.status_code, result.json()['detail']) == (409, 'Add at least one target role and a location or remote.')
    settings = {**criteria, 'target_roles': ['Data Analyst'], 'remote_ok': True, 'target_count': 1, 'posted_within_days': None}
    model = Demo(Criteria(**settings))
    observed = []
    generate = model.generate

    def capture(messages, tools, system, *, stage, output_limit):
        if stage.startswith('finder_judge/'):
            observed.append(json.loads(messages[0]['content'])['profile_facts'])
        return generate(messages, tools, system, stage=stage, output_limit=output_limit)

    monkeypatch.setattr(model, 'generate', capture)
    monkeypatch.setattr(runtime, 'create_provider', lambda *args, **kwargs: model)
    monkeypatch.setattr(runtime, 'live_index', lambda *_: model)
    monkeypatch.setattr(runtime, 'source_registry', lambda provider, **kwargs: provider.sources())
    started = client.post('/finder/runs', json={'criteria': settings})
    assert started.status_code == 202
    assert tick(store) == (True, True)
    assert observed == [visible['facts']]
    monkeypatch.setenv('CAREER_ALLOW_LIVE', '0')
    restored = upload('replacement.txt', old)
    assert restored['resume_name'] == 'replacement.txt'
    assert 'ObsoleteSkill' in str(restored['facts']) and 'Sample Co' not in str(restored['facts'])


def test_retired_route_can_be_read_in_history_but_cannot_be_started(workspace, configured):
    client, store = workspace
    criteria = client.get('/finder/criteria').json()
    old = {**criteria, 'enabled_routes': ['retired_site_search', 'ashby_site_search']}
    store.put(LOCAL_SCOPE, 'settings', 'finder_criteria', {'criteria': old})
    assert client.get('/finder/criteria').json()['enabled_routes'] == ['ashby_site_search']
    assert client.post('/finder/runs', json={'criteria': old}).status_code == 422
    with store.db() as db:
        db.execute('INSERT INTO runs VALUES (?,?,?,?,?)', ('historic', LOCAL_SCOPE, 'completed',
                   json.dumps({'agent': 'finder', 'criteria': old, 'summary': 'target reached'}), '2026-01-01'))
    assert client.get('/finder/runs/latest').json()['routes'] == old['enabled_routes']


def test_structured_controls_round_trip_and_freeze_derived_rules_in_queued_run(workspace, configured):
    client, store = workspace
    catalog = client.get('/finder/options').json()
    assert 'Implementation Consultant' in catalog['roles']['Implementation Manager / Consultant']
    original = client.get('/finder/criteria').json()
    migrated = client.get('/finder/criteria?view=selections').json()
    assert 'Data Analyst' in migrated['role_categories'] and 'note' not in migrated
    assert client.get('/finder/criteria').json() == original
    selection = {**migrated, 'role_categories': ['Implementation Manager / Consultant'], 'custom_roles': ['Field Partner'],
                 'role_list': [*migrated['role_list'], 'Field Partner'], 'cities': ['Chicago, IL'], 'experience_levels': ['Entry','Associate'], 'workplace': ['Hybrid','Remote'],
                 'remote_regions': catalog['remote_regions']['US & Canada'], 'salary_min': 120000, 'target_count': 100, 'prefer_startups': True}
    assert client.put('/finder/criteria', json=selection).json() == selection
    assert client.get('/finder/criteria?view=selections').json() == selection
    assert store.get(LOCAL_SCOPE, 'settings', 'finder_criteria')['selections'] == selection
    engine = client.get('/finder/criteria').json()
    assert engine['max_years_required'] == 3 and engine['locations'] == ['Chicago']
    for invalid in [{'role_categories': ['unlisted']}, {'target_count': -1}, {'role_list': []}]:
        assert client.post('/finder/runs', json={'criteria': {**selection, **invalid}}).status_code == 422
    for incomplete in [{'workplace': []}, {'role_categories': [], 'custom_roles': []}, {'routes': []}]:
        assert client.post('/finder/runs', json={'criteria': {**selection, **incomplete}}).status_code == 409
    rid = client.post('/finder/runs', json={'criteria': selection}).json()['id']
    client.put('/finder/criteria', json={**selection, 'posted_within_days': 7})
    frozen = store.get_run(LOCAL_SCOPE, rid)
    assert frozen['criteria'] == engine and frozen['selections'] == selection


def test_role_library_moves_independently_of_selection_and_persists_without_live(tmp_path):
    app = create_app(tmp_path)
    client = TestClient(app)
    path = '/finder/criteria?view=selections'
    presets = list(client.get('/finder/options').json()['roles'])
    original = client.get(path).json()
    assert len(presets) == 16 and original['role_list'] == presets and not original['role_categories']
    custom = 'Sample integration specialist'
    edited = {**original, 'role_list': [*presets[1:], custom], 'custom_roles': [custom]}
    assert client.put('/finder/criteria', json=edited).json() == edited
    client = TestClient(create_app(tmp_path))
    assert client.get(path).json() == edited
    assert client.put('/finder/criteria', json={**edited, 'custom_roles': []}).json()['role_list'] == edited['role_list']
    assert client.put('/finder/criteria', json={**edited, 'role_list': [], 'custom_roles': []}).json()['role_list'] == []
    assert client.get(path).json()['role_list'] == []
    assert client.put('/finder/criteria', json=original).json() == client.get(path).json() == original
    assert app.state.store.runs(LOCAL_SCOPE) == []


def test_retired_structured_fields_never_affect_ui_judgments_or_limits(workspace, configured):
    client, store = workspace
    old = {'custom_roles': ['Example analyst'], 'workplace': ['Remote'], 'preferences': ['Old or unknown preference'],
           'note': 'Discard this example note', 'per_branch_search_budget': 0, 'backlog_cap': 1,
           'recency_bonus': 100, 'tavily_credit_usd': 10}
    store.put(LOCAL_SCOPE, 'settings', 'finder_criteria', {'selections': old})
    visible = client.get('/finder/criteria?view=selections').json()
    hidden = {'preferences', 'note', 'per_branch_search_budget', 'backlog_cap', 'recency_bonus', 'tavily_credit_usd'}
    assert not hidden.intersection(visible) and 'Example analyst' in visible['role_list']
    assert 'preferences' not in client.get('/finder/options').json()
    assert client.put('/finder/criteria', json=old).json() == visible
    run = client.post('/finder/runs', json={'criteria': old}).json()
    engine = store.get_run(LOCAL_SCOPE, run['id'])['criteria']
    assert engine['preference_checks'] == engine['dealbreakers'] == engine['must_have_keywords'] == []
    assert engine['candidate_notes'] == '' and not any('preference' in s.lower() for s in engine['selection_guidance'])
    assert (engine['per_branch_search_budget'], engine['backlog_cap'], engine['recency_bonus'], engine['tavily_credit_usd']) == (3, 120, 5, .008)


def test_company_and_title_chips_persist_and_reach_finder(workspace, configured):
    client, store = workspace
    path = '/finder/criteria?view=selections'
    selected = {**client.get(path).json(), 'role_categories': ['Data Analyst'], 'excluded_title_terms': ['overnight'],
                'preferred_companies': ['Paper Kite'], 'excluded_companies': ['Snowy Peaks']}
    assert client.put('/finder/criteria', json=selected).status_code == 200
    assert client.get(path).json() == selected
    run = client.post('/finder/runs').json()
    frozen = store.get_run(LOCAL_SCOPE, run['id'])['criteria']
    assert frozen['preferred_companies'] == ['Paper Kite']
    assert frozen['excluded_companies'] == ['Snowy Peaks']
    assert 'overnight' in frozen['excluded_title_terms']
