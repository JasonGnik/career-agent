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
from career_agent.providers import AnthropicProvider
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


def test_custom_location_tiers_round_trip_through_the_picker(workspace, tmp_path):
    client, _ = workspace
    selections = client.get('/finder/criteria?view=selections').json()
    tiers = [['city:Madison, WI', 'chicago_il'], ['remote_us'], ['city:Montréal']]
    selections['rule_profile']['locations'] = {'tiers': tiers}
    assert client.put('/finder/criteria', json=selections).is_success
    reopened = TestClient(create_app(tmp_path))
    assert reopened.get('/finder/criteria?view=selections').json()['rule_profile']['locations']['tiers'] == tiers
    engine = reopened.get('/finder/criteria').json()
    assert engine['locations'] == ['Madison, WI', 'Chicago', 'Montréal']
    assert engine['remote_ok']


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
    for origin in ('http://127.0.0.1:43983', 'http://127.0.0.1:43982', 'https://example.test'):
        assert client.post(url, headers={'Origin': origin}, json=body).status_code == 403


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv('CAREER_CONFIG_ENV_ONLY', '1')
    for key, value in {'CAREER_ALLOW_LIVE': '1', 'CAREER_RUN_CAP_USD': '1', 'CAREER_TOTAL_CAP_USD': '3',
                       'CAREER_INPUT_USD_PER_MTOK': '.1', 'CAREER_OUTPUT_USD_PER_MTOK': '.5',
                       'ANTHROPIC_API_KEY': 'test'}.items():
        monkeypatch.setenv(key, value)


@pytest.fixture
def offline_runner(monkeypatch, configured):
    def execute(store, scope, run_id, criteria):
        runtime.require_live()
        return runtime.run_finder(store, scope, run_id, criteria, dry_run=True)
    monkeypatch.setattr('career_agent.finder.queue.run_live', execute)


@pytest.mark.parametrize('route, adapter', [('freehire_search', 'Freehire'), ('linkedin_guest_search', 'LinkedInGuest'),
                                           ('ats_board_seed', 'SeedBoards'), ('public_boards', 'PublicBoards')])
def test_direct_run_executes_without_credentials(workspace, configured, monkeypatch, route, adapter):
    client, store = workspace
    monkeypatch.delenv('ANTHROPIC_API_KEY')
    cfg = {**client.get('/finder/criteria').json(), 'enabled_routes': [route], 'auto_apply_only': False}
    assert client.put('/finder/criteria', json=cfg).status_code == 200
    assert client.get('/finder/status').json()['ready']
    monkeypatch.setattr('career_agent.finder.sources.' + adapter + '.search', lambda *args: ())
    started = client.post('/finder/runs', json={})
    assert started.status_code == 202
    assert tick(store) == (True, True)
    expected = 'partial' if route == 'linkedin_guest_search' else 'completed'
    assert client.get('/finder/runs/' + started.json()['id']).json()['status'] == expected


def test_queued_run_streams_and_saves_labels(workspace, monkeypatch, offline_runner):
    client, store = workspace
    criteria = {**client.get('/finder/criteria').json(), 'target_count': 3, 'enabled_routes': ['ats_board_seed']}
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
    feed = Demo.feed

    def delayed(self, *args, **kwargs):
        entered.set()
        assert release.wait(10)
        return feed(self, *args, **kwargs)

    monkeypatch.setattr(Demo, 'feed', delayed)
    url = f'/finder/runs/{rid}/events'
    with ThreadPoolExecutor(1) as executor:
        future = executor.submit(tick, store)
        try:
            assert entered.wait(10)
            current = client.get(url).json()
            assert current['run']['status'] == 'running'
            start = next(e for e in current['events'] if e['kind'] == 'branch_start')
            assert start['title_variant'] in criteria['seed_titles']
            assert not any(e['kind'] in {'rewrite', 'judge_started'} for e in current['events'])
            cursor = current['events'][-1]['id']
        finally:
            release.set()
        assert future.result() == (True, True)
    last = client.get(url, params={'after': cursor}).json()
    assert all(e['id'] > cursor for e in last['events'])
    while last['has_more']:
        last = client.get(url, params={'after': last['events'][-1]['id']}).json()
    assert last['run']['status'] == 'completed' and last['run']['target_count'] == 15
    assert last['run']['pool_count'] is None
    final = last['events'][-1]
    assert final['kind'] == 'summary' and final['overall']['judged'] == 0
    assert final['routes']['ats_board_seed']['cost_usd'] == 0
    endpoint = '/finder/backlog'
    jobs = client.get(endpoint).json()
    assert len(jobs) == final['overall']['good_saved'] > 3
    assert all(j['overall'] == j['score'] and j['band'] and j['rule_reasons'] for j in jobs)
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


def test_finder_default_cap_matches_model(workspace, configured, monkeypatch):
    client, store = workspace
    monkeypatch.delenv('CAREER_RUN_CAP_USD')
    monkeypatch.setattr('anthropic.Anthropic', lambda **_: object())
    model = AnthropicProvider(store, LOCAL_SCOPE, 'bounded', model_key='CAREER_FINDER_MODEL')
    assert client.get('/finder/status').json()['run_cap_usd'] == model.run_cap == 1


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
        store.event(LOCAL_SCOPE, rid, 'finder_search', {'route': 'ats_board_seed', 'urls': ['private test URL']})
    path = f'/finder/runs/{rid}/events'
    first = client.get(path).json()
    assert len(first['events']) == 200 and first['has_more']
    assert all(e['kind'] == 'search' and 'urls' not in e for e in first['events'])
    next_page = client.get(path, params={'after': first['events'][-1]['id']}).json()
    assert len(next_page['events']) == 2 and not next_page['has_more']
    assert client.get(path, params={'after': -1}).status_code == 422


