import json
from types import SimpleNamespace
import pytest
from fastapi.testclient import TestClient
from career_agent.api import create_app
from career_agent.config import KEYS, readiness
from career_agent.discovery import public_url, web_jobs
from career_agent.filters import apply_filters
from career_agent.models import Preferences
from career_agent.providers import AnthropicProvider, ModelReply
from career_agent.registry import inspect_agent
from career_agent.store import Store


@pytest.fixture(autouse=True)
def isolate_configuration(monkeypatch, tmp_path):
    monkeypatch.setattr('career_agent.config.ROOT', tmp_path)
    for key in KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv('CAREER_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('CAREER_SEARCH_PROVIDER', 'anthropic')


def test_dotenv_is_server_only_allowlisted_and_has_explicit_precedence(tmp_path, monkeypatch):
    from career_agent.config import settings
    (tmp_path / 'provider.json').write_text(json.dumps({'ANTHROPIC_API_KEY': 'json-secret',
                                                       'CAREER_OPPORTUNITY_MODEL': 'json-model'}))
    (tmp_path / '.env').write_text('ANTHROPIC_API_KEY="file-${SECRET}-literal"\n'
                                 'CAREER_OPPORTUNITY_MODEL=\nCAREER_ALLOW_LIVE=0\n'
                                 'UNRELATED=value\n')
    assert settings()['ANTHROPIC_API_KEY'] == 'file-${SECRET}-literal'
    assert settings()['CAREER_OPPORTUNITY_MODEL'] == 'json-model'
    assert 'UNRELATED' not in settings()
    import os
    assert 'ANTHROPIC_API_KEY' not in os.environ
    assert not readiness()['ready']
    state = TestClient(create_app(tmp_path)).get('/state').json()
    assert state['provider']['key_present']
    assert 'file-${SECRET}-literal' not in json.dumps(state)
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'environment-secret')
    assert settings()['ANTHROPIC_API_KEY'] == 'environment-secret'
    monkeypatch.delenv('ANTHROPIC_API_KEY')
    (tmp_path / '.env').write_text('ANTHROPIC_API_KEY=edited-secret\nCAREER_ALLOW_LIVE=0\n')
    assert settings()['ANTHROPIC_API_KEY'] == 'edited-secret'


def configure(monkeypatch):
    for key, value in {'ANTHROPIC_API_KEY': 'test-only-secret', 'CAREER_ALLOW_LIVE': '1',
                       'CAREER_OPPORTUNITY_MODEL': 'fake-model', 'CAREER_INPUT_USD_PER_MTOK': '1',
                       'CAREER_OUTPUT_USD_PER_MTOK': '2', 'CAREER_RUN_CAP_USD': '1', 'CAREER_TOTAL_CAP_USD': '2'}.items():
        monkeypatch.setenv(key, value)


def job(**updates):
    return {'id': 'job1', 'title': 'AI implementation engineer', 'company': 'Acme', 'description': 'Build Python APIs',
            'location': 'Chicago', 'remote_status': 'remote', **updates}


def test_live_api_gates_and_no_sample_modes(tmp_path, monkeypatch):
    app = create_app(tmp_path)
    client = TestClient(app)
    assert client.post('/runs', json={}).status_code == 409
    assert client.post('/runs', json={'mode': 'rehearsal'}).status_code == 422
    assert client.post('/runs', json={'source': 'fixtures'}).status_code == 422
    configure(monkeypatch)
    assert client.post('/runs', json={}).status_code == 202  # discovery needs no resume
    with monkeypatch.context() as paused:
        paused.setenv('CAREER_ALLOW_LIVE', '0')
        upload = client.post('/documents', files={'file': ('resume.txt', b'Built Python integrations for customer workflows.', 'text/plain')})
        assert upload.status_code == 200
    assert client.post('/runs', json={}).status_code == 202
    queued = app.state.store.claim()
    assert queued['payload']['source'] == 'web'
    assert queued['payload']['mode'] == 'anthropic'
    state = client.get('/state').json()
    assert state['provider']['key_present']
    assert 'test-only-secret' not in json.dumps(state)


def test_archive_is_hidden_without_deleting_resume(tmp_path):
    app = create_app(tmp_path)
    store = app.state.store
    id = store.enqueue('local-candidate', {'mode': 'rehearsal', 'source': 'fixtures'})
    store.finish('local-candidate', id, 'completed', {})
    store.put('local-candidate', 'document', 'resume', {'name': 'resume.txt', 'text': 'Existing resume'})
    state = TestClient(app).get('/state').json()
    assert state['runs'] == []
    assert state['documents'][0]['id'] == 'resume'
    assert len(store.runs('local-candidate')) == 1
    store.episode('local-candidate', 'old-feedback', 'Old test feedback', {'job_id': 'fixture:adoption'})
    assert inspect_agent(store, 'local-candidate', 'opportunity')['memory']['episodic'] == []


