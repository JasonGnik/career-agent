import pytest
from career_agent.store import Store
from career_agent.research import retrieve
from career_agent.consolidation import record_confirmed_answers, record_run_memory, consolidate, retrieve_consolidated

@pytest.mark.parametrize('size', [51, 500])
def test_recall_before_limit_and_scopes(tmp_path, size):
    store = Store(tmp_path)
    store.episode('u', 'old', 'Rare Zephyr lesson', {}, agent='writing')
    for i in range(size): store.episode('u', str(i), 'Routine report', {}, agent='writing')
    store.episode('other', 'private', 'Zephyr other candidate', {}, agent='writing')
    store.episode('u', 'company', 'Zephyr employer', {}, agent='company')
    assert [r['id'] for r in retrieve(store, 'u', 'writing', 'Zephyr')['episodes']] == ['old']
    assert store.search_episodes('u', 'applying', 'Zephyr') == []
    assert store.search_episodes('missing', 'writing', 'Zephyr') == []

def test_eligibility_before_limit(tmp_path):
    store = Store(tmp_path)
    store.episode('u', 'valid', 'Zephyr useful', {})
    for i in range(10): store.episode('u', str(i), 'Zephyr fixture', {'source': 'fixtures'})
    assert store.search_episodes('u', query='Zephyr', limit=1, predicate=lambda e: e['details'].get('source') != 'fixtures')[0]['id'] == 'valid'

def test_explicit_procedure_gate_every_agent(tmp_path):
    store = Store(tmp_path)
    for agent in ('opportunity', 'company', 'recruiter', 'writing', 'applying'):
        for status in (None, 'proposed', 'active'):
            store.put('u', 'procedure', agent + str(status), {'agent': agent, 'text': 'Zephyr lesson', **({'status': status} if status else {})})
        assert len(store.active_procedures('u', agent)) == 1
        assert len(store.snapshot('u', agent)['procedures']) == 1
        assert len(retrieve(store, 'u', agent, 'Zephyr')['procedures']) == 1

def confirm(store, id, answer):
    store.put('u', 'journey_answers', id, {'origin': 'user_confirmation', 'journey_id': 'j', 'answers': {'Years of Python?': answer}})
    return record_confirmed_answers(store, 'u', id)

def test_corrections_replay_and_provenance(tmp_path):
    store = Store(tmp_path)
    assert confirm(store, 'first', '2')['processed'] == 1
    assert confirm(store, 'corrected', '3')['processed'] == 1
    assert record_confirmed_answers(store, 'u', 'first')['processed'] == 0
    rows = retrieve_consolidated(store, 'u', 'applying', 'Python')
    assert len(rows) == 1 and rows[0]['answer'] == '3'
    assert rows[0]['source_id'] == 'corrected' and rows[0]['supersedes_source_id'] == 'first'
    assert not retrieve_consolidated(store, 'u', 'writing', 'Python')
    assert not retrieve_consolidated(store, 'other', 'applying', 'Python')
    assert not store.all('u', 'fact')

def test_generated_and_employer_sources_cannot_become_answers(tmp_path):
    store = Store(tmp_path)
    for origin in ('employer', 'model', 'generated_document'):
        store.put('u', 'journey_answers', origin, {'origin': origin, 'answers': {'Python years': '10'}})
        with pytest.raises(ValueError): record_confirmed_answers(store, 'u', origin)
    store.episode('u', 'run', 'Candidate has 10 years Python (generated claim)', {'document_text': '10 years'}, agent='writing')
    record_run_memory(store, 'u', 'writing', 'run')
    assert record_run_memory(store, 'u', 'writing', 'run')['processed'] == 0
    row = retrieve_consolidated(store, 'u', 'writing', 'Python')[0]
    assert row['candidate_fact'] is False and row['origin'] == 'run_observation'
    assert not store.all('u', 'fact') and not store.all('u', 'agent_fact') and not store.all('u', 'procedure')
    with pytest.raises(ValueError): record_run_memory(store, 'other', 'writing', 'run')
    with pytest.raises(ValueError): record_run_memory(store, 'u', 'applying', 'run')

