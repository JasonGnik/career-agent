"""Shared experiment allowance: no network or provider charges."""
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace as NS
import pytest
from career_agent.store import Store
from career_agent.providers import AnthropicProvider, BudgetStop
from test_tracing import configure, response


def test_allowance_is_incremental_persistent_and_never_renews(tmp_path):
    store = Store(tmp_path)
    old = store.reserve('one', 'old', .5, 5, 1)
    store.settle('one', old, .2)
    budget = store.start_experiment_budget(1)
    assert budget['baseline_usd'] == .2 and budget['remaining_usd'] == 1
    current = store.reserve('two', 'new', .4, 5, 1)
    store.settle('two', current, .3)
    restarted = Store(tmp_path)
    same = restarted.start_experiment_budget(1)
    assert same['created_at'] == budget['created_at']
    assert same['actual_usd'] == .3 and same['remaining_usd'] == .7
    with pytest.raises(ValueError, match='cannot reset'):
        restarted.start_experiment_budget(2)
    restarted.pause_experiment_budget('Milestone finished')
    assert restarted.start_experiment_budget(1)['status'] == 'paused'
    with pytest.raises(ValueError, match='paused'):
        store.reserve('three', 'another', .01, 5, 1)


def test_uncertain_previous_charges_cannot_be_hidden_in_baseline(tmp_path):
    store = Store(tmp_path)
    store.reserve('one', 'old', .1, 5, 1)
    with pytest.raises(ValueError, match='unsettled'):
        store.start_experiment_budget(1)
    assert store.experiment_budget() is None


def test_concurrent_agents_share_one_dollar_including_uncertain_calls(tmp_path):
    store = Store(tmp_path)
    store.start_experiment_budget(1)
    def attempt(i):
        try:
            return store.reserve(f'candidate-{i}', f'run-{i}', .3, 5, 1)
        except ValueError:
            return None
    with ThreadPoolExecutor(max_workers=6) as pool:
        ids = list(pool.map(attempt, range(6)))
    assert sum(i is not None for i in ids) == 3
    budget = store.experiment_budget()
    assert budget['reserved_usd'] == pytest.approx(.9)
    assert budget['unsettled_calls'] == 3
    assert budget['actual_usd'] == 0
    with pytest.raises(ValueError, match='experiment'):
        store.reserve('new', 'retry', .11, 5, 1)


@pytest.mark.parametrize('bad', [float('nan'), float('inf'), -1, 0, True, '1'])
def test_invalid_money_cannot_bypass_reservation(tmp_path, bad):
    store = Store(tmp_path)
    with pytest.raises(ValueError): store.start_experiment_budget(bad)
    with pytest.raises(ValueError): store.reserve('one', 'run', bad, 5, 1)
    with pytest.raises(ValueError): store.reserve('one', 'run', .1, bad, 1)
    with pytest.raises(ValueError): store.reserve('one', 'run', .1, 5, bad)
    assert store.usage('one') == {'actual': 0, 'held': 0}


def test_settlement_is_scoped_immutable_and_bad_usage_retains_reservation(tmp_path):
    store = Store(tmp_path)
    store.start_experiment_budget(1)
    charge = store.reserve('one', 'run', .2, 5, 1)
    for bad in [float('nan'), float('inf'), -1, True, '0']:
        with pytest.raises(ValueError): store.settle('one', charge, bad)
    with pytest.raises(ValueError, match='not found'): store.settle('other', charge, 0)
    assert store.experiment_budget()['reserved_usd'] == .2
    store.settle('one', charge, .1)
    store.settle('one', charge, .1)
    with pytest.raises(ValueError, match='rewritten'): store.settle('one', charge, 0)
    assert store.experiment_budget()['actual_usd'] == .1


def test_under_reserved_charge_pauses_every_agent(tmp_path):
    store = Store(tmp_path)
    store.start_experiment_budget(1)
    charge = store.reserve('one', 'run', .1, 5, 1)
    store.settle('one', charge, .11)
    assert store.experiment_budget()['status'] == 'paused'
    assert store.experiment_budget()['actual_usd'] == .11
    with pytest.raises(ValueError, match='paused'):
        Store(tmp_path).reserve('other', 'run2', .01, 5, 1)