def test_incremental_job_decisions_explain_each_branch_outcome(workspace, monkeypatch, offline_runner):
    client, store = workspace
    store.put(LOCAL_SCOPE, 'settings', 'weekly_target', {'limit': 140})
    route = 'ats_board_seed'
    monkeypatch.setattr(Demo, 'boards', lambda *_: [f'board-{i}' for i in range(15)])
    title = 'Data Analyst'
    criteria = {**client.get('/finder/criteria').json(), 'seed_titles': [title],
                'enabled_routes': [route], 'target_count': 2, 'backlog_cap': 1, 'posted_within_days': 10}
    assert client.put('/finder/criteria', json=criteria).status_code == 200

    def feed(self, ats, board, *, title, eu=False):
        row = {'company': board, 'title': title, 'location': 'Chicago', 'description': 'SQL. Full-time. Sample source text.',
               'source_posted_at': datetime.now(timezone.utc).date().isoformat(),
               'url': f'https://job-boards.greenhouse.io/{board}/jobs/111'}
        return [{**row, 'title': 'Senior ' + title, 'url': row['url'] + '2',
                 'description': row['description'] + ' Requires 8+ years of experience.'},
                row, {**row, 'url': row['url'] + '3'}], []

    monkeypatch.setattr(Demo, 'feed', feed)
    run = client.post('/finder/runs', json={}).json()
    assert run['target_roles'] == criteria['target_roles']
    assert tick(store) == (True, True)
    path = f"/finder/runs/{run['id']}/events"
    batch = client.get(path).json()
    events = batch['events']
    decisions = [e for e in events if e['kind'] in ('found', 'dedupe_skip', 'filter_reject', 'judge', 'save')]
    assert {e['kind'] for e in decisions} == {'found', 'dedupe_skip', 'filter_reject', 'save'}
    assert all(e['route'] == route and e['title_variant'] == title and e['company'] and title in e['job_title']
               for e in decisions)
    assert all('description' not in e for e in decisions)
    assert next(e['reason'] for e in decisions if e['kind'] == 'dedupe_skip') == 'already in your list'
    cut = next(e for e in decisions if e['kind'] == 'filter_reject')
    assert cut['reason'] == 'years'
    reason = next(r for r in cut['rule_reasons'] if r['action'] == 'cut')
    assert reason['rule'] == 'years' and reason['fact']['ask'] == 8 and reason['setting']['experience'] == 4
    assert all((e['scanned'], e['title_matches']) == (3, 3) for e in events if e['kind'] == 'feed_fetch')
    saves = [e for e in decisions if e['kind'] == 'save']
    assert [e['position'] for e in saves] == list(range(1, 16)) and len({e['job_id'] for e in saves}) == 15
    counts = next(e['progress'] for e in events if e['kind'] == 'branch_stop')
    assert [counts[k] for k in ('jobs_found', 'dedupe_skips', 'filter_rejects', 'judged', 'good_saved')] == [45, 15, 15, 0, 15]
    assert [e['kind'] for e in events[-3:]] == ['rank_started', 'rank', 'summary']
    assert events[-2]['ranked_count'] == 15
    cursor = saves[0]['id']
    assert client.get(path, params={'after': cursor}).json()['events'] == [e for e in events if e['id'] > cursor]
    end = client.get(path, params={'after': events[-1]['id']}).json()
    assert end['events'] == [] and not end['has_more'] and end['run']['status'] == 'completed'
    card = client.get('/finder/backlog').json()[0]
    checks = {c['criterion']: c for c in card['criteria_checks']}
    assert card['posting_level'] == saves[0]['posting_level'] == end['run']['preview']['posting_level']
    assert checks['locations']['source'] == 'rules' and checks['locations']['met']
    assert checks['posting_age']['met']
    assert all(c['source'] == 'rules' for c in checks.values())
    assert card['rule_reasons'] == next(e['rule_reasons'] for e in saves if e['job_id'] == card['id'])
    assert card['mismatch_flag'] is None and card['overall'] == card['score']
    with store.db() as db:
        payloads = [r[0] for r in db.execute('SELECT payload FROM events WHERE run_id=?', (run['id'],))]
    assert not any('Sample source text' in p for p in payloads)


def test_worker_rechecks_live_gate_and_restart_reports_interruption(workspace, monkeypatch):
    client, store = workspace
    # Permit enqueue, then exercise the real execution-time gate with live access paused.
    monkeypatch.setattr('career_agent.finder.queue.require_live', lambda: None)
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
            posting['url'], 'oldco', 'ats_board_seed', json.dumps(posting), 'fit', 80, 'Original reason', '2026-01-01'))
    card, = TestClient(create_app(tmp_path)).get('/finder/backlog').json()
    assert card['summary'] == 'Original reason' and card['criteria_checks'] == [] and card['mismatch_flag'] is None


def test_offline_search_never_calls_a_model_even_with_legacy_target(workspace, monkeypatch, offline_runner):
    client, store = workspace
    cfg = {**client.get('/finder/criteria').json(), 'seed_titles': ['Data Analyst'],
           'enabled_routes': ['ats_board_seed'], 'target_count': 100}

    def fail_model(*args, **kwargs):
        pytest.fail('Finder used a model')

    monkeypatch.setattr(Demo, 'generate', fail_model, raising=False)
    rid = client.post('/finder/runs', json={'criteria': cfg}).json()['id']
    assert tick(store) == (True, True)
    batch = client.get(f'/finder/runs/{rid}/events').json()
    assert batch['run']['status'] == 'completed'
    assert not any(e['kind'].startswith(('judge', 'rewrite')) for e in batch['events'])
    summary = batch['events'][-1]
    for counts in (summary['overall'], summary['routes']['ats_board_seed']):
        assert counts['good_saved'] > 0 and counts['judged'] == counts['llm_usd'] == 0


