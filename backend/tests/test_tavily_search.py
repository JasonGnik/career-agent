import json
from types import SimpleNamespace
import httpx
import pytest
from career_agent.config import KEYS, readiness
from career_agent.models import Preferences
from career_agent.providers import AnthropicProvider, BudgetStop, ModelReply
from career_agent.store import Store
from career_agent import tavily_search


@pytest.fixture(autouse=True)
def config(monkeypatch, tmp_path):
    monkeypatch.setattr('career_agent.config.ROOT', tmp_path)
    for key in KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv('CAREER_DATA_DIR', str(tmp_path))
    for key, value in {'ANTHROPIC_API_KEY': 'test-anthropic', 'TAVILY_API_KEY': 'test-tavily',
                       'CAREER_OPPORTUNITY_MODEL': 'fake', 'CAREER_ALLOW_LIVE': '1',
                       'CAREER_RUN_CAP_USD': '1', 'CAREER_TOTAL_CAP_USD': '2',
                       'CAREER_INPUT_USD_PER_MTOK': '1', 'CAREER_OUTPUT_USD_PER_MTOK': '2'}.items():
        monkeypatch.setenv(key, value)


def response():
    return {'results': [{'url': 'https://employer.example/jobs/1', 'title': 'AI role', 'content': 'Build Python APIs at Acme.'}], 'usage': {'credits': 1}}


class Extractor:
    def generate(self, messages, tools, system, **kwargs):
        assert tools == [] and kwargs['stage'] == 'job_extraction'
        return ModelReply([{'type': 'text', 'text': json.dumps({'jobs': [
            {'url': 'https://employer.example/jobs/1', 'title': 'AI Engineer', 'company': 'Acme', 'description': 'Build APIs'},
            {'url': 'https://invented.example/x', 'title': 'Invented', 'company': 'X', 'description': 'Unsupported'}]})}])


def test_basic_request_has_no_generated_answer_or_resume_and_bounded_results():
    def request(req):
        payload = json.loads(req.content)
        assert payload['search_depth'] == 'basic' and payload['auto_parameters'] is False
        assert payload['include_answer'] is False and payload['include_raw_content'] is False
        assert payload['max_results'] == 10 and payload['include_domains'] == ['employer.example']
        assert req.headers['Authorization'] == 'Bearer test-tavily'
        assert 'resume' not in payload
        return httpx.Response(200, json=response())
    result = tavily_search.search('AI roles', ['employer.example'], api_key='test-tavily', transport=httpx.MockTransport(request))
    assert len(result['results']) == 1


def test_keyless_is_explicit_and_auth_errors_do_not_leak():
    with pytest.raises(ValueError, match='API key'):
        tavily_search.search('AI', [])
    def request(req):
        assert 'Authorization' not in req.headers
        assert req.headers['X-Tavily-Access-Mode'] == 'keyless'
        return httpx.Response(401, text='secret-provider-error')
    with pytest.raises(ValueError, match='HTTP 401') as exc:
        tavily_search.search('AI', [], keyless=True, transport=httpx.MockTransport(request))
    assert 'secret-provider-error' not in str(exc.value)


def test_extraction_requires_observed_urls_and_search_spend_is_recorded(tmp_path, monkeypatch):
    monkeypatch.setattr(tavily_search, 'search', lambda *a, **k: response())
    store = Store(tmp_path)
    jobs, errors = tavily_search.web_jobs(Extractor(), 'AI', Preferences().model_dump(), store, 'one', 'run')
    assert len(jobs) == 1 and len(errors) == 1 and jobs[0]['source'] == 'tavily'
    assert jobs[0]['availability'] == 'indexed_unverified'
    assert store.usage('one') == {'actual': .008, 'held': 0}
    events = store.events('one', 'run')
    assert any(e['kind'] == 'search_usage' for e in events)
    assert 'test-tavily' not in json.dumps(events)


def test_caps_and_pause_stop_before_network(tmp_path, monkeypatch):
    monkeypatch.setattr(tavily_search, 'search', lambda *a, **k: pytest.fail('network must not run'))
    monkeypatch.setenv('CAREER_RUN_CAP_USD', '.001')
    with pytest.raises(BudgetStop):
        tavily_search.web_jobs(Extractor(), 'AI', {}, Store(tmp_path), 'one', 'run')
    monkeypatch.setenv('CAREER_ALLOW_LIVE', '0')
    with pytest.raises(BudgetStop):
        tavily_search.web_jobs(Extractor(), 'AI', {}, Store(tmp_path), 'one', 'run2')