def test_readiness_validates_key_model_limits_rates(monkeypatch):
    assert not readiness()['ready']
    configure(monkeypatch)
    assert readiness()['ready']
    monkeypatch.setenv('CAREER_INPUT_USD_PER_MTOK', 'nan')
    assert not readiness()['ready']
    monkeypatch.setenv('CAREER_INPUT_USD_PER_MTOK', '1')
    monkeypatch.setenv('CAREER_ALLOW_LIVE', '0')
    assert readiness()['configured'] and not readiness()['ready']


def test_filter_settings_roundtrip_and_validation(tmp_path):
    client = TestClient(create_app(tmp_path))
    prefs = Preferences(keywords='Python', experience_levels=['mid_senior'], employment_types=['full_time'],
                        salary_min=100000, posted_within_days=7, excluded_companies='Acme', source_domains=['linkedin.com']).model_dump()
    assert client.put('/preferences', json=prefs).status_code == 200
    assert client.get('/state').json()['preferences']['salary_min'] == 100000
    assert client.put('/preferences', json={**prefs, 'source_domains': ['https://localhost/private']}).status_code == 422
    assert client.put('/preferences', json={**prefs, 'remote': 'required', 'workplace_types': ['onsite']}).status_code == 422


def test_unknown_salary_and_distance_are_not_claimed_as_matches():
    prefs = Preferences(salary_min=100000, radius_miles=25).model_dump()
    accepted, excluded = apply_filters([job()], prefs)
    assert not excluded
    checks = {c['filter']: c['status'] for c in accepted[0]['filter_checks']}
    assert checks['salary_min'] == checks['radius'] == 'unknown'
    accepted, excluded = apply_filters([job()], {**prefs, 'unknown_policy': 'exclude'})
    assert accepted == [] and excluded


def test_known_filter_conflicts_are_excluded():
    cases = [({'excluded_companies': 'Acme'}, job()), ({'excluded_keywords': 'Python'}, job()),
             ({'remote': 'required'}, job(remote_status='onsite')),
             ({'salary_min': 100000}, job(salary_max=80000, salary_currency='USD', salary_period='annual')),
             ({'posted_within_days': 7}, job(source_posted_at='2001-01-01'))]
    for changes, row in cases:
        accepted, excluded = apply_filters([row], Preferences(**changes).model_dump())
        assert not accepted and excluded


def test_memory_is_partitioned_by_agent_and_candidate(tmp_path):
    store = Store(tmp_path)
    store.put('one', 'procedure', 'lesson', {'agent': 'company', 'text': 'Company lesson'})
    store.put('one', 'agent_fact', 'a', {'agent': 'company', 'text': 'Company knowledge'})
    store.episode('one', 'episode', 'Company event', {}, agent='company')
    opportunity = inspect_agent(store, 'one', 'opportunity')
    assert opportunity['memory']['procedural'] == [] and opportunity['memory']['agent_semantic'] == []
    assert opportunity['memory']['episodic'] == []
    assert store.episodes('one', 'company')[0]['summary'] == 'Company event'
    assert inspect_agent(store, 'other', 'company')['memory']['procedural'] == []


class SearchProvider:
    def __init__(self, url='https://employer.example/jobs/1', pause=False):
        self.url, self.pause, self.calls = url, pause, 0
    def generate(self, messages, tools, system, search_uses=0):
        self.calls += 1
        assert tools[0]['max_uses'] == search_uses == 2
        assert tools[0]['allowed_domains'] == ['employer.example']
        content = [{'type': 'web_search_tool_result', 'content': [{'type': 'web_search_result', 'url': 'https://employer.example/jobs/1', 'title': 'Implementation role', 'encrypted_content': 'private-provider-content'}]}]
        if self.pause and self.calls == 1:
            return ModelReply(content, stop_reason='pause_turn')
        content.append({'type': 'text', 'text': json.dumps({'jobs': [{'title': 'AI Engineer', 'company': 'Acme', 'description': 'Build APIs', 'url': self.url}]})})
        return ModelReply(content)


def test_web_discovery_requires_observed_urls_and_handles_continuation(tmp_path):
    store = Store(tmp_path)
    prefs = Preferences(source_domains=['employer.example']).model_dump()
    provider = SearchProvider(pause=True)
    jobs, errors = web_jobs(provider, 'AI roles', prefs, store, 'one', 'run')
    assert provider.calls == 2 and len(jobs) == 1 and not errors
    assert jobs[0]['availability'] == 'indexed_unverified'
    assert jobs[0]['source_posted_at'] is None
    assert 'private-provider-content' not in json.dumps(store.events('one', 'run'))
    jobs, errors = web_jobs(SearchProvider(url='https://invented.example/jobs/1'), 'AI', prefs, store, 'one', 'run2')
    assert not jobs and errors


