"""No network: verify the same provider/harness paths used by live runs."""
import json
from types import SimpleNamespace as NS
import pytest
from fastapi.testclient import TestClient
from career_agent.api import create_app
from career_agent.config import KEYS
from career_agent.finder.model import JUDGE_TOOL, REWRITE_TOOL, Judgment, Titles, judge, rewrite
from career_agent.harness import execute
from career_agent.providers import AnthropicProvider, BudgetStop
from career_agent.store import Store


def configure(monkeypatch, root):
    monkeypatch.setattr('career_agent.config.ROOT', root)
    for key in KEYS:
        monkeypatch.setenv(key, '')
    for key, value in {'ANTHROPIC_API_KEY': 'test-anthropic',
        'CAREER_OPPORTUNITY_MODEL': 'test-model', 'CAREER_ALLOW_LIVE': '1',
        'CAREER_RUN_CAP_USD': '1', 'CAREER_TOTAL_CAP_USD': '2',
        'CAREER_INPUT_USD_PER_MTOK': '1', 'CAREER_OUTPUT_USD_PER_MTOK': '2', 'CAREER_DATA_DIR': str(root)}.items():
        monkeypatch.setenv(key, value)


def response(blocks, cache=0):
    return NS(
        id='test-response', _request_id='test-request', stop_reason='tool_use' if any(b['type'] == 'tool_use' for b in blocks) else 'end_turn',
        usage=NS(input_tokens=100, output_tokens=20, cache_read_input_tokens=cache),
        content=[NS(model_dump=lambda b=b, **kwargs: b) for b in blocks])


def test_finder_judge_trace_keeps_cost_and_ids_without_copying_posting_text(tmp_path, monkeypatch):
    configure(monkeypatch, tmp_path)
    posting = 'Synthetic full posting, including duties and employer requirements.'
    def create(**args):
        assert args['messages'][0]['content'] == posting
        return response([{'type': 'text', 'text': posting}])  # Malformed model reply repeats its input.
    monkeypatch.setattr('anthropic.Anthropic', lambda **kw: NS(messages=NS(
        count_tokens=lambda **kw: NS(input_tokens=100), create=create)))
    store = Store(tmp_path)
    model = AnthropicProvider(store, 'one', 'finder')
    tool = {'name': JUDGE_TOOL, 'description': 'Submit verdict', 'input_schema': Judgment.model_json_schema()}
    reply = model.generate([{'role': 'user', 'content': posting}], [tool], 'Judge',
                           stage='finder_judge/freehire_search')
    assert reply.blocks[0]['text'] == posting and reply.cost > 0
    events = store.events('one', 'finder')
    assert posting not in json.dumps(events)
    assert {'model_request', 'model_response', 'usage'} <= {e['kind'] for e in events
        if e['payload'].get('call_id') == reply.call_id}


def traced_run(store, monkeypatch):
    configure(monkeypatch, store.app_path.parent)
    scope = 'local-candidate'
    store.put(scope, 'document', 'resume', {'name': 'Test resume.txt', 'text': 'Built Python API integrations. Synthetic test candidate.'})
    url = 'https://job-boards.greenhouse.io/acme/jobs/1'
    posting = {'url': url, 'title': 'AI Implementation Specialist', 'company': 'Acme', 'source': 'greenhouse',
               'description': 'Build Python APIs at Acme. Requirements and responsibilities include customer implementation projects, project planning and working with stakeholders to deliver successful outcomes.'}
    monkeypatch.setattr('career_agent.employer_boards.read_board', lambda *a, **k: ([posting], []))
    turns = 0
    def create(**args):
        nonlocal turns
        if args['tools'][0]['name'] == 'web_search':
            reply = response([{'type': 'web_search_tool_result', 'content': [
                {'type': 'web_search_result', 'url': url, 'title': posting['title']}]},
                {'type': 'text', 'text': json.dumps({'jobs': [{k: v for k, v in posting.items() if k != 'source'}]})}])
            reply.usage.server_tool_use = {'web_search_requests': 1}
            return reply
        turns += 1
        if turns == 1:
            return response([{'type': 'text', 'text': 'I will search for matching implementation roles.'}, {'type': 'tool_use', 'id': 'search-1', 'name': 'search_jobs', 'input': {'query': 'AI implementation Chicago remote'}}])
        from support import discovery_item
        lead = json.loads(args['messages'][2]['content'][0]['content'])['leads'][0]
        if turns == 2:
            return response([{'type': 'tool_use', 'id': 'read-1', 'name': 'read_postings', 'input': {'source_ids': [lead['id']]}}])
        return response([{'type': 'tool_use', 'id': 'finish-1', 'name': 'submit_jobs', 'input': {'jobs': [discovery_item(lead)], 'summary': 'One matching job'}}])
    monkeypatch.setattr('anthropic.Anthropic', lambda **kwargs: NS(messages=NS(count_tokens=lambda **kw: NS(input_tokens=100), create=create)))
    run_id = store.enqueue(scope, {'mode': 'anthropic', 'source': 'web', 'max_results': 1})
    execute(store, store.claim())
    return run_id