def test_finished_search_explains_scans_rejections_and_failed_feeds(workspace, monkeypatch, offline_runner):
    client, store = workspace
    cfg = {**client.get('/finder/criteria').json(), 'enabled_routes': ['ats_board_seed'],
           'seed_titles': ['Data Analyst'], 'per_branch_search_budget': 1}
    monkeypatch.setattr(Demo, 'boards', lambda *_: ['good', 'gone', 'slow'])
    def feed(self, ats, board, *, title, eu=False):
        if board == 'gone':
            return [], [{'board': board, 'reason': 'HTTP 404'}]
        if board == 'slow':
            return [], [{'board': board, 'reason': 'Source unavailable', 'error_type': 'ReadTimeout'}]
        return [dict(company=board, title=t, location='Denver, CO', description='SQL', url=f'https://job-boards.greenhouse.io/good/jobs/{i}')
                for i, t in enumerate(['Sales', 'Design', 'Data Analyst'])], []
    monkeypatch.setattr(Demo, 'feed', feed)
    rid = client.post('/finder/runs', json={'criteria': cfg}).json()['id']
    assert tick(store) == (True, True)
    batch = client.get(f'/finder/runs/{rid}/events').json()
    run = client.get('/finder/runs/latest').json()
    assert batch['run'] == run
    assert run['outcome'] == {'scanned': 3, 'judged': 0, 'saved': 0, 'cost_usd': 0,
                              'feeds': 3, 'failed_feeds': 2, 'title_matched': 1,
                              'reason_counts': {'title outside selected roles': 2, 'locations': 1},
                              'top_reasons': ['title outside selected roles', 'locations']}
    assert run['message'] == '2 of 3 employer feeds could not be read.'
    failures = [e for e in batch['events'] if e['kind'] == 'feed_error']
    assert [(e['route'], e['board_token'], e['http_status'], e['error_type']) for e in failures] == [
        ('ats_board_seed', 'gone', 404, None), ('ats_board_seed', 'slow', None, 'ReadTimeout')]