def test_uncertain_search_failure_keeps_reservation(tmp_path, monkeypatch):
    def fail(*a, **k): raise ValueError('Tavily search could not complete')
    monkeypatch.setattr(tavily_search, 'search', fail)
    store = Store(tmp_path)
    with pytest.raises(ValueError):
        tavily_search.web_jobs(Extractor(), 'AI', {}, store, 'one', 'run')
    assert store.usage('one')['held'] == .008


def test_missing_tavily_key_blocks_default_provider(monkeypatch):
    monkeypatch.delenv('TAVILY_API_KEY')
    assert 'Tavily API key' in readiness()['missing']
    monkeypatch.setenv('CAREER_SEARCH_PROVIDER', 'anthropic')
    assert readiness()['ready']


def test_tavily_harness_flow(tmp_path, monkeypatch):
    from career_agent.harness import execute
    monkeypatch.setattr(tavily_search, 'search', lambda *a, **k: response())
    store = Store(tmp_path)
    store.put('one', 'document', 'resume', {'name': 'resume.txt', 'text': 'Built Python API integrations.'})
    from support import BatchProvider, read_test_pages
    store.enqueue('one', {'mode': 'anthropic', 'source': 'web', 'max_results': 1})
    execute(store, store.claim(), BatchProvider(), page_reader=read_test_pages)
    run = store.runs('one')[0]
    assert run['status'] == 'completed'
    assert run['jobs'][0]['source'] == 'tavily' and len(run['jobs']) == 1
    assert run['assessments'] == []


def test_haiku_large_prompt_uses_higher_token_tier(tmp_path, monkeypatch):
    import anthropic
    monkeypatch.setenv('CAREER_OPPORTUNITY_MODEL', 'claude-haiku-5-5')
    monkeypatch.setenv('CAREER_INPUT_USD_PER_MTOK', '.1')
    monkeypatch.setenv('CAREER_OUTPUT_USD_PER_MTOK', '.5')
    messages = SimpleNamespace(count_tokens=lambda **k: SimpleNamespace(input_tokens=100001),
        create=lambda **k: SimpleNamespace(usage=SimpleNamespace(input_tokens=100001, output_tokens=100), content=[], stop_reason='end_turn'))
    monkeypatch.setattr(anthropic, 'Anthropic', lambda **k: SimpleNamespace(messages=messages))
    result = AnthropicProvider(Store(tmp_path), 'one', 'run').generate([], [], 'test')
    assert result.cost == pytest.approx((100001*.5 + 100*2.5)/1_000_000)


def test_linkedin_request_uses_path_scope_and_date_hint():
    def request(req):
        payload = json.loads(req.content)
        assert payload['query'] == '"project manager" Chicago'
        assert payload['include_domains'] == ['linkedin.com/jobs/view']
        assert payload['time_range'] == 'month'
        assert payload['auto_parameters'] is False
        return httpx.Response(200, json={'results': [], 'usage': {'credits': 1}})
    tavily_search.search('"project manager" Chicago', ['linkedin.com'], posted_within_days=30,
                         api_key='test-tavily', transport=httpx.MockTransport(request))


def test_linkedin_screening_skips_closed_directory_offdomain_and_duplicate(tmp_path, monkeypatch):
    rows = [
        {'url': 'https://www.linkedin.com/jobs/view/implementation-at-acme-1234567890?tracking=a', 'title': 'Implementation at Acme', 'content': 'Remote implementation role in Chicago.'},
        {'url': 'https://uk.linkedin.com/jobs/view/1234567890', 'title': 'Duplicate', 'content': 'Same posting.'},
        {'url': 'https://www.linkedin.com/jobs/project-manager-jobs-chicago', 'title': 'Directory', 'content': '1000 jobs'},
        {'url': 'https://www.linkedin.com/jobs/view/closed-1234567891', 'title': 'Closed', 'content': 'No longer accepting applications'},
        {'url': 'https://linkedin.com.evil.example/jobs/view/1234567892', 'title': 'Off domain', 'content': 'Fake host'},
    ]
    monkeypatch.setattr(tavily_search, 'search', lambda *a, **k: {'query': 'implementation Chicago', 'results': rows, 'usage': {'credits': 1}})
    class Model:
        def generate(self, messages, tools, system, **kwargs):
            sources = json.loads(messages[0]['content'])['sources']
            assert len(sources) == 1 and sources[0]['url'] == rows[0]['url']
            return ModelReply([{'type': 'text', 'text': json.dumps({'jobs': [{'url': rows[0]['url'], 'title': 'Implementation', 'company': 'Acme', 'description': 'Remote implementation.'}]})}])
    store = Store(tmp_path)
    jobs, errors = tavily_search.web_jobs(Model(), '"implementation" Chicago', {'source_domains': ['linkedin.com']}, store, 'one', 'run')
    assert len(jobs) == 1 and errors == []
    assert jobs[0]['availability'] == 'indexed_unverified'
    event = next(e for e in store.events('one', 'run') if e['kind'] == 'search_screening')['payload']
    assert event['submitted_query'] == '"implementation" Chicago'
    assert event['provider_query'] == 'implementation Chicago'
    assert event['returned_count'] == 5 and event['accepted_count'] == 1
    assert len(event['discarded']) == 4