def test_full_trace_correlates_nested_calls_and_ledger(tmp_path, monkeypatch):
    store = Store(tmp_path)
    run_id = traced_run(store, monkeypatch)
    events = store.events('local-candidate', run_id)
    assert store.runs('local-candidate')[0]['status'] == 'completed'
    model_calls = [e['payload'] for e in events if e['kind'] == 'model_request']
    assert [c['stage'] for c in model_calls] == ['reasoning', 'web_search', 'reasoning', 'reasoning']
    assert not any(c['stage'] == 'job_extraction' for c in model_calls)
    assert model_calls[0]['system'] and model_calls[0]['messages'] and model_calls[0]['tools']
    responses = [e['payload'] for e in events if e['kind'] == 'model_response']
    assert {e['call_id'] for e in responses} == {e['call_id'] for e in model_calls}
    search = next(e['payload'] for e in events if e['kind'] == 'usage' and e['payload']['stage'] == 'web_search')
    assert search['parent_tool_call_id'] == 'search-1'
    tools = [e['payload'] for e in events if e['kind'] == 'tool_result']
    assert tools[0]['tool_call_id'] == 'search-1' and tools[0]['parent_call_id'] == model_calls[0]['call_id']
    assert tools[0]['result']['leads'] and tools[0]['latency_ms'] >= 0
    cost = store.run_cost('local-candidate', run_id)
    assert cost['estimated_usd'] == pytest.approx(.01 + 4 * .00014)
    assert cost['unsettled_calls'] == 0
    assert cost['estimated_usd'] == pytest.approx(sum(e['payload']['estimated_usd'] for e in events if e['kind'] == 'usage'))
    assert events[-1]['kind'] == 'run_finished'
    client = TestClient(create_app(tmp_path))
    exported = client.get(f'/runs/{run_id}/trace')
    assert exported.status_code == 200 and 'attachment;' in exported.headers['content-disposition']
    assert exported.json()['events'] == events
    assert 'documents' not in exported.json()['run']['snapshot']
    assert 'Synthetic test candidate' not in exported.text
    assert client.get('/state').json()['runs'][0]['cost'] == cost
    assert client.get('/runs/unknown/trace').status_code == 404
    assert store.run_cost('other-candidate', run_id)['charges'] == []
    assert 'test-anthropic' not in exported.text


@pytest.mark.parametrize('phase', ['count', 'generation', 'invalid_cache', 'budget'])
def test_failures_never_look_like_free_success(tmp_path, monkeypatch, phase):
    configure(monkeypatch, tmp_path)
    def count(**kwargs):
        if phase == 'count':
            raise ValueError('private-provider-body')
        return NS(input_tokens=100)
    def create(**kwargs):
        if phase == 'budget':
            pytest.fail('Budget must stop before generation')
        if phase == 'generation':
            raise TimeoutError('private-provider-body')
        return response([{'type': 'text', 'text': 'Visible output'}], cache=-1)
    monkeypatch.setattr('anthropic.Anthropic', lambda **kw: NS(messages=NS(count_tokens=count, create=create)))
    if phase == 'budget':
        monkeypatch.setenv('CAREER_RUN_CAP_USD', '.00001')
    store = Store(tmp_path)
    with pytest.raises((RuntimeError, BudgetStop)):
        AnthropicProvider(store, 'one', 'run').generate([], [], 'test')
    cost = store.run_cost('one', 'run')
    assert cost['estimated_usd'] == 0
    assert cost['unsettled_calls'] == (1 if phase in ('generation', 'invalid_cache') else 0)
    events = store.events('one', 'run')
    assert events[-1]['kind'] in ('request_error', 'request_blocked')
    assert 'private-provider-body' not in json.dumps(events)
    assert not any(e['kind'] == 'usage' for e in events)


def test_trace_redacts_credentials_and_hidden_reasoning(tmp_path):
    store = Store(tmp_path)
    store.event('one', 'run', 'model_response', {'api_key': 'secret-value', 'nested': {'Authorization': 'private'},
        'serialized': json.dumps({'api_key': 'nested-secret'}),
        'blocks': [{'type': 'thinking', 'thinking': 'hidden-reasoning'}, {'type': 'text', 'text': 'Bearer raw-secret sk-ant-fake-key demo-test-fake-key'}]})
    text = json.dumps(store.events('one', 'run'))
    for secret in ['secret-value', 'nested-secret', 'private', 'hidden-reasoning', 'raw-secret', 'sk-ant-fake-key', 'demo-test-fake-key']:
        assert secret not in text
    assert '[redacted]' in text