def test_crash_is_atomic_and_batch_is_bounded(tmp_path):
    store = Store(tmp_path)
    for i in range(25):
        store.event('u', str(i), 'memory_source', {'agent': 'writing', 'source_id': str(i), 'source_kind': 'episode', 'origin': 'run_observation', 'summary': 'Zephyr report', 'details': {}})
    def crash(): raise RuntimeError('simulated interruption')
    with pytest.raises(RuntimeError): consolidate(store, 'u', 'writing', before_checkpoint=crash)
    assert not store.all('u', 'consolidated_memory') and not store.all('u', 'memory_checkpoint')
    assert consolidate(store, 'u', 'writing')['processed'] == 20
    assert consolidate(store, 'u', 'writing')['processed'] == 5
    assert consolidate(store, 'u', 'writing')['processed'] == 0
    assert len(store.all('u', 'consolidated_memory')) == 25

class Distiller:
    model = 'offline-small-model'
    def __init__(self, build): self.build, self.calls = build, 0
    def generate(self, messages, tools, system, **kwargs):
        import json
        from types import SimpleNamespace
        self.calls += 1
        assert kwargs['output_limit'] == 1800
        return SimpleNamespace(call_id='offline-call', blocks=[{'type': 'tool_use', 'name': 'distill_memory', 'input': self.build(json.loads(messages[0]['content'])['sources'])}])


def selected_answer(sources):
    source = next(s for s in sources if s['source_kind'] == 'journey_answers')
    question, quote = next(iter(source['answers'].items()))
    return {'facts': [{'source_event_id': source['event_id'], 'question': question, 'quote': quote}], 'procedures': []}


def test_optional_model_selection_and_correction(tmp_path):
    from career_agent.consolidation import distill_pending
    store = Store(tmp_path); confirm(store, 'first', 'About 2 years; uncertain')
    provider = Distiller(selected_answer)
    with pytest.raises(ValueError): distill_pending(store, 'u', 'applying', provider)
    assert provider.calls == 0
    result = distill_pending(store, 'u', 'applying', provider, allow_model=True)
    assert result['facts'] == 1
    fact = store.all('u', 'fact')[0]
    assert fact['excerpt'] == 'About 2 years; uncertain' and fact['origin'] == 'user_confirmation'
    assert fact['agent'] == 'candidate' and fact['source_id'] == 'first'
    assert distill_pending(store, 'u', 'applying', provider, allow_model=True)['processed'] == 0
    assert provider.calls == 1
    confirm(store, 'corrected', 'Actually 1 year')
    assert not store.all('u', 'fact')
    distill_pending(store, 'u', 'applying', provider, allow_model=True)
    assert store.all('u', 'fact')[0]['supersedes_source_id'] == 'first'


def test_distillation_rejects_generated_candidate_facts(tmp_path):
    from career_agent.consolidation import distill_pending
    store = Store(tmp_path)
    store.episode('u', 'run', 'Candidate has ten years of Python experience', {}, agent='writing')
    record_run_memory(store, 'u', 'writing', 'run')
    provider = Distiller(lambda s: {'facts': [{'source_event_id': s[0]['event_id'], 'question': 'Python?', 'quote': 'ten years'}], 'procedures': []})
    with pytest.raises(ValueError): distill_pending(store, 'u', 'writing', provider, allow_model=True)
    assert not store.all('u', 'fact') and not store.all('u', 'distillation_checkpoint')
    with pytest.raises(ValueError): distill_pending(store, 'u', 'writing', provider, allow_model=True)
    assert provider.calls == 1


