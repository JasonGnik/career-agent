"""No browser/network: queue, readiness, dispatch and terminal pause integration."""
import pytest
from fastapi.testclient import TestClient
from career_agent import api, browser_source, tavily_search
from career_agent.config import KEYS, readiness
from career_agent.harness import execute
from career_agent.providers import AnthropicProvider
from career_agent.store import Store
from support import BatchProvider, read_test_pages
from support import discovery_item
from career_agent.providers import ModelReply


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setattr('career_agent.config.ROOT', tmp_path)
    for key in KEYS: monkeypatch.setenv(key, '')
    values = {'ANTHROPIC_API_KEY': 'test-only', 'CAREER_OPPORTUNITY_MODEL': 'test-model',
              'CAREER_ALLOW_LIVE': '1', 'CAREER_RUN_CAP_USD': '0.1', 'CAREER_TOTAL_CAP_USD': '1',
              'CAREER_INPUT_USD_PER_MTOK': '1', 'CAREER_OUTPUT_USD_PER_MTOK': '2',
              'CAREER_SEARCH_PROVIDER': 'tavily', 'CAREER_DATA_DIR': str(tmp_path)}
    for key, value in values.items(): monkeypatch.setenv(key, value)


def ready_browser(**overrides):
    return {'configured': True, 'blocked': None, 'searches_used': 0, 'search_limit': 3,
            'posting_reads_used': 0, 'posting_read_limit': 12,
            'login_status': 'Checked only when a controlled job action runs', **overrides}


def test_browser_can_queue_without_tavily_key_but_does_not_claim_login(tmp_path, monkeypatch):
    monkeypatch.setattr(api, 'browser_status', lambda store: ready_browser())
    app = api.create_app(tmp_path); client = TestClient(app)
    assert not readiness()['ready'] and readiness(require_search=False)['ready']
    assert client.post('/runs', json={'source': 'web'}).status_code == 409
    response = client.post('/runs', json={'source': 'linkedin_browser', 'max_results': 3})
    assert response.status_code == 202
    state = client.get('/state').json()
    assert state['runs'][0]['source'] == 'linkedin_browser'
    assert state['browser']['ready'] and 'Checked only' in state['browser']['login_status']
    assert state['provider']['model_ready'] and not state['provider']['ready']


@pytest.mark.parametrize('status', [ready_browser(configured=False), ready_browser(blocked='Security warning'),
                                    ready_browser(searches_used=3), ready_browser(posting_reads_used=12)])
def test_browser_setup_or_limits_block_queue(tmp_path, monkeypatch, status):
    monkeypatch.setattr(api, 'browser_status', lambda store: status)
    app = api.create_app(tmp_path); client = TestClient(app)
    response = client.post('/runs', json={'source': 'linkedin_browser'})
    assert response.status_code == 409 and app.state.store.runs('local-candidate') == []


def test_browser_source_respects_explicit_domain_selection(tmp_path, monkeypatch):
    monkeypatch.setattr(api, 'browser_status', lambda store: ready_browser())
    app = api.create_app(tmp_path); client = TestClient(app)
    assert client.put('/preferences', json={'source_domains': ['greenhouse.io']}).status_code == 200
    assert client.post('/runs', json={'source': 'linkedin_browser'}).status_code == 422


def test_model_provider_accepts_browser_source_without_tavily_configuration(tmp_path, monkeypatch):
    monkeypatch.setattr('anthropic.Anthropic', lambda **kwargs: object())
    model = AnthropicProvider(Store(tmp_path), 'one', 'run', search_required=False)
    assert model.search_required is False
    with pytest.raises(ValueError, match='Tavily'):
        AnthropicProvider(Store(tmp_path), 'one', 'other')