def test_fatal_tool_errors_keep_arguments(tmp_path):
    from career_agent.providers import ModelReply
    store = Store(tmp_path)
    class Model:
        name = 'test'
        def respond(self, *args):
            return ModelReply([{'type': 'tool_use', 'id': 'search-error', 'name': 'search_jobs', 'input': {'query': 'AI'}}])
    def fail(*args):
        raise OSError('private-provider-body')
    run_id = store.enqueue('one', {'mode': 'anthropic', 'source': 'web'})
    execute(store, store.claim(), Model(), fail)
    events = store.events('one', run_id)
    error = next(e['payload'] for e in events if e['kind'] == 'tool_error')
    assert error['arguments'] == {'query': 'AI'} and error['terminal'] is True
    assert error['tool_call_id'] == 'search-error'
    assert 'private-provider-body' not in json.dumps(events)


def test_transient_timeout_retries_once_and_keeps_first_reservation(tmp_path, monkeypatch):
    configure(monkeypatch, tmp_path)
    monkeypatch.setattr('career_agent.providers.time.sleep', lambda s: None)
    class APITimeoutError(Exception):
        pass
    calls = []
    def create(**kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise APITimeoutError('private-provider-body')
        return response([{'type': 'text', 'text': 'ok'}])
    monkeypatch.setattr('anthropic.Anthropic', lambda **kw: NS(messages=NS(count_tokens=lambda **k: NS(input_tokens=100), create=create)))
    store = Store(tmp_path)
    AnthropicProvider(store, 'one', 'run').generate([], [], 'test')
    assert len(calls) == 2
    cost = store.run_cost('one', 'run')
    assert cost['unsettled_calls'] == 1
    kinds = [e['kind'] for e in store.events('one', 'run')]
    assert kinds.count('request_error') == 1 and 'model_response' in kinds


@pytest.mark.parametrize('rewrite_as_text', [True, False])
def test_finder_forces_one_schema_tool_and_preserves_completed_verdict(tmp_path, monkeypatch, rewrite_as_text):
    from career_agent.finder.criteria import Criteria, JobRecord
    configure(monkeypatch, tmp_path)
    tools_called = []
    titles = [f'Field Engineer {i}' for i in range(10)]
    posting = 'Synthetic private posting body for the verifier.'
    verdict = {'scores': dict(technical=75, experience=55, behavioral=65, career=85),
               'strengths': ['Implementation experience.'], 'gaps': ['Unclear domain expertise.'], 'summary': 'Implement solutions.',
               'brief': 'Build reports.', 'required_skills': [], 'preferred_skills': [],
               'criteria_checks': [{'criterion': 'Role match', 'met': True, 'note': 'Relevant duties.'}],
               'employment_type': None, 'salary': None}
    def create(**args):
        tool, = args['tools']
        name = tool['name']
        tools_called.append(name)
        assert args['thinking'] == {'type': 'disabled'}
        assert args['tool_choice'] == {'type': 'tool', 'name': name, 'disable_parallel_tool_use': True}
        assert tool['input_schema'] == (Titles if name == REWRITE_TOOL else Judgment).model_json_schema()
        value = {'titles': titles} if name == REWRITE_TOOL else verdict
        if name == JUDGE_TOOL:
            assert 1200 <= args['max_tokens'] <= 4000
        if name == REWRITE_TOOL and rewrite_as_text:
            return response([{'type': 'thinking'}, {'type': 'text', 'text': json.dumps(value)}])
        return response([{'type': 'thinking'}, {'type': 'tool_use', 'name': name, 'input': value}])
    monkeypatch.setattr('anthropic.Anthropic', lambda **kw: NS(messages=NS(
        count_tokens=lambda **kw: NS(input_tokens=100), create=create)))
    store = Store(tmp_path)
    provider = AnthropicProvider(store, 'one', 'finder', model='claude-haiku-5-5')
    criteria = Criteria(seed_titles=['Engineer'], target_roles=['Engineer'], enabled_routes=['freehire_search'])
    job = JobRecord('Example', 'Field Engineer', 'Chicago', 'https://job-boards.greenhouse.io/example/jobs/10', None,
                    posting, 'freehire_search', 'example')
    assert rewrite(provider, criteria).value.titles == titles
    reply = judge(provider, job, criteria, [])
    assert reply.value.model_dump(exclude_unset=True) == verdict
    assert tools_called == [REWRITE_TOOL, JUDGE_TOOL]
    events = store.events('one', 'finder')
    traced = next(e['payload'] for e in events if e['kind'] == 'model_response' and e['payload']['call_id'] == reply.call_id)
    assert traced['judgment'] == {**verdict, 'startup_evidence': None} and traced['stop_reason'] == 'tool_use'
    assert posting not in json.dumps(events)


def test_incomplete_judge_tool_keeps_partial_verdict_without_echoed_input():
    from career_agent.finder.model import judge_response_trace
    tool = {'type': 'tool_use', 'name': JUDGE_TOOL, 'input': {'scores': {'technical': 68},
            'description': 'Synthetic private posting body.'}}
    trace = judge_response_trace([{'type': 'thinking'}, tool])
    assert trace['partial_judgment'] == {'scores': {'technical': 68}}
    assert trace['validation_error'] and 'private posting' not in json.dumps(trace)
