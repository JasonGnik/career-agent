"""Regressions from the five-job run: compact output and isolated decision errors."""
import pytest
from test_discovery import lead, run_agent, ScriptedModel
from career_agent.harness import SUBMISSION_SCHEMA


def compact(row):
    return {'source_id': row['id'], 'reason': 'Relevant project delivery work.', 'evidence_quote': row['content'][:65]}


def test_compact_batch_reuses_source_without_copying_identity(tmp_path):
    rows = [lead(), lead('two')]
    model = ScriptedModel([('search_jobs', {'query': 'project manager'}),
        ('read_postings', {'source_ids': ['one', 'two']}), ('submit_jobs', {'jobs': [compact(r) for r in rows]})])
    _, run, events = run_agent(tmp_path, model, rows=rows)
    assert run['status'] == 'completed' and len(run['jobs']) == 2
    assert run['jobs'][0]['title'] == rows[0]['title'] and run['jobs'][0]['url'] == rows[0]['url']
    assert run['jobs'][0]['posting_evidence']['content_hash']
    assert len([e for e in events if e['kind'] == 'model_turn']) == 3
    assert SUBMISSION_SCHEMA['$defs']['DiscoveryResult']['required'] == ['source_id', 'reason', 'evidence_quote']
    assert 'description' not in SUBMISSION_SCHEMA['$defs']['DiscoveryResult']['properties']


@pytest.mark.parametrize('bad', [
    {'source_id': 'invented', 'reason': 'Not needed', 'category': 'not_reviewed'},
    {'source_id': 'one', 'reason': 42, 'category': 'off_target_role'},
    {'source_id': 'one', 'reason': 'x', 'category': 'source_identity_conflict', 'evidence_quote': {}},
    {'source_id': 'one', 'reason': 'x', 'category': 'made_up'},
    'invalid entry',
])
def test_bad_optional_rejection_cannot_discard_valid_match(tmp_path, bad):
    row = lead()
    model = ScriptedModel([('search_jobs', {'query': 'PM'}), ('read_postings', {'source_ids': ['one']}),
        ('submit_jobs', {'jobs': [compact(row)], 'rejected': [bad]})])
    _, run, events = run_agent(tmp_path, model, rows=[row], target=1)
    assert run['status'] == 'completed' and len(run['jobs']) == 1
    assert any(e['kind'] == 'submission_decision_error' for e in events)
    assert not any(e['kind'] == 'tool_error' for e in events)
    assert len([e for e in events if e['kind'] == 'model_turn']) == 3


def test_compact_submission_still_requires_observed_quote(tmp_path):
    row = lead()
    from career_agent.providers import BudgetStop
    model = ScriptedModel([('search_jobs', {'query': 'PM'}), ('read_postings', {'source_ids': ['one']}),
        ('submit_jobs', {'jobs': [{**compact(row), 'evidence_quote': 'A fabricated quotation that is not on the page.'}]}), BudgetStop('offline endpoint')])
    _, run, events = run_agent(tmp_path, model, rows=[row], target=1)
    assert not run['jobs']
    assert any(e['kind'] == 'submission_item_error' for e in events)