def configured_provider(tmp_path, monkeypatch, count=100, result=None):
    configure(monkeypatch, tmp_path)
    monkeypatch.setenv('CAREER_OPPORTUNITY_MODEL', 'claude-haiku-5-5')
    monkeypatch.setenv('CAREER_INPUT_USD_PER_MTOK', '.1')
    monkeypatch.setenv('CAREER_OUTPUT_USD_PER_MTOK', '.5')
    calls = []
    def create(**kw):
        calls.append(kw)
        if isinstance(result, Exception): raise result
        return result or response([{'type': 'text', 'text': 'Done'}])
    monkeypatch.setattr('anthropic.Anthropic', lambda **kw: NS(messages=NS(count_tokens=lambda **k:NS(input_tokens=count), create=create)))
    store = Store(tmp_path)
    store.start_experiment_budget(1)
    return store, AnthropicProvider(store, 'one', 'run'), calls


def test_max_output_and_near_threshold_tier_are_reserved(tmp_path, monkeypatch):
    result = NS(content=[], usage=NS(input_tokens=99000, output_tokens=10), stop_reason='end_turn')
    store, model, calls = configured_provider(tmp_path, monkeypatch, count=99000, result=result)
    reply = model.generate([], [], 'test', output_limit=4000)
    start = next(e['payload'] for e in store.events('one', 'run') if e['kind'] == 'request_started')
    assert start['reserved_input_tokens'] > 100000
    assert start['input_usd_per_mtok'] == .5 and start['output_usd_per_mtok'] == 2.5
    assert start['reserved_usd'] >= (99000 * .5 + 4000 * 2.5) / 1_000_000
    assert calls[0]['max_tokens'] == 4000
    assert reply.cost == pytest.approx((99000*.1 + 10*.5)/1_000_000)


def test_experiment_prevents_unknown_model_and_server_side_tools(tmp_path, monkeypatch):
    store, model, calls = configured_provider(tmp_path, monkeypatch)
    with pytest.raises(BudgetStop, match='Server-side'):
        model.generate([], [], 'test', search_uses=1)
    with pytest.raises(BudgetStop, match='Server-side'):
        model.generate([], [{'type':'web_search_20250305', 'name':'web_search'}], 'test')
    model.model = 'unverified-model'
    with pytest.raises(BudgetStop, match='pricing'):
        model.generate([], [], 'test')
    assert not calls and store.experiment_budget()['committed_usd'] == 0


def test_provider_checks_shared_allowance_before_generation(tmp_path, monkeypatch):
    store, model, calls = configured_provider(tmp_path, monkeypatch)
    charge = store.reserve('other', 'other', .9999, 2, 1)
    store.settle('other', charge, .9999)
    with pytest.raises(BudgetStop, match='experiment'):
        model.generate([], [], 'test', output_limit=4000)
    assert not calls


def test_uncertain_provider_generation_pauses_experiment(tmp_path, monkeypatch):
    store, model, calls = configured_provider(tmp_path, monkeypatch, result=TimeoutError())
    with pytest.raises(RuntimeError): model.generate([], [], 'test')
    assert len(calls) == 1
    budget = store.experiment_budget()
    assert budget['status'] == 'paused' and budget['unsettled_calls'] == 1
    assert budget['reserved_usd'] > 0
    with pytest.raises(BudgetStop, match='paused'): model.generate([], [], 'test')
    assert len(calls) == 1


def test_application_answers_use_bounded_structured_response(tmp_path, monkeypatch):
    store, provider, calls = configured_provider(tmp_path, monkeypatch)
    provider.generate([], [{'name':'assess_answers','input_schema':{'type':'object'}}], 'test', stage='application_answer_judgment', output_limit=4000)
    assert calls[0]['thinking']=={'type':'disabled'}
    assert calls[0]['tool_choice']['name']=='assess_answers'
    assert calls[0]['max_tokens']==4000


def test_new_authorization_keeps_old_uncertainty_and_enforces_cap(tmp_path):
    store = Store(tmp_path)
    store.start_experiment_budget(1)
    old = store.reserve('candidate', 'old', .1, 10, 10)
    store.pause_experiment_budget('Previous test finished')
    store.authorize_milestone('new-batch', 3, 'User requested new batch')
    budget = store.experiment_budget()
    assert budget['status'] == 'active'
    assert budget['reserved_usd'] == pytest.approx(.1)
    assert budget['remaining_usd'] == pytest.approx(2.9)
    store.reserve('candidate', 'new', 2.9, 10, 10)
    with pytest.raises(ValueError, match='cap'):
        store.reserve('candidate', 'extra', .01, 10, 10)
    assert store.run_cost('candidate', 'old')['unsettled_calls'] == 1