def test_harness_routes_both_tools_to_browser_and_never_tavily(tmp_path, monkeypatch):
    lead = {'id': 'one', 'url': 'https://www.linkedin.com/jobs/view/1234567890/',
            'title': 'Project Manager', 'company': 'Example', 'location': 'Chicago',
            'content': 'Responsibilities include operational project planning, vendor coordination and clear stakeholder communication. Requirements include project delivery experience and teamwork.',
            'source': 'linkedin_browser'}
    calls = []
    def search(query, prefs, store, scope, run): calls.append('search'); return [lead], []
    def read(rows, store, scope, run): calls.append('read'); return read_test_pages(rows)
    monkeypatch.setattr(browser_source, 'search_leads', search)
    monkeypatch.setattr(browser_source, 'read_postings', read)
    monkeypatch.setattr(tavily_search, 'search_leads', lambda *a: pytest.fail('Tavily must not be used'))
    monkeypatch.setattr(tavily_search, 'read_postings', lambda *a: pytest.fail('Tavily must not be used'))
    store = Store(tmp_path); store.enqueue('one', {'mode': 'anthropic', 'source': 'linkedin_browser', 'max_results': 1})
    execute(store, store.claim(), BatchProvider())
    run = store.runs('one')[0]
    assert run['status'] == 'completed' and run['jobs'][0]['source'] == 'linkedin_browser'
    assert calls == ['search', 'read']


def test_browser_pause_is_terminal_and_reason_is_preserved(tmp_path, monkeypatch):
    def stop(*args): raise browser_source.BrowserStop('Security warning; manual review', 'browser_blocked')
    monkeypatch.setattr(browser_source, 'search_leads', stop)
    store = Store(tmp_path); rid = store.enqueue('one', {'mode': 'anthropic', 'source': 'linkedin_browser', 'max_results': 1})
    model = BatchProvider(); execute(store, store.claim(), model)
    run = store.runs('one')[0]
    assert run['status'] == 'partial' and run['stop_reason'] == 'browser_blocked'
    assert model.calls == 1 and 'Security warning' in run['agent_note']
    assert any(e['kind'] == 'tool_error' and e['payload']['terminal'] for e in store.events('one', rid))


def test_existing_leads_allow_queue_after_search_allowance_is_exhausted(tmp_path, monkeypatch):
    monkeypatch.setattr(api, 'browser_status', lambda store: ready_browser(searches_used=3, cached_leads_count=3))
    client = TestClient(api.create_app(tmp_path))
    assert client.get('/state').json()['browser']['ready']
    assert client.post('/runs', json={'source': 'linkedin_browser'}).status_code == 202


def test_resume_seeds_leads_and_uses_observed_employer_without_more_searches(tmp_path, monkeypatch):
    lead = {'id': 'one', 'url': 'https://www.linkedin.com/jobs/view/1234567890/',
            'title': 'Project Manager', 'company': 'Unknown', 'location': 'Unknown',
            'content': 'Responsibilities include operational project planning, vendor coordination and clear stakeholder communication. Requirements include project delivery experience and teamwork.',
            'source': 'linkedin_browser'}
    monkeypatch.setattr(browser_source, 'browser_status', lambda store: ready_browser(searches_used=3))
    monkeypatch.setattr(browser_source, 'cached_leads', lambda store, prefs=None: [lead])
    monkeypatch.setattr(browser_source, 'search_leads', lambda *a: pytest.fail('No new searches permitted'))
    company_url = 'https://www.linkedin.com/company/elizahq/life/'
    def read(rows, *args):
        return read_test_pages([{**r, 'company': 'Eliza', 'location': 'United States', 'company_url': company_url} for r in rows])
    monkeypatch.setattr(browser_source, 'read_postings', read)
    class ResumeModel:
        name = 'scripted-test'
        calls = 0
        def respond(self, messages, tools, system, context):
            self.calls += 1
            assert 'search_jobs' not in [tool['name'] for tool in tools]
            assert context['jobs'][0]['id'] == 'one'
            if self.calls == 1:
                name, args = 'read_postings', {'source_ids': ['one']}
            else:
                name, args = 'submit_jobs', {'jobs': [discovery_item(lead)], 'summary': 'Matching job'}
            return ModelReply([{'type': 'tool_use', 'id': str(self.calls), 'name': name, 'input': args}])
    store = Store(tmp_path)
    rid = store.enqueue('one', {'mode': 'anthropic', 'source': 'linkedin_browser', 'max_results': 1})
    execute(store, store.claim(), ResumeModel())
    run = store.runs('one')[0]
    assert run['status'] == 'completed'
    assert run['jobs'][0]['company'] == 'Eliza' and run['jobs'][0]['company_url'] == company_url
    assert run['jobs'][0]['location'] == 'United States'
    assert any(e['kind'] == 'browser_seeded' for e in store.events('one', rid))