def test_distilled_procedures_stay_proposed_and_crash_reuses_response(tmp_path):
    from career_agent.consolidation import distill_pending
    store = Store(tmp_path)
    summary = 'Upload tool failed because the browser control was stale.'
    store.episode('u', 'run', summary, {}, agent='applying')
    record_run_memory(store, 'u', 'applying', 'run')
    provider = Distiller(lambda s: {'facts': [], 'procedures': [{'source_event_id': s[0]['event_id'], 'quote': summary, 'text': 'Refresh browser controls before retrying a stale upload.'}]})
    def crash(): raise RuntimeError('crash before atomic checkpoint')
    with pytest.raises(RuntimeError): distill_pending(store, 'u', 'applying', provider, allow_model=True, before_checkpoint=crash)
    assert not store.all('u', 'procedure') and not store.all('u', 'distillation_checkpoint')
    distill_pending(store, 'u', 'applying', provider, allow_model=True)
    assert provider.calls == 1 and len(store.all('u', 'procedure')) == 1
    assert store.all('u', 'procedure')[0]['status'] == 'proposed'
    assert not store.active_procedures('u', 'applying')
    assert not retrieve(store, 'u', 'writing', 'upload')['procedures']


def test_episode_id_cannot_overwrite_another_agent(tmp_path):
    store = Store(tmp_path)
    store.episode('u', 'same', 'Writing memory', {}, agent='writing')
    with pytest.raises(ValueError): store.episode('u', 'same', 'Company contamination', {}, agent='company')
    assert store.search_episodes('u', 'writing', 'Writing')[0]['summary'] == 'Writing memory'


def test_distiller_cannot_drop_uncertainty_or_use_another_scope(tmp_path):
    from career_agent.consolidation import distill_pending
    store = Store(tmp_path); confirm(store, 'first', 'Possibly 2 years; uncertain')
    provider = Distiller(lambda s: {'facts': [{'source_event_id': s[0]['event_id'], 'question': 'Years of Python?', 'quote': '2 years'}], 'procedures': []})
    with pytest.raises(ValueError): distill_pending(store, 'u', 'applying', provider, allow_model=True)
    assert not store.all('u', 'fact')
    assert distill_pending(store, 'other', 'applying', provider, allow_model=True)['processed'] == 0
    assert distill_pending(store, 'u', 'writing', provider, allow_model=True)['processed'] == 0
    assert provider.calls == 1


def test_model_distillation_run_visible_with_configuration_and_cost(tmp_path):
    from career_agent.consolidation import execute_distillation
    store = Store(tmp_path); confirm(store, 'first', '2 years')
    def factory(store, scope, run_id, **kwargs):
        assert kwargs == {'search_required': False, 'model_key': 'CAREER_MEMORY_MODEL'}
        assert next(r for r in store.runs(scope) if r['id'] == run_id)['status'] == 'running'
        return Distiller(selected_answer)
    result = execute_distillation(store, 'u', 'applying', model='offline-small-model', provider_factory=factory)
    run = next(r for r in store.runs('u') if r['id'] == result['run_id'])
    assert run['status'] == 'completed' and run['result_type'] == 'memory_distillation'
    assert run['configuration']['model_key'] == 'CAREER_MEMORY_MODEL'
    assert run['cost']['estimated_usd'] == 0
    assert store.events('u', run['id'])[0]['kind'] == 'harness_configuration'
    assert not store.runs('other')


def test_model_distillation_records_provider_creation_failure(tmp_path):
    from career_agent.consolidation import execute_distillation
    store = Store(tmp_path)
    def factory(*args, **kwargs): raise RuntimeError('private error detail')
    with pytest.raises(RuntimeError): execute_distillation(store, 'u', 'writing', model='offline', provider_factory=factory)
    run = store.runs('u')[0]
    assert run['status'] == 'failed' and run['error_type'] == 'RuntimeError'
    assert run['cost']['estimated_usd'] == 0
    assert 'private error detail' not in str(run)
