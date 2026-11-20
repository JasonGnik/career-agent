"""Submission-boundary crash recovery without provider or browser traffic."""
import copy
import pytest

from career_agent import research
from career_agent.providers import BudgetStop
from career_agent.research_sources import checked_source, source_id
from career_agent.store import Store
from test_research import JOB, URL, TEXT, Model, row, finding


class ProcessCrash(BaseException):
    pass


def run_record(store, run_id):
    return next(run for run in store.runs('one') if run['id'] == run_id)


def crash_after_submission(tmp_path, monkeypatch, agent='company', invalid_sibling=False):
    store = Store(tmp_path)
    run_id = store.enqueue_research('one', JOB, [agent])[agent]
    findings = [finding()] if agent == 'company' else []
    if invalid_sibling:
        findings.append({'category': 'culture', 'claim': 'Unsupported workplace claim.',
                         'citations': [{'source_id': source_id(URL), 'quote': 'This quote is not on the source page.'}]})
    model = Model([
        ('search_sources', {'query': 'Acme Systems company'}),
        ('read_sources', {'source_ids': [source_id(URL)]}),
        ('submit_research', {'findings': findings, 'unknowns': ['No additional contact evidence found.']}),
    ])
    event = store.event
    def crash(scope, rid, kind, payload):
        if kind == 'research_report':
            raise ProcessCrash()
        return event(scope, rid, kind, payload)
    monkeypatch.setattr(store, 'event', crash)
    with pytest.raises(ProcessCrash):
        research.execute_research(store, store.claim(), model,
            source_loader=lambda *args: [row()],
            page_reader=lambda rows: [checked_source(r, r['content']) for r in rows])
    monkeypatch.setattr(store, 'event', event)
    assert model.calls == 3
    saved = run_record(store, run_id)
    assert saved['status'] == 'running' and saved['research_checkpoint']['report'] == saved['report']
    store.recover()
    return store, run_id, saved


def resume(store, run_id, provider=None):
    store.finish('one', run_id, 'queued', {})
    run = store.claim()
    assert run['id'] == run_id
    research.execute_research(store, run, provider=provider,
        source_loader=lambda *args: pytest.fail('Recovery must not search again'),
        page_reader=lambda *args: pytest.fail('Recovery must not fetch again'))
    return run_record(store, run_id)


@pytest.mark.parametrize('agent', ['company', 'recruiter'])
def test_terminal_submission_recovers_before_provider_setup(tmp_path, monkeypatch, agent):
    store, run_id, saved = crash_after_submission(tmp_path, monkeypatch, agent)
    monkeypatch.setattr(research, 'AnthropicProvider', lambda *a, **k: pytest.fail('No provider setup needed'))
    result = resume(store, run_id)
    assert result['status'] == 'completed'
    assert result['stop_reason'] == 'checkpoint_recovered'
    assert result['report'] == saved['report']
    assert result['research_checkpoint']['pages'] == saved['research_checkpoint']['pages']
    assert len([e for e in store.events('one', run_id) if e['kind'] == 'model_turn']) == 3
    assert store.run_cost('one', run_id)['estimated_usd'] == 0


def test_partial_submission_resumes_only_repair_and_keeps_accepted_items(tmp_path, monkeypatch):
    store, run_id, saved = crash_after_submission(tmp_path, monkeypatch, invalid_sibling=True)
    error = next(iter(saved['research_checkpoint']['pending_errors'].values()))
    replacement = {**finding(), 'repair_id': error['repair_id']}
    model = Model([('submit_research', {'findings': [replacement]})])
    result = resume(store, run_id, model)
    assert model.calls == 1
    assert 'submission_checkpoint' in model.contexts[0] and TEXT in model.contexts[0]
    assert result['status'] == 'completed'
    assert len(result['report']['findings']) == 1
    assert result['report']['findings'][0] == saved['report']['findings'][0]
    assert result['research_checkpoint']['submission_count'] == 2
    assert result['research_checkpoint']['searches'] == 1
    assert result['research_checkpoint']['reads'] == 1


@pytest.mark.parametrize('error', [BudgetStop('Paused accounting'), RuntimeError('Transport failure')])
def test_failed_repair_does_not_erase_saved_report_or_evidence(tmp_path, monkeypatch, error):
    store, run_id, saved = crash_after_submission(tmp_path, monkeypatch, invalid_sibling=True)
    result = resume(store, run_id, Model([error]))
    assert result['status'] in ('partial', 'failed')
    assert result['report'] == saved['report']
    assert result['research_checkpoint'] == saved['research_checkpoint']
    assert result['evaluation']['item_validation'] == 'partial'


def test_legacy_terminal_report_recovers_without_rebuying_it(tmp_path, monkeypatch):
    store, run_id, saved = crash_after_submission(tmp_path, monkeypatch)
    store.finish('one', run_id, 'interrupted', {'research_checkpoint': None})
    monkeypatch.setattr(research, 'AnthropicProvider', lambda *a, **k: pytest.fail('No provider setup needed'))
    result = resume(store, run_id)
    assert result['status'] == 'completed' and result['report'] == saved['report']


def test_checkpoint_for_another_job_cannot_complete_this_run(tmp_path, monkeypatch):
    store, run_id, saved = crash_after_submission(tmp_path, monkeypatch)
    wrong = copy.deepcopy(saved['research_checkpoint'])
    wrong['job']['id'] = 'different-job'
    store.finish('one', run_id, 'interrupted', {'research_checkpoint': wrong})
    model = Model([BudgetStop('Stop before any request')])
    result = resume(store, run_id, model)
    assert model.calls == 1
    assert result['status'] == 'partial'
    assert result['stop_reason'] == 'budget_or_accounting_limit'
    assert result['report'] == saved['report']


@pytest.mark.parametrize('saved_submission', [False, True])
def test_quality_block_after_queue_prevents_calls_and_checkpoint_completion(tmp_path, monkeypatch, saved_submission):
    if saved_submission:
        store, run_id, saved = crash_after_submission(tmp_path, monkeypatch)
        prior_report = saved['report']
    else:
        store = Store(tmp_path)
        run_id = store.enqueue_research('one', JOB, ['company'])['company']
        prior_report = None
    reason = 'Observed description belonged to another employer.'
    store.put('one', 'job', JOB['id'], {**JOB, 'review_status': 'blocked', 'review_reason': reason})
    monkeypatch.setattr(research, 'AnthropicProvider', lambda *a, **k: pytest.fail('Blocked job must not construct provider'))
    result = resume(store, run_id)
    assert result['status'] == 'partial' and result['stop_reason'] == 'source_quality_blocked'
    assert result['review_status'] == 'blocked' and result['review_reason'] == reason
    if prior_report:
        assert result['report'] == prior_report
    assert not any(e['kind'] == 'checkpoint_reused' for e in store.events('one', run_id))
    assert any(e['kind'] == 'source_quality_blocked' for e in store.events('one', run_id))