def test_budget_skips_stay_unreviewed_and_cached_pages_remain_available(tmp_path, monkeypatch):
    def lead(id, cached=False):
        return {'id': id, 'url': f'https://www.linkedin.com/jobs/view/123456789{id}/', 'title': 'Project Manager',
                'company': 'Example', 'location': 'Chicago', 'source': 'linkedin_browser',
                'content': 'Responsibilities include operational projects and stakeholder communication. Requirements include project delivery experience. ' * 2,
                'cached_read_status': 'page_checked' if cached else 'not_read'}
    rows = [lead('1'), lead('2', True), lead('3')]
    status = ready_browser(searches_used=3, posting_reads_used=11)
    monkeypatch.setattr(browser_source, 'browser_status', lambda store: status)
    monkeypatch.setattr(browser_source, 'cached_leads', lambda store, prefs=None: rows)
    def read(pending, *args):
        status['posting_reads_used'] = 12
        return [read_test_pages([r])[0] if r['id'] in ('1', '2') else {**r, 'read_status': 'budget_skipped', 'rejection_reason': 'Not inspected; allowance exhausted'} for r in pending]
    monkeypatch.setattr(browser_source, 'read_postings', read)
    class Model:
        name = 'scripted-test'; calls = 0
        def respond(self, messages, tools, system, context):
            self.calls += 1
            steps = [
                ('read_postings', {'source_ids': ['1', '3']}),
                ('submit_jobs', {'jobs': [discovery_item(rows[0])], 'rejected': [{'source_id': '2', 'category': 'not_reviewed', 'reason': 'No allowance'}]}),
                ('read_postings', {'source_ids': ['2']}),
                ('submit_jobs', {'jobs': [discovery_item(rows[1])]}),
            ]
            name, args = steps[self.calls-1]
            return ModelReply([{'type': 'tool_use', 'id': str(self.calls), 'name': name, 'input': args}])
    store = Store(tmp_path); store.enqueue('one', {'mode': 'anthropic', 'source': 'linkedin_browser', 'max_results': 3})
    model = Model(); execute(store, store.claim(), model)
    run = store.runs('one')[0]
    assert run['stop_reason'] == 'browser_limit' and model.calls == 4
    assert len(run['jobs']) == 2 and run['rejections'] == []
    assert run['discovery_funnel'] == {'leads': 3, 'pages_read': 2, 'accepted': 2, 'rejected': 0, 'unreviewed': 1, 'held_for_review': 0}
    assert [d['source_id'] for d in run['deferred']] == ['3']