def test_no_extraction_call_for_only_directories_or_closed_jobs(tmp_path, monkeypatch):
    monkeypatch.setattr(tavily_search, 'search', lambda *a, **k: {'results': [{'url': 'https://www.linkedin.com/jobs/view/role-1234567890', 'title': 'Role', 'content': 'This job was removed yesterday'}]})
    class Model:
        def generate(self, *args, **kwargs):
            pytest.fail('No model extraction needed when all results are rejected')
    assert tavily_search.web_jobs(Model(), 'AI', {'source_domains': ['linkedin.com']}, Store(tmp_path), 'one', 'run') == ([], [])


def test_linkedin_identity_is_stable_across_locale_slug_and_tracking():
    from career_agent.search_policy import posting_identity
    assert posting_identity('https://www.linkedin.com/jobs/view/title-at-company-1234567890?trk=a') == posting_identity('https://uk.linkedin.com/jobs/view/1234567890/')
    assert posting_identity('https://linkedin.com/jobs/search?keywords=AI') is None


def test_repeated_query_reuses_results_without_paid_search(tmp_path):
    from career_agent.harness import execute
    count = 0
    def loader(query, prefs):
        nonlocal count
        count += 1
        return [], []
    class Model:
        name = 'test'
        def respond(self, messages, *args):
            step = sum(m['role'] == 'assistant' for m in messages)
            if step < 2:
                return ModelReply([{'type': 'tool_use', 'id': f'search-{step}', 'name': 'search_jobs', 'input': {'query': 'AI Chicago' if step == 0 else 'ai  chicago'}}])
            return ModelReply([{'type': 'tool_use', 'id': 'finish', 'name': 'submit_jobs', 'input': {'jobs': [], 'summary': 'No jobs'}}])
    store = Store(tmp_path)
    rid = store.enqueue('one', {'mode': 'anthropic', 'source': 'web'})
    execute(store, store.claim(), Model(), loader)
    assert count == 1
    assert store.runs('one')[0]['status'] == 'partial'
    assert store.runs('one')[0]['stop_reason'] == 'no_progress'
    assert any(e['kind'] == 'search_reused' for e in store.events('one', rid))


@pytest.mark.parametrize('operation', ['search_timeout', 'search_usage', 'extract_timeout'])
def test_uncertain_discovery_source_charge_pauses_shared_experiment(tmp_path, monkeypatch, operation):
    store = Store(tmp_path); store.start_experiment_budget(1)
    def fail(*args, **kwargs): raise TimeoutError('Unknown provider outcome')
    if operation == 'search_timeout': monkeypatch.setattr(tavily_search, 'search', fail)
    if operation == 'search_usage': monkeypatch.setattr(tavily_search, 'search', lambda *a, **k: {**response(), 'usage': {'credits': float('nan')}})
    if operation == 'extract_timeout': monkeypatch.setattr(tavily_search, 'extract', fail)
    with pytest.raises(BudgetStop):
        if operation.startswith('search'):
            tavily_search.search_leads(object(), 'PM', {}, store, 'one', 'run')
        else:
            tavily_search.read_postings(object(), [{'id': 'one', 'url': 'https://employer.example/jobs/1'}], store, 'one', 'run')
    budget = store.experiment_budget()
    assert budget['status'] == 'paused' and budget['reserved_usd'] == .008
    with pytest.raises(ValueError, match='paused'):
        store.reserve('another-agent', 'another-run', .01, 2, 1)


@pytest.mark.parametrize('must_have,days', [([], None), (['posted_within_days'], 7), (None, 7)])
def test_native_date_filter_does_not_turn_preference_into_requirement(tmp_path, monkeypatch, must_have, days):
    calls = []
    def search(*args, **kwargs):
        calls.append(kwargs['posted_within_days'])
        return response()
    monkeypatch.setattr(tavily_search, 'search', search)
    prefs = Preferences(posted_within_days=7, must_have=must_have).model_dump()
    tavily_search.search_leads(None, 'Project manager', prefs, Store(tmp_path), 'one', 'run')
    assert calls == [days]