@pytest.mark.parametrize('url', ['javascript:alert(1)', 'https://127.0.0.1/x', 'https://localhost/x', 'https://user:pass@employer.example/x', 'https://10.0.0.1/x', 'http://employer.example/x'])
def test_unsafe_source_links_are_rejected(url):
    assert not public_url(url)


def test_search_usage_is_metered_with_fee_and_latency(tmp_path, monkeypatch):
    import anthropic
    configure(monkeypatch)
    class Messages:
        def count_tokens(self, **kwargs):
            return SimpleNamespace(input_tokens=100)
        def create(self, **kwargs):
            assert kwargs['max_tokens'] == 4000
            return SimpleNamespace(usage=SimpleNamespace(input_tokens=200, output_tokens=100, server_tool_use=SimpleNamespace(web_search_requests=2)), content=[], stop_reason='end_turn')
    monkeypatch.setattr(anthropic, 'Anthropic', lambda **kwargs: SimpleNamespace(messages=Messages()))
    store = Store(tmp_path)
    result = AnthropicProvider(store, 'one', 'run').generate([], [], 'test', search_uses=2)
    assert result.cost == pytest.approx(.0204)
    event = next(e for e in store.events('one', 'run') if e['kind'] == 'usage')
    assert event['payload']['search_requests'] == 2
    assert event['payload']['latency_ms'] >= 0
    assert store.usage('one')['held'] == 0


def test_uncertain_provider_failure_retains_reservation(tmp_path, monkeypatch):
    import anthropic
    configure(monkeypatch)
    class Messages:
        def count_tokens(self, **kwargs):
            return SimpleNamespace(input_tokens=100)
        def create(self, **kwargs):
            raise TimeoutError('uncertain request')
    monkeypatch.setattr(anthropic, 'Anthropic', lambda **kwargs: SimpleNamespace(messages=Messages()))
    store = Store(tmp_path)
    with pytest.raises(RuntimeError, match="Provider request failed"):
        AnthropicProvider(store, 'one', 'run').generate([], [], 'test', search_uses=2)
    assert store.usage('one')['held'] > .02
    assert 'test-only-secret' not in json.dumps(store.events('one', 'run'))


def test_human_quality_review_requires_completed_live_run(tmp_path):
    app = create_app(tmp_path)
    store = app.state.store
    id = store.enqueue('local-candidate', {'mode': 'anthropic', 'source': 'web'})
    client = TestClient(app)
    assert client.post(f'/runs/{id}/review', json={'relevance': 1, 'grounding': 0}).status_code == 409
    store.finish('local-candidate', id, 'completed', {})
    assert client.post(f'/runs/{id}/review', json={'relevance': 1, 'grounding': 0, 'notes': 'Needs better location evidence'}).status_code == 200
    event = store.events('local-candidate', id)[0]
    assert event['kind'] == 'quality_review' and event['payload']['reviewer'] == 'human'
    assert (event['payload']['earned'], event['payload']['possible']) == (1, 2)
    assert client.post(f'/runs/{id}/review', json={'relevance': 4, 'grounding': 3}).status_code == 422


def test_full_live_path_search_filters_evidence_and_evaluation(tmp_path):
    from career_agent.harness import execute
    store = Store(tmp_path)
    store.put('one', 'document', 'resume', {'name': 'resume.txt', 'text': 'Built Python API integrations.'})
    store.put('one', 'settings', 'preferences', Preferences(source_domains=['employer.example']).model_dump())
    from support import BatchProvider, read_test_pages
    provider = BatchProvider()
    store.enqueue('one', {'mode': 'anthropic', 'source': 'web', 'max_results': 1})
    row = {**job(), 'url': 'https://employer.example/jobs/1'}
    execute(store, store.claim(), provider, source_loader=lambda *args: ([row], []), page_reader=read_test_pages)
    run = store.runs('one')[0]
    assert run['status'] == 'completed'
    assert run['jobs'][0]['url'] == row['url']
    assert run['assessments'] == []
    assert run['evaluation']['relevance'] == 'needs_human_review'
    assert run['duration_ms'] >= 0


def test_budget_stop_inside_search_is_terminal(tmp_path):
    from career_agent.harness import execute
    from career_agent.providers import BudgetStop
    class Provider:
        name = 'test'
        calls = 0
        def respond(self, *args):
            self.calls += 1
            return ModelReply([{'type': 'tool_use', 'id': '1', 'name': 'search_jobs', 'input': {'query': 'AI'}}])
        def generate(self, *args, **kwargs):
            raise BudgetStop('Spending cap reached; no model request sent')
    store = Store(tmp_path)
    store.enqueue('one', {'mode': 'anthropic', 'source': 'web'})
    provider = Provider()
    execute(store, store.claim(), provider)
    assert provider.calls == 1
    assert store.runs('one')[0]['status'] == 'partial'
    assert store.runs('one')[0]['stop_reason'] == 'budget_or_accounting_limit'