def test_skipped_page_cannot_supply_memory_or_be_reclassified_as_rejected(tmp_path, monkeypatch):
    rows = [{'id': id, 'url': f'https://www.linkedin.com/jobs/view/123456789{id}/', 'title': 'Project Manager',
             'company': 'Example', 'location': 'Chicago', 'source': 'linkedin_browser',
             'content': 'Responsibilities include project management and implementation. Requirements include stakeholder communication and project delivery experience. ' * 2} for id in ('1', '2')]
    status = ready_browser(searches_used=3, posting_reads_used=11)
    monkeypatch.setattr(browser_source, 'browser_status', lambda store: status)
    monkeypatch.setattr(browser_source, 'cached_leads', lambda store, prefs=None: rows)
    def read(pending, *args):
        status['posting_reads_used'] = 12
        return [read_test_pages([rows[0]])[0], {**{k:v for k,v in rows[1].items() if k != 'content'}, 'read_status': 'budget_skipped'}]
    monkeypatch.setattr(browser_source, 'read_postings', read)
    class Model:
        name = 'scripted-test'; calls = 0
        def respond(self, messages, tools, system, context):
            self.calls += 1
            steps = [('read_postings', {'source_ids': ['1', '2']}),
                     ('retain_memory', {'kind': 'agent_knowledge', 'source_id': '2', 'text': 'Unsupported source fact', 'excerpt': 'Responsibilities'}),
                     ('submit_jobs', {'jobs': [discovery_item(row) for row in rows]})]
            name, args = steps[self.calls-1]
            return ModelReply([{'type': 'tool_use', 'id': str(self.calls), 'name': name, 'input': args}])
    store = Store(tmp_path); rid = store.enqueue('one', {'mode': 'anthropic', 'source': 'linkedin_browser', 'max_results': 2})
    model = Model(); execute(store, store.claim(), model)
    run = store.runs('one')[0]; events = store.events('one', rid)
    assert run['stop_reason'] == 'browser_limit' and model.calls == 3
    assert run['rejections'] == [] and [d['source_id'] for d in run['deferred']] == ['2']
    assert len(run['jobs']) == 1 and run['discovery_funnel']['pages_read'] == 1
    errors = [e['payload'] for e in events if e['kind'] == 'tool_error']
    assert len(errors) == 1 and errors[0]['terminal'] is False
    assert 'skipped pages are not evidence' in errors[0]['message']
    assert not store.all('one', 'agent_fact')


def test_inspected_deferred_decision_stops_cached_only_run_after_two_calls(tmp_path, monkeypatch):
    rows = [{'id': id, 'url': f'https://www.linkedin.com/jobs/view/123456789{id}/', 'title': 'Project Manager',
             'company': 'Example', 'location': 'Chicago', 'source': 'linkedin_browser', 'cached_read_status': 'page_checked',
             'content': 'Responsibilities include project delivery. Requirements include stakeholder communication and 3+ years experience. ' * 2} for id in ('1', '2', '3')]
    monkeypatch.setattr(browser_source, 'browser_status', lambda store: ready_browser(searches_used=3, posting_reads_used=12))
    monkeypatch.setattr(browser_source, 'cached_leads', lambda store, prefs=None: rows)
    monkeypatch.setattr(browser_source, 'read_postings', lambda pending, *args: read_test_pages(pending))
    class Model:
        name = 'scripted-test'; calls = 0
        def respond(self, messages, tools, system, context):
            self.calls += 1
            if self.calls == 1:
                name, args = 'read_postings', {'source_ids': ['1', '2', '3']}
            elif self.calls == 2:
                name, args = 'submit_jobs', {'jobs': [discovery_item(row) for row in rows[:2]], 'rejected': [
                    {'source_id': '3', 'category': 'hard_filter_conflict', 'reason': 'Requires 3+ years so exclude'}]}
            else: pytest.fail('Inspected deferred decision must not force another model turn')
            return ModelReply([{'type': 'tool_use', 'id': str(self.calls), 'name': name, 'input': args}])
    store = Store(tmp_path); store.enqueue('one', {'mode': 'anthropic', 'source': 'linkedin_browser', 'max_results': 3})
    model = Model(); execute(store, store.claim(), model)
    run = store.runs('one')[0]
    assert model.calls == 2 and run['stop_reason'] == 'browser_limit'
    assert len(run['jobs']) == 2 and run['rejections'] == []
    assert run['deferred'][0]['source_id'] == '3' and run['deferred'][0]['inspected'] is True