def test_historical_finished_summary_uses_scoped_trace_without_replaying_it_in_browser(workspace, configured):
    client, store = workspace
    rid = client.post('/finder/runs', json={}).json()['id']
    for board, failed in [('first', True), ('first', False), ('second', True), ('second', True)]:
        store.event(LOCAL_SCOPE, rid, 'finder_feed_fetch', {'board': board, 'route': 'ats_board_seed',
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
    message = 'Upload your resume first. Finder uses it to prioritize search results.'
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


def test_resume_upload_and_replacement_select_only_the_disclosed_facts(tmp_path, configured, monkeypatch):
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
    assert runtime.require_profile(store, LOCAL_SCOPE) == visible['facts']
    monkeypatch.setattr(runtime, 'source_registry', lambda **kwargs: model.sources())
    monkeypatch.setattr(runtime, 'is_live', lambda job: True)
    started = client.post('/finder/runs', json={'criteria': settings})
    assert started.status_code == 202
    assert tick(store) == (True, True)
    assert client.get('/finder/runs/latest').json()['status'] == 'completed'
    monkeypatch.setenv('CAREER_ALLOW_LIVE', '0')
    restored = upload('replacement.txt', old)
    assert restored['resume_name'] == 'replacement.txt'
    assert 'ObsoleteSkill' in str(restored['facts']) and 'Sample Co' not in str(restored['facts'])


def test_saved_board_searches_use_direct_feeds_alongside_freehire(workspace):
    client, store = workspace
    old = {'routes': ['freehire_search', 'first_site_search', 'second_site_search'], 'old_credit_usd': 1}
    store.put(LOCAL_SCOPE, 'settings', 'finder_criteria', {'selections': old})
    assert client.get('/finder/criteria?view=selections').json()['routes'] == ['freehire_search', 'ats_board_seed']
    assert client.put('/finder/criteria', json=old).status_code == 422


def test_retired_route_can_be_read_in_history_but_cannot_be_started(workspace, configured):
    client, store = workspace
    criteria = client.get('/finder/criteria').json()
    old = {**criteria, 'enabled_routes': ['retired_site_search', 'ats_board_seed']}
    store.put(LOCAL_SCOPE, 'settings', 'finder_criteria', {'criteria': old})
    assert client.get('/finder/criteria').json()['enabled_routes'] == ['ats_board_seed']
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
    assert len(catalog['rule_schema']['$defs']['job_family']['oneOf']) == 44
    profile = {**migrated['rule_profile'], 'locations': {'tiers': [['boston_ma'], ['remote_us']]},
               'work_modes': ['hybrid', 'remote'], 'years': {'experience': 1, 'stretch': 1.5, 'read_range_as': 'low_end'},
               'families': {'wanted': ['implementation_onboarding'], 'nearby': [], 'excluded': [], 'unlisted_action': 'rank_lower'}}
    selection = {**migrated, 'family_mode': 'manual', 'role_categories': ['Implementation Manager / Consultant'], 'custom_roles': ['Field Partner'],
                 'role_list': [*migrated['role_list'], 'Field Partner'], 'rule_profile': profile}
    selection.pop('search_titles')
    role = 'Implementation Manager / Consultant'
    visible = {**selection, 'search_titles': {role: catalog['roles'][role], 'Field Partner': ['Field Partner']}}
    assert client.put('/finder/criteria', json=selection).json() == visible
    assert client.get('/finder/criteria?view=selections').json() == visible
    assert store.get(LOCAL_SCOPE, 'settings', 'finder_criteria')['selections'] == selection
    engine = client.get('/finder/criteria').json()
    assert engine['rule_profile'] == profile and engine['locations'] == ['Boston']
    for invalid in [{'role_categories': ['unlisted']}, {'target_count': -1}, {'role_list': []},
                    {'rule_profile': {**profile, 'work_modes': []}},
                    {'rule_profile': {**profile, 'families': {'nearby': ['unknown']}}}]:
        assert client.post('/finder/runs', json={'criteria': {**selection, **invalid}}).status_code == 422
    for incomplete in [{'routes': []}, {'rule_profile': None, 'role_categories': [], 'custom_roles': []}]:
        assert client.post('/finder/runs', json={'criteria': {**selection, **incomplete}}).status_code == 409
    rid = client.post('/finder/runs', json={'criteria': selection}).json()['id']
    client.put('/finder/criteria', json={**selection, 'rule_profile': {**profile, 'posting_age': 'd7'}})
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
    edited = {**original, 'role_list': [*presets[1:], custom], 'custom_roles': [custom], 'search_titles': {custom: [custom]}}
    assert client.put('/finder/criteria', json=edited).json() == edited
    client = TestClient(create_app(tmp_path))
    assert client.get(path).json() == edited
    assert client.put('/finder/criteria', json={**edited, 'custom_roles': []}).json()['role_list'] == edited['role_list']
    assert client.put('/finder/criteria', json={**edited, 'role_list': [], 'custom_roles': []}).json()['role_list'] == []
    assert client.get(path).json()['role_list'] == []
    assert client.put('/finder/criteria', json=original).json() == client.get(path).json() == original
    assert app.state.store.runs(LOCAL_SCOPE) == []


def test_titles_and_families_follow_role_edits_until_manually_overridden(workspace, configured):
    client, store = workspace
    path = '/finder/criteria?view=selections'
    initial = client.get(path).json()
    assert initial['family_mode'] == 'auto'
    assert initial['rule_profile']['families']['wanted'] == ['data_analyst']
    role = 'AI implementation'
    request = {**initial, 'role_categories': [], 'custom_roles': [role], 'role_list': [role],
               'search_titles': {role: ['Injected title']}}
    updated = client.put('/finder/criteria', json=request).raise_for_status().json()
    expected = [role, 'AI strategy', 'AI deployment', 'AI solutions']
    assert updated['search_titles'] == {role: expected}
    assert updated['rule_profile']['families']['wanted'] == ['implementation_onboarding']
    assert set(updated['rule_profile']['families']['nearby']) == {'forward_deployed_engineer', 'solutions_technical_consulting'}
    assert client.get(path).json() == updated
    run = client.post('/finder/runs', json={'criteria': request}).raise_for_status().json()
    frozen = store.get_run(LOCAL_SCOPE, run['id'])['criteria']
    assert frozen['seed_titles'] == expected
    assert frozen['rule_profile'] == updated['rule_profile']

    manual = {'wanted': ['product_manager'], 'nearby': ['marketing'],
              'excluded': ['forward_deployed_engineer'], 'unlisted_action': 'rank_lower'}
    updated['family_mode'] = 'manual'
    updated['rule_profile']['families'] = manual
    client.put('/finder/criteria', json=updated).raise_for_status()
    assert client.get(path).json()['rule_profile']['families'] == manual
    assert client.get('/finder/criteria').json()['seed_titles'] == expected
    updated['family_mode'] = 'auto'
    restored = client.put('/finder/criteria', json=updated).json()
    assert restored['rule_profile']['families'] == {**manual, 'wanted': ['implementation_onboarding'],
                                                   'nearby': ['solutions_technical_consulting']}
    cleared = client.put('/finder/criteria', json={**restored, 'custom_roles': []}).json()
    assert cleared['search_titles'] == {}
    assert cleared['rule_profile']['families'] == {**manual, 'wanted': [], 'nearby': []}


def test_retired_structured_fields_never_affect_ui_rules_or_limits(workspace, configured):
    client, store = workspace
    old = {'custom_roles': ['Example analyst'], 'workplace': ['Remote'], 'preferences': ['Old or unknown preference'],
           'note': 'Discard this example note', 'per_branch_search_budget': 0, 'backlog_cap': 1,
           'recency_bonus': 100}
    store.put(LOCAL_SCOPE, 'settings', 'finder_criteria', {'selections': old})
    visible = client.get('/finder/criteria?view=selections').json()
    hidden = {'preferences', 'note', 'per_branch_search_budget', 'backlog_cap', 'recency_bonus'}
    assert not hidden.intersection(visible) and 'Example analyst' in visible['role_list']
    assert 'preferences' not in client.get('/finder/options').json()
    assert client.put('/finder/criteria', json=old).status_code == 200
    assert client.get('/finder/criteria?view=selections').json() == visible
    run = client.post('/finder/runs', json={'criteria': old}).json()
    engine = store.get_run(LOCAL_SCOPE, run['id'])['criteria']
    assert engine['preference_checks'] == engine['dealbreakers'] == engine['must_have_keywords'] == []
    assert engine['candidate_notes'] == '' and not any('preference' in s.lower() for s in engine['selection_guidance'])
    assert (engine['per_branch_search_budget'], engine['backlog_cap'], engine['recency_bonus']) == (3, 120, 5)


def test_company_exclusions_and_display_preferences_persist_and_reach_finder(workspace, configured):
    client, store = workspace
    path = '/finder/criteria?view=selections'
    initial = client.get(path).json()
    profile = {**initial['rule_profile'], 'excluded_companies': ['Snowy Peaks'],
               'company_history_tags': ['applied_before']}
    selected = {**initial, 'rule_profile': profile, 'role_categories': ['Data Analyst']}
    assert client.put('/finder/criteria', json=selected).status_code == 200
    assert client.get(path).json() == selected
    run = client.post('/finder/runs').json()
    frozen = store.get_run(LOCAL_SCOPE, run['id'])['criteria']
    assert frozen['rule_profile'] == profile
    assert frozen['excluded_companies'] == ['Snowy Peaks']


def test_saved_searches_keep_independent_pools_feedback_and_review_capacity(workspace, configured, monkeypatch, tmp_path):
    from datetime import timedelta

    from career_agent.finder.freehire import Freehire, opening
    from career_agent.finder.queue import maintain_pools

    client, store = workspace
    monkeypatch.delenv('ANTHROPIC_API_KEY')
    full = client.patch('/finder/searches/default', json={'name': 'Full-time'}).json()
    part = client.post('/finder/searches', json={'name': 'Part-time'}).json()
    assert client.get('/finder/searches').json() == [full, part]
    full_query, part_query = ({'search_id': search['id']} for search in (full, part))
    assert client.get('/finder/criteria', params={'search_id': 'missing'}).status_code == 404
    assert client.put('/apply-deck/weekly-target', params=full_query, json={'limit': 28}).is_success
    assert client.put('/apply-deck/weekly-target', params=part_query, json={'limit': 70}).is_success

    listings = [
        (1, 'Data Analyst', 'FullTime'),
        (2, 'Research Analyst', 'PartTime'),
        (3, 'SQL Analyst', ''),
        (4, 'Reporting Analyst', ''),
        (5, 'Analytics Engineer', 'PartTime'),
    ]
    closed = set()
    def search(self, query, criteria, budget):
        jobs = [opening(dict(company=f'Example {i}', title=title, employment_type=employment_type,
                             work_mode='remote', location='Remote - US', countries=['us'],
                             posted_at=datetime.now(timezone.utc).date().isoformat(), source='greenhouse',
                             external_id=f'example{i}:{i}')) for i, title, employment_type in listings]
        budget.event('feed_fetch', board='fixture', scanned=len(jobs), title_matches=len(jobs))
        yield from budget.ordered(jobs)

    monkeypatch.setattr(Freehire, 'search', search)
    monkeypatch.setattr(runtime, 'is_live', lambda job: int(job.url.rsplit('/', 1)[-1]) not in closed)
    for query, role, employment in ((full_query, 'Data Analyst', 'full_time'), (part_query, 'Research Analyst', 'part_time')):
        cfg = dict(custom_roles=[role], routes=['freehire_search'],
                   rule_profile={'locations': {'tiers': [['remote_us']]}, 'employment_types': [employment]})
        assert client.put('/finder/criteria', params=query, json=cfg).is_success
    first = client.post('/finder/runs', params=full_query).json()
    second = client.post('/finder/runs', params=part_query).json()
    assert first['id'] != second['id'] and first['target_count'] == 4 and second['target_count'] == 10
    assert client.post('/finder/runs', params=full_query).json()['id'] == first['id']
    assert client.post('/finder/runs', params=part_query).json()['id'] == second['id']
    assert tick(store) == tick(store) == (True, True)

    def jobs(query):
        return {j['title']: j for j in client.get('/finder/backlog', params=query).json()}

    full_jobs, part_jobs = jobs(full_query), jobs(part_query)
    assert set(full_jobs) == {'Data Analyst', 'SQL Analyst', 'Reporting Analyst'}
    assert set(part_jobs) == {'Research Analyst', 'SQL Analyst', 'Reporting Analyst', 'Analytics Engineer'}
    first_deck = client.get('/apply-deck', params=full_query).json()
    second_deck = client.get('/apply-deck', params=part_query).json()
    assert first_deck['weekly']['picked'] == 3 and second_deck['weekly']['picked'] == 2
    first_ids = {card['finder_id'] for card in first_deck['cards']}
    second_ids = {card['finder_id'] for card in second_deck['cards']}
    assert first_ids.isdisjoint(second_ids)
    assert {job['url'] for job in full_jobs.values() if job['id'] in first_ids}.isdisjoint(
        job['url'] for job in part_jobs.values() if job['id'] in second_ids)
    pipeline = client.get('/apply-deck', params={'all_searches': True}).json()['pipeline']
    assert {row['finder_id'] for row in pipeline} == first_ids | second_ids
    assert {row['search_id'] for row in pipeline if row['finder_id'] in second_ids} == {part['id']}
    named_card = next(iter(second_ids))
    assert client.get('/apply-deck', params={'card': named_card}).json()['weekly']['limit'] == 70
    assert client.get(f'/apply-deck/{named_card}/detail').is_success
    assert not first_deck['submit_enabled'] and not second_deck['submit_enabled']

    full_job, part_job = full_jobs['SQL Analyst'], part_jobs['SQL Analyst']
    assert full_job['id'] != part_job['id'] and full_job['url'] == part_job['url']
    assert client.post(f"/finder/jobs/{full_job['id']}/feedback", params=part_query, json={'feedback': 'no'}).status_code == 404
    assert client.post(f"/finder/jobs/{full_job['id']}/feedback", params=full_query, json={'feedback': 'yes'}).is_success
    assert jobs(part_query)['SQL Analyst']['saved_in_other_searches'] == ['Full-time']
    assert client.post(f"/finder/jobs/{part_job['id']}/feedback", params=part_query, json={'feedback': 'no'}).is_success
    assert jobs(full_query)['SQL Analyst']['feedback'] == 'yes'
    assert 'SQL Analyst' not in jobs(part_query)
    assert len(client.get('/finder/preferences', params=full_query).json()['signals']) == 1
    assert client.get('/finder/preferences', params=part_query).json()['signals'][0]['feedback'] == 'no'

    client = TestClient(create_app(tmp_path))
    assert jobs(full_query)['SQL Analyst']['feedback'] == 'yes'
    assert 'SQL Analyst' not in jobs(part_query)
    assert client.get('/finder/criteria', params=part_query).json()['target_roles'] == ['Research Analyst']
    for queued in store.runs(LOCAL_SCOPE):
        if queued['agent'] == 'apply_deck':
            store.finish(LOCAL_SCOPE, queued['id'], 'interrupted', {})
    assert client.get('/finder/runs/latest', params=part_query).json()['status'] == 'queued'
    assert tick(store) == (True, True)
    maintain_pools(store, at=datetime.now(timezone.utc) + timedelta(days=1))
    closed.add(2)
    for query, initial in ((full_query, first), (part_query, second)):
        latest = client.get('/finder/runs/latest', params=query).json()
        assert latest['status'] == 'queued' and latest['id'] != initial['id']
    assert tick(store) == tick(store) == (True, True)
    assert 'Research Analyst' not in jobs(part_query) and 'Data Analyst' in jobs(full_query)
    assert 'SQL Analyst' not in jobs(part_query)
    assert store.all(LOCAL_SCOPE, 'submission_attempt') == []


@pytest.mark.parametrize('period,limit', [('day', 28), ('week', 22)])
def test_verified_pool_refills_only_below_pace_and_refreshes_daily(workspace, configured, monkeypatch, period, limit):
    from datetime import timedelta

    from career_agent.finder.freehire import Freehire, opening
    from career_agent.finder.queue import maintain_pools

    client, store = workspace
    store.put(LOCAL_SCOPE, 'settings', 'weekly_target', dict(period=period, limit=limit))
    calls, probes, closed = [], [], {1}
    def search(self, query, criteria, budget):
        calls.append(criteria.rule_profile.locations.tiers)
        remote = criteria.remote_ok
        ids = [6, 4, 5, 7, 8, 9, 10, 11, 12] if remote else [3, 1, 2]
        jobs = [opening(dict(company=f'Company {i}', title='Data Analyst', work_mode='remote' if remote else 'hybrid',
                             location='Remote - US' if remote else 'Chicago, IL', countries=['us'],
                             posted_at=f'2026-01-{20-i:02}', source='greenhouse', external_id=f'board{i}:{i}',
                             apply_url='https://freehire.me/api/v1/go/example')) for i in ids]
        budget.event('feed_fetch', board='test', scanned=len(ids), title_matches=len(ids))
        yield from budget.ordered(jobs)
        if not budget.stopped():
            assert not remote, 'fetched past a full pool'

    def verify(job):
        assert job.url.startswith('https://job-boards.greenhouse.io/board')
        number = int(job.url.split('/')[-1])
        probes.append(number)
        return number not in closed

    monkeypatch.setattr(Freehire, 'search', search)
    monkeypatch.setattr(runtime, 'is_live', verify)
    monkeypatch.setattr('career_agent.apply_deck.queue_found_jobs', lambda *a, **kw: None)
    criteria = dict(custom_roles=['Data Analyst'], include_adjacent=False, routes=['freehire_search'],
                    rule_profile={'locations': {'tiers': [['chicago_il'], ['remote_us'], ['new_york_ny']]}})
    started = client.post('/finder/runs', json={'criteria': criteria}).json()
    assert started['target_count'] == 4
    assert tick(store) == (True, True)

    def backlog():
        return client.get('/finder/backlog').json()

    def latest():
        return client.get('/finder/runs/latest').json()

    assert latest()['status'] == 'completed' and latest()['pool_count'] == 4
    assert calls == [[['chicago_il']], [['remote_us']]]
    assert sorted(probes) == [1, 2, 3, 4, 5]
    assert [j['company'] for j in backlog()] == [f'Company {i}' for i in [2, 3, 4, 5]]
    maintain_pools(store)
    assert latest()['status'] == 'completed'
    for job in backlog()[:3]:
        assert client.post(f"/finder/jobs/{job['id']}/feedback", json={'feedback': 'no'}).is_success
    queued = latest()
    assert queued['status'] == 'queued' and queued['pool_count'] == 1
    maintain_pools(store)
    assert latest()['id'] == queued['id']
    assert tick(store) == (True, True)
    assert latest()['outcome']['saved'] == 3
    assert {j['company'] for j in backlog()} == {f'Company {i}' for i in [5, 6, 7, 8]}

    closed.add(5)
    probes.clear()
    maintain_pools(store)
    assert latest()['status'] == 'completed'
    maintain_pools(store, at=datetime.now(timezone.utc) + timedelta(days=1))
    assert latest()['status'] == 'queued'
    assert tick(store) == (True, True)
    assert {5, 6, 7, 8, 9, 10, 11, 12} <= set(probes)
    assert {j['company'] for j in backlog()} == {f'Company {i}' for i in [6, 7, 8, 9]}
    assert latest()['pool_count'] == 4 and latest()['outcome']['saved'] == 4


@pytest.mark.parametrize('limit,pace,interviewed', [(400, 58, True), (400, 58, False), (70, 10, False), (1, 1, False)])
def test_search_discovers_fresh_jobs_daily_even_with_full_pool(workspace, configured, monkeypatch, limit, pace, interviewed):
    from datetime import timedelta

    from career_agent.finder.freehire import Freehire, opening
    from career_agent.finder.queue import maintain_pools

    client, store = workspace
    scope = LOCAL_SCOPE
    instant = datetime.now(timezone.utc)
    if interviewed:
        store.put(scope, 'settings', 'finder_profile', {'criteria': {}})
    store.put(scope, 'settings', 'weekly_target', {'period': 'week', 'limit': limit})
    assert client.put('/finder/criteria', json=dict(custom_roles=['Data Analyst'], include_adjacent=False,
                                                  routes=['freehire_search'], workplace=['Remote'])).is_success
    assert not client.get('/apply-deck').json()['submit_enabled']
    phase = 0

    def search(self, query, criteria, budget):
        jobs = []
        for i in range(60):
            key = 60 * phase + i
            age = i % 3 if phase else 3
            posted = (instant - timedelta(days=age)).date().isoformat()
            jobs.append(opening(dict(company=f'Example {key}', title='Data Analyst', work_mode='remote',
                                     location='Remote - US', countries=['us'], posted_at=posted,
                                     source='greenhouse', external_id=f'example{key}:{key}')))
        budget.event('feed_fetch', board='fixture', scanned=len(jobs), title_matches=len(jobs))
        yield from budget.ordered(jobs)

    monkeypatch.setattr(Freehire, 'search', search)
    monkeypatch.setattr(runtime, 'is_live', lambda job: True)
    monkeypatch.setattr('career_agent.apply_deck.queue_found_jobs', lambda *a, **kw: None)

    def latest():
        return client.get('/finder/runs/latest').json()

    if interviewed:
        maintain_pools(store, at=instant)
    else:
        assert client.post('/finder/runs').is_success
    first = latest()
    assert first['status'] == 'queued' and first['target_count'] == pace
    assert client.get('/apply-deck/attention').json() == {'waiting': 0, 'runs': []}
    assert tick(store) == (True, True)
    assert latest()['outcome']['saved'] == latest()['pool_count'] == pace
    expected = [dict(id=first['id'], search_id='default', matches=pace)] if interviewed else []
    assert client.get('/apply-deck/attention').json()['runs'] == expected
    maintain_pools(store, at=instant)
    assert latest()['id'] == first['id']

    phase = 1
    tomorrow = instant + timedelta(days=1)
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = [pool.submit(maintain_pools, store, at=tomorrow) for _ in range(3)]
        for result in results:
            result.result()
    second = latest()
    assert second['id'] != first['id'] and second['status'] == 'queued'
    assert tick(store) == (True, True)
    assert latest()['outcome']['saved'] == latest()['pool_count'] == pace
    rows = client.get('/finder/backlog').json()
    assert len(rows) == pace and all(int(row['company'].split()[-1]) >= 60 for row in rows)
    ages = [row['posted_at'] for row in rows]
    assert ages == sorted(ages, reverse=True)
    maintain_pools(store, at=tomorrow)
    assert sum(run['agent'] == 'finder' for run in store.runs(scope)) == 2


def test_followed_boards_are_first_in_daily_search(workspace, monkeypatch):
    from career_agent.finder.queue import maintain_pools
    from career_agent.finder.graph import Finder
    from career_agent.finder.seed_boards import SeedBoards

    monkeypatch.setenv('CAREER_ALLOW_LIVE', '1')
    monkeypatch.setenv('CAREER_CONFIG_ENV_ONLY', '1')
    client, store = workspace
    selections = dict(custom_roles=['Implementation Consultant'], cities=['Chicago, IL'], routes=['ats_board_seed'],
                      seed_boards=['https://boards.greenhouse.io/summit?source=example',
                                   'https://job-boards.greenhouse.io/summit/', 'https://jobs.lever.co/team',
                                   'https://jobs.ashbyhq.com/studio'])
    assert client.put('/finder/criteria', json=selections).is_success
    assert client.put('/finder/criteria', json={**selections, 'seed_boards': ['https://jobs.lever.co.test/team']}).status_code == 422
    assert client.get('/finder/criteria?view=selections').json()['seed_boards'] == [
        'greenhouse:summit', 'lever:team', 'ashby:studio']
    store.put(LOCAL_SCOPE, 'settings', 'weekly_target', {'limit': 7})
    maintain_pools(store)
    run = client.get('/finder/runs/latest').json()
    daily = Criteria.model_validate(store.get_run(LOCAL_SCOPE, run['id'])['criteria'])
    reads = []

    def feed(ats, board):
        reads.append((ats, board))
        if board != 'summit':
            return [], []
        return [dict(url='https://job-boards.greenhouse.io/summit/jobs/1432', title='Implementation Consultant',
                     company='Summit', location='Chicago, IL', description='Implement software.')], []

    jobs, _ = Finder(store, LOCAL_SCOPE, run['id'], daily, {'ats_board_seed': SeedBoards(feed)},
                     verify=lambda job: True).run()
    assert [job['company'] for job in jobs] == ['Summit']
    assert reads == [('greenhouse', 'summit'), ('lever', 'team'), ('ashby', 'studio')]


def test_paste_job_checks_the_board_and_adds_once_to_the_selected_pool(workspace, monkeypatch):
    monkeypatch.setenv('CAREER_CONFIG_ENV_ONLY', '1')
    monkeypatch.setenv('CAREER_ALLOW_LIVE', '1')
    client, store = workspace
    search = client.post('/finder/searches', json={'name': 'Other'}).json()['id']
    store.put(LOCAL_SCOPE, 'settings', 'finder_pool:' + search, {'ids': [], 'run_id': 'completed'})
    path = '/finder/jobs?search_id=' + search
    url = 'https://job-boards.greenhouse.io/summit/jobs/1432'
    reads = []

    def read(ats, board, *, eu):
        reads.append((ats, board, eu))
        return [dict(url=url, title='Implementation Consultant', company='Summit',
                     description='Implement software.', location='Chicago, IL')], []

    monkeypatch.setattr('career_agent.employer_boards.read_board', read)
    for invalid in ['https://127.0.0.1/', 'https://jobs.lever.co.test/team/1', 'https://name@jobs.lever.co/team/1']:
        assert client.post(path, json={'url': invalid}).status_code == 422
    assert not reads
    assert client.post(path, json={'url': url + '9'}).status_code == 404
    assert reads == [('greenhouse', 'summit', False)]
    assert client.post(path, json={'url': url + '?tracking=ignored'}).status_code == 201
    assert client.post(path, json={'url': url}).status_code == 409
    job, = client.get('/finder/backlog?search_id=' + search).json()
    assert job['employer_url'] == url
    assert client.get('/finder/backlog').json() == []
    assert not store.all(LOCAL_SCOPE, 'submission_attempt')


def test_saved_searches_catch_up_once_on_restart(workspace, monkeypatch):
    from datetime import timedelta
    from career_agent.finder.queue import maintain_pools

    client, store = workspace
    monkeypatch.setenv('CAREER_ALLOW_LIVE', '1')
    other = client.post('/finder/searches', json={'name': 'Remote'}).json()['id']
    client.post('/finder/searches', json={'name': 'Empty'})
    assert client.put('/finder/criteria', params={'search_id': other},
                      json={'custom_roles': ['Data Analyst']}).is_success
    instant = datetime.now(timezone.utc)
    for day in (instant, instant + timedelta(days=4)):
        with ThreadPoolExecutor(max_workers=3) as workers:
            list(workers.map(lambda _: maintain_pools(store, at=day), range(3)))
        queued = [r for r in store.runs(LOCAL_SCOPE) if r['status'] == 'queued']
        assert sorted(r['search_id'] for r in queued) == sorted(['default', other])
        for run in queued:
            store.finish(LOCAL_SCOPE, run['id'], 'completed', {})
        maintain_pools(store, at=day)
        assert all(r['status'] == 'completed' for r in store.runs(LOCAL_SCOPE))
    assert len(store.runs(LOCAL_SCOPE)) == 4


def test_active_search_conflict_and_interrupted_retry(workspace, monkeypatch):
    from career_agent.finder.queue import maintain_pools

    client, store = workspace
    monkeypatch.setenv('CAREER_ALLOW_LIVE', '1')
    request = {'criteria': {'custom_roles': ['Data Analyst']}}
    started = client.post('/finder/runs', json=request).json()
    assert client.post('/finder/runs', json=request).json()['id'] == started['id']
    conflict = client.post('/finder/runs', json={'criteria': {'custom_roles': ['Designer']}})
    assert conflict.status_code == 409
    assert client.get('/finder/criteria').json()['target_roles'] == ['Data Analyst']
    store.finish(LOCAL_SCOPE, started['id'], 'interrupted', {})
    maintain_pools(store)
    assert client.get('/finder/runs/latest').json()['status'] == 'queued'


@pytest.mark.parametrize('different', [False, True])
def test_concurrent_finder_starts(workspace, monkeypatch, different):
    from threading import Barrier

    monkeypatch.setenv('CAREER_ALLOW_LIVE', '1')
    client, store = workspace
    settings = client.get('/finder/criteria').json()
    barrier = Barrier(2)

    def start(title):
        barrier.wait(timeout=10)
        criteria = {**settings, 'seed_titles': [title], 'enabled_routes': ['ats_board_seed']}
        return client.post('/finder/runs', json={'criteria': criteria})

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(start, ['Analyst', 'Engineer' if different else 'Analyst']))
    assert sorted(r.status_code for r in results) == [202, 409 if different else 202]
    accepted = {r.json()['id'] for r in results if r.status_code == 202}
    assert len(accepted) == 1
    run = store.get_run(LOCAL_SCOPE, accepted.pop())
    assert client.get('/finder/criteria').json() == run['criteria']


def test_finder_active_snapshot_survives_saved_edits(workspace, monkeypatch):
    monkeypatch.setenv('CAREER_ALLOW_LIVE', '1')
    client, _ = workspace
    url = '/finder/criteria?view=selections'
    criteria = client.get(url).json()
    assert client.post('/finder/runs', json={'criteria': criteria}).status_code == 202
    assert client.put('/finder/criteria', json={**criteria, 'target_count': 3}).is_success
    assert client.get('/finder/runs/latest').json()['selections'] == criteria


def test_backlog_read_does_not_take_writer(workspace, monkeypatch):
    from contextlib import contextmanager

    client, store = workspace
    statements = []
    original = store.db

    @contextmanager
    def traced(*args, **kwargs):
        with original(*args, **kwargs) as db:
            db.set_trace_callback(statements.append)
            yield db

    monkeypatch.setattr(store, 'db', traced)
    assert client.get('/finder/backlog').is_success
    assert not any(s.startswith(('BEGIN IMMEDIATE', 'INSERT', 'UPDATE', 'DELETE')) for s in statements)


def test_backlog_read_does_not_resolve_redirects(workspace, monkeypatch):
    from career_agent.finder.backlog import Backlog

    client, store = workspace
    with store.db() as db:
        job = dict(company='Example', title='Analyst', location='Chicago',
                   url='https://example.invalid/jobs/1', posted_at=None)
        db.execute("""INSERT INTO finder_jobs (scope,run_id,canonical_url,company_key,route,posting,created_at)
                      VALUES (?,?,?,?,?,?,?)""", (LOCAL_SCOPE, 'fixture', job['url'], 'example',
                                                   'ats_board_seed', json.dumps(job), '2026-01-01'))
    calls = []
    monkeypatch.setattr(Backlog, 'resolve', lambda self, job_id: calls.append(job_id) or {})
    card, = client.get('/finder/backlog').json()
    assert card['company'] == 'Example'
    assert not calls
