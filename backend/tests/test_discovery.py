"""Regression cases from the unsuccessful live runs. No paid requests."""
import json
import pytest
from career_agent.harness import execute, matches_observed_url
from career_agent.models import Preferences
from career_agent.postings import inspect_posting, validated_checks
from career_agent.providers import ModelReply, BudgetStop
from career_agent.store import Store
from career_agent import tavily_search
from support import BatchProvider, discovery_item, read_test_pages


def lead(id='one', title='Project Manager, Operations'):
    text = 'Responsibilities: manage operational projects and coordinate vendors. Requirements include project planning, stakeholder communication and delivering work with cross-functional teams.'
    return {'id': id, 'title': title, 'company': 'Example', 'location': 'Chicago', 'url': f'https://employer.example/jobs/{id}', 'content': text, 'source': 'test', 'remote_status': 'remote'}


def run_agent(tmp_path, provider, rows=None, reader=read_test_pages, prefs=None, target=2):
    store = Store(tmp_path)
    store.put('one', 'document', 'resume', {'name': 'private.txt', 'text': 'PRIVATE RESUME MUST NOT ENTER DISCOVERY'})
    store.put('one', 'fact', 'bio', {'kind': 'experience', 'text': 'PRIVATE BIOGRAPHY'})
    if prefs:
        store.put('one', 'settings', 'preferences', Preferences(**prefs).model_dump())
    id = store.enqueue('one', {'mode': 'anthropic', 'source': 'web', 'max_results': target})
    execute(store, store.claim(), provider, source_loader=lambda *a: (rows if rows is not None else [lead(), lead('two')], []), page_reader=reader)
    return store, store.runs('one')[0], store.events('one', id)


def test_one_search_returns_multiple_jobs_without_biography_or_forced_memory(tmp_path):
    class Model(BatchProvider):
        def respond(self, messages, tools, system, context):
            serialized = json.dumps(messages)
            assert 'PRIVATE' not in serialized
            if self.calls == 0:
                assert 'Supporting quote' not in serialized
                assert 'facts' not in context and 'documents' not in context
            return super().respond(messages, tools, system, context)
    model = Model()
    store, run, events = run_agent(tmp_path, model)
    assert run['status'] == 'completed' and len(run['jobs']) == 2
    assert model.calls == 3
    assert len([e for e in events if e['kind'] == 'search_started']) == 1
    assert not any(e['kind'] in ('skill_loaded', 'memory_retained') for e in events)
    assert next(e for e in events if e['kind'] == 'retrieval_gate')['payload']['decision'] == 'skip'
    assert 'PRIVATE' not in json.dumps(run)
    assert run['evaluation']['relevance'] == 'needs_human_review'


@pytest.mark.parametrize('title,body', [
    ('Senior Automation & AI Implementation Specialist', ''),
    ('Project Manager, Operations', '\n### Seniority level\n\nMid-Senior level'),
])
def test_seniority_cannot_be_hidden_by_missing_or_incorrect_model_field(title, body):
    row = lead(title=title)
    page = inspect_posting(row, row['content'] + body)
    job = {**row, 'description': row['content'], 'experience_level': 'entry'}
    checks = validated_checks(job, page, Preferences(experience_levels=['entry', 'associate']).model_dump())
    assert any(c['filter'] == 'source_seniority' and c['status'] == 'conflict' for c in checks)


def test_closed_source_cannot_be_returned_even_when_model_calls_it_relevant(tmp_path):
    def reader(rows):
        return [inspect_posting(r, 'No longer accepting applications\n' + r['content']) for r in rows]
    _, run, events = run_agent(tmp_path, BatchProvider(), reader=reader)
    assert run['status'] == 'partial' and run['jobs'] == []
    assert run['stop_reason'] == 'no_progress'
    assert any('closed or unreadable' in e['payload'].get('message', '') for e in events)


def test_unreadable_source_cannot_be_returned(tmp_path):
    def reader(rows):
        return [inspect_posting(r, 'Sign in to LinkedIn') for r in rows]
    _, run, _ = run_agent(tmp_path, BatchProvider(), reader=reader)
    assert run['status'] == 'partial' and not run['jobs']
    assert run['stop_reason'] == 'no_progress'


def test_suggestions_do_not_contaminate_posting_checks():
    row = lead()
    page = inspect_posting(row, row['content'] + '\n## Similar jobs\nSenior engineer. No longer accepting applications')
    assert page['read_status'] == 'page_checked'
    assert 'Senior engineer' not in page['content']


def test_unobserved_url_and_fabricated_quote_rejected(tmp_path):
    class Model(BatchProvider):
        def respond(self, *args):
            reply = super().respond(*args)
            if self.calls >= 3:
                reply.blocks[0]['input']['jobs'][0]['evidence_quote'] = 'invented supporting claim'
            return reply
    _, run, events = run_agent(tmp_path, Model())
    assert run['status'] == 'partial' and [j['id'] for j in run['jobs']] == ['two']
    assert any('Supporting quote' in e['payload'].get('message', '') for e in events)


def test_truncated_tool_call_is_not_executed_and_recovery_is_bounded(tmp_path):
    class Model:
        name = 'test'
        def respond(self, *args):
            return ModelReply([{'type': 'tool_use', 'id': 'incomplete', 'name': 'search_jobs', 'input': {'query': 'would cost money'}}], stop_reason='max_tokens')
    _, run, events = run_agent(tmp_path, Model())
    assert run['status'] == 'failed'
    assert len([e for e in events if e['kind'] == 'model_turn']) == 2
    assert not any(e['kind'] == 'tool_started' for e in events)


def test_read_cache_does_not_refetch_and_skills_load_only_on_request(tmp_path):
    reads = []
    class Model(BatchProvider):
        def respond(self, messages, tools, system, context):
            self.calls += 1
            if self.calls == 1: name, args = 'load_skill', {'name': 'discovery'}
            elif self.calls == 2: name, args = 'search_jobs', {'query': 'Project manager'}
            elif self.calls in (3, 4): name, args = 'read_postings', {'source_ids': [context['jobs'][0]['id']]}
            else: name, args = 'submit_jobs', {'jobs': [discovery_item(context['jobs'][0])], 'summary': 'One job'}
            return ModelReply([{'type': 'tool_use', 'id': str(self.calls), 'name': name, 'input': args}])
    def reader(rows): reads.append(rows); return read_test_pages(rows)
    _, run, events = run_agent(tmp_path, Model(), reader=reader, target=1)
    assert run['status'] == 'completed' and len(reads) == 1
    assert len([e for e in events if e['kind'] == 'skill_loaded']) == 1


def test_search_batch_never_calls_extraction_model(tmp_path, monkeypatch):
    # Explicit isolated config; no real keys or calls.
    monkeypatch.setattr(tavily_search, 'settings', lambda: {'TAVILY_API_KEY': 'test'})
    monkeypatch.setattr(tavily_search, 'readiness', lambda *a: {'ready': True, 'run_cap': 1, 'total_cap': 2})
    monkeypatch.setattr(tavily_search, 'search', lambda *a, **k: {'results': [dict(lead(str(i))) for i in range(4)], 'usage': {'credits': 1}})
    class Model:
        def generate(self, *a, **k): pytest.fail('Nested extraction model must not run')
    rows, errors = tavily_search.search_leads(Model(), 'PM', {}, Store(tmp_path), 'one', 'run')
    assert len(rows) == 4 and not errors


def test_page_reader_accounts_for_batch_and_records_partial_failures(tmp_path, monkeypatch):
    monkeypatch.setattr(tavily_search, 'settings', lambda: {'TAVILY_API_KEY': 'test'})
    monkeypatch.setattr(tavily_search, 'readiness', lambda *a: {'ready': True, 'run_cap': 1, 'total_cap': 2})
    a, b = lead('a'), lead('b')
    monkeypatch.setattr(tavily_search, 'extract', lambda urls, **k: {'results': [{'url': a['url'], 'raw_content': a['content']}], 'failed_results': [{'url': b['url'], 'error': 'blocked'}], 'usage': {'credits': 1}})
    store = Store(tmp_path)
    pages = tavily_search.read_postings(object(), [a,b], store, 'one', 'run')
    assert [p['read_status'] for p in pages] == ['page_checked', 'unreadable']
    assert store.run_cost('one', 'run')['estimated_usd'] == .008
    assert store.run_cost('one', 'run')['unsettled_calls'] == 0


class ScriptedModel:
    name = 'goal-test'
    def __init__(self, actions):
        self.actions = iter(actions)
        self.calls = 0

    def respond(self, messages, tools, system, context):
        self.calls += 1
        action = next(self.actions)  # Fails if the harness runs after the target.
        if isinstance(action, Exception):
            raise action
        name, args = action
        return ModelReply([{'type': 'tool_use', 'id': str(self.calls), 'name': name, 'input': args}])


def test_empty_submission_continues_then_one_batch_meets_target(tmp_path):
    model = ScriptedModel([
        ('search_jobs', {'query': 'project manager'}),
        ('submit_jobs', {'jobs': []}),
        ('search_jobs', {'query': 'operations project manager Chicago'}),
        ('read_postings', {'source_ids': ['one', 'two']}),
        ('submit_jobs', {'jobs': [discovery_item(lead()), discovery_item(lead('two'))]}),
    ])
    _, run, events = run_agent(tmp_path, model)
    assert run['status'] == 'completed' and run['stop_reason'] == 'target_reached'
    assert model.calls == 5 and len(run['jobs']) == 2
    assert run['goal']['remaining_count'] == 0
    assert any(e['kind'] == 'continue_search' for e in events)
    assert len([e for e in events if e['kind'] == 'search_started']) == 2


@pytest.mark.parametrize('failure,expected_status,reason', [
    (BudgetStop('Spending cap reached'), 'partial', 'budget_or_accounting_limit'),
    (RuntimeError('Provider unavailable'), 'failed', 'execution_error'),
])
def test_accepted_jobs_survive_later_stops(tmp_path, failure, expected_status, reason):
    model = ScriptedModel([
        ('search_jobs', {'query': 'project manager'}),
        ('read_postings', {'source_ids': ['one']}),
        ('submit_jobs', {'jobs': [discovery_item(lead())]}),
        failure,
    ])
    store, run, _ = run_agent(tmp_path, model)
    assert run['status'] == expected_status and run['stop_reason'] == reason
    assert [j['id'] for j in run['jobs']] == ['one']
    assert run['goal']['accepted_count'] == 1 and run['goal']['remaining_count'] == 1
    assert store.get('one', 'job', 'one') is not None


def test_search_endpoint_returns_honest_partial_with_long_note_no_retry(tmp_path):
    model = ScriptedModel([
        ('search_jobs', {'query': 'project manager'}),
        ('search_jobs', {'query': 'operations project manager'}),
        ('search_jobs', {'query': 'implementation project manager'}),
        ('submit_jobs', {'jobs': [], 'summary': 'x' * 5000}),
    ])
    _, run, events = run_agent(tmp_path, model, rows=[])
    assert run['status'] == 'partial' and run['stop_reason'] == 'search_limit'
    assert run['summary'] == 'Found 0 of 2 requested jobs. Stopped at search limit.'
    assert model.calls == 4 and len(run['agent_note']) == 2000
    assert not any(e['kind'] == 'tool_error' for e in events)
    assert run['goal']['searches_remaining'] == 0


def test_submissions_accumulate_without_counting_same_job_twice(tmp_path):
    model = ScriptedModel([
        ('search_jobs', {'query': 'project manager'}),
        ('read_postings', {'source_ids': ['one', 'two']}),
        ('submit_jobs', {'jobs': [discovery_item(lead())]}),
        ('submit_jobs', {'jobs': [discovery_item(lead())]}),
        ('submit_jobs', {'jobs': [discovery_item(lead('two'))]}),
    ])
    _, run, events = run_agent(tmp_path, model)
    assert run['status'] == 'completed' and len(run['jobs']) == 2
    progress = [e['payload']['accepted_count'] for e in events if e['kind'] == 'goal_progress' and 'action' in e['payload']]
    assert progress == [1, 1, 2]


def test_associate_years_and_unknown_salary_are_not_automatic_conflicts(tmp_path):
    row = lead(title='Associate Project Manager')
    row['content'] += ' 2–4 years of project coordination experience. Four hours of Eastern Time overlap.'
    _, run, _ = run_agent(tmp_path, BatchProvider(), rows=[row], target=1,
        prefs={'experience_levels': ['entry', 'associate'], 'salary_min': 90000,
               'unknown_policy': 'include_flagged'})
    assert run['status'] == 'completed'
    assert run['jobs'][0]['unknowns']  # Missing salary remains visible, never invented.


def test_plain_text_finish_cannot_claim_success_without_jobs(tmp_path):
    class Model(BatchProvider):
        def respond(self, *args):
            self.calls += 1
            return ModelReply([{'type': 'text', 'text': 'No matches, I am done.'}])
    model = Model()
    _, run, _ = run_agent(tmp_path, model)
    assert model.calls == 2 and run['status'] == 'partial'
    assert run['stop_reason'] == 'no_progress' and run['jobs'] == []


def test_search_ceiling_does_not_discard_unread_leads(tmp_path):
    model = ScriptedModel([
        ('search_jobs', {'query': 'project manager'}),
        ('search_jobs', {'query': 'operations project manager'}),
        ('search_jobs', {'query': 'implementation project manager'}),
        ('submit_jobs', {'jobs': []}),
        ('read_postings', {'source_ids': ['one', 'two']}),
        ('submit_jobs', {'jobs': [discovery_item(lead()), discovery_item(lead('two'))]}),
    ])
    _, run, events = run_agent(tmp_path, model)
    assert run['status'] == 'completed' and model.calls == 6
    assert run['goal']['searches_remaining'] == 0
    assert run['discovery_funnel'] == {'leads': 2, 'pages_read': 2, 'accepted': 2, 'rejected': 0, 'unreviewed': 0, 'held_for_review': 0}
    assert any(e['kind'] == 'continue_search' for e in events)


def test_good_job_survives_other_invalid_job_in_same_submission(tmp_path):
    bad = discovery_item(lead('two'))
    bad['url'] = 'https://invented.example/job'
    model = ScriptedModel([
        ('search_jobs', {'query': 'project manager'}),
        ('read_postings', {'source_ids': ['one', 'two']}),
        ('submit_jobs', {'jobs': [discovery_item(lead()), bad]}),
        BudgetStop('Stop at test budget'),
    ])
    _, run, events = run_agent(tmp_path, model)
    assert [j['id'] for j in run['jobs']] == ['one']
    assert run['rejections'] == []
    assert run['deferred'][0]['source_id'] == 'two'
    assert run['deferred'][0]['origin'] == 'output_repair_needed'
    assert any(e['kind'] == 'submission_item_error' for e in events)


@pytest.mark.parametrize('submitted,accepted', [
    ('https://www.linkedin.com/jobs/view/4482813376/', True),
    ('https://uk.linkedin.com/jobs/view/project-manager-4482813376/', True),
    ('https://www.linkedin.com/jobs/view/4482813377/', False),
    ('https://linkedin.com.evil.example/jobs/view/4482813376/', False),
    ('https://evil.example/jobs/view/4482813376/', False),
    ('http://www.linkedin.com/jobs/view/4482813376/', False),
    ('https://name:secret@www.linkedin.com/jobs/view/4482813376/', False),
    ('https://www.linkedin.com:444/jobs/view/4482813376/', False),
    ('https://www.linkedin.com/jobs/search/?currentJobId=4482813376', False),
])
def test_linkedin_submission_identity_is_bound_to_observed_posting(submitted, accepted):
    observed = 'https://www.linkedin.com/jobs/view/4482813376/?trackingId=observed&refId=long'
    assert matches_observed_url(submitted, observed) is accepted
    assert not matches_observed_url('https://employer.example/jobs/1', 'https://employer.example/jobs/1?tracking=1')


def test_canonical_linkedin_submission_keeps_observed_source_url(tmp_path):
    observed = {**lead(), 'url': 'https://www.linkedin.com/jobs/view/4482813376/?trackingId=observed'}
    submitted = {**discovery_item(observed), 'url': 'https://www.linkedin.com/jobs/view/4482813376/'}
    model = ScriptedModel([
        ('search_jobs', {'query': 'project manager'}),
        ('read_postings', {'source_ids': ['one']}),
        ('submit_jobs', {'jobs': [submitted]}),
    ])
    _, run, _ = run_agent(tmp_path, model, rows=[observed], target=1)
    assert run['status'] == 'completed' and run['jobs'][0]['url'] == observed['url']


def test_model_rejection_reasons_are_distinguished_from_source_checks(tmp_path):
    model = ScriptedModel([
        ('search_jobs', {'query': 'project manager'}),
        ('read_postings', {'source_ids': ['one']}),
        ('submit_jobs', {'jobs': [], 'rejected': [{'source_id': 'one', 'reason': 'Model judged scope too technical', 'category': 'off_target_role', 'evidence_quote': lead()['title']}]}),
        BudgetStop('Stop at test budget'),
    ])
    _, run, events = run_agent(tmp_path, model, rows=[lead()])
    assert run['rejections'] == []
    assert run['deferred'][0]['origin'] == 'role_review'
    assert run['deferred'][0]['reason'] == 'Model judged scope too technical'
    assert run['discovery_funnel']['unreviewed'] == 1
    assert any(e['kind'] == 'candidate_deferred' for e in events)


def test_invented_years_ceiling_is_deferred_not_a_hard_filter_rejection(tmp_path):
    row = {**lead(), 'content': lead()['content'] + ' Requires 3+ years of experience.'}
    model = ScriptedModel([
        ('search_jobs', {'query': 'project manager'}),
        ('read_postings', {'source_ids': ['one']}),
        ('submit_jobs', {'jobs': [], 'rejected': [{'source_id': 'one', 'category': 'hard_filter_conflict', 'reason': 'Requires 3+ years; conflicts with entry level'}]}),
        BudgetStop('Stop fixture'),
    ])
    _, run, _ = run_agent(tmp_path, model, rows=[row], prefs={'experience_levels': ['entry', 'associate']})
    assert run['rejections'] == [] and run['discovery_funnel']['unreviewed'] == 1
    assert run['deferred'][0]['source_id'] == 'one'
    assert 'do not establish' in run['deferred'][0]['reason']


@pytest.mark.parametrize('policy,verified_salary,expected_rejection', [('exclude', False, True), ('include_flagged', False, False), ('exclude', True, False)])
def test_policy_exclusion_requires_saved_strict_policy_and_unknown_evidence(tmp_path, policy, verified_salary, expected_rejection):
    model = ScriptedModel([
        ('search_jobs', {'query': 'project manager'}),
        ('read_postings', {'source_ids': ['one']}),
        ('submit_jobs', {'jobs': [], 'rejected': [{'source_id': 'one', 'category': 'policy_exclusion', 'reason': 'Salary cannot be compared'}]}),
        BudgetStop('Stop fixture'),
    ])
    row = {**lead(), **({'salary_max': 90000, 'salary_currency': 'USD', 'salary_period': 'annual'} if verified_salary else {})}
    _, run, _ = run_agent(tmp_path, model, rows=[row], prefs={'salary_min': 80000, 'unknown_policy': policy})
    assert bool(run['rejections']) is expected_rejection
    if expected_rejection:
        assert run['rejections'][0]['origin'] == 'user_policy'
        assert run['rejections'][0]['category'] == 'policy_exclusion'
        assert 'salary_min' in run['rejections'][0]['reason']
    else:
        assert run['deferred'][0]['inspected'] is True


def test_consecutive_prose_stops_without_forcing_eight_turns(tmp_path):
    class Prose:
        name = 'scripted-test'; calls = 0
        def respond(self, *args):
            self.calls += 1
            return ModelReply([{'type': 'text', 'text': 'I have not made progress.'}])
    model = Prose()
    _, run, _ = run_agent(tmp_path, model)
    assert model.calls == 2 and run['stop_reason'] == 'no_progress'


def test_tool_progress_resets_consecutive_prose_guard(tmp_path):
    class Model:
        name = 'scripted-test'; calls = 0
        def respond(self, messages, tools, system, context):
            self.calls += 1
            if self.calls in (1, 3):
                return ModelReply([{'type': 'text', 'text': 'Continuing.'}])
            if self.calls == 2: name, args = 'search_jobs', {'query': 'project manager'}
            elif self.calls == 4: name, args = 'read_postings', {'source_ids': ['one']}
            else: name, args = 'submit_jobs', {'jobs': [discovery_item(lead())]}
            return ModelReply([{'type': 'tool_use', 'id': str(self.calls), 'name': name, 'input': args}])
    model = Model()
    _, run, _ = run_agent(tmp_path, model, rows=[lead()], target=1)
    assert model.calls == 5 and run['status'] == 'completed'


def test_applied_jobs_are_excluded_by_record_not_discovery_history(tmp_path):
    store = Store(tmp_path)
    store.put('one', 'application', 'application-one', {'job_id': 'one', 'status': 'submitted'})
    store.put('one', 'job', 'two', {**lead('two'), 'first_seen_at': '2026-01-01'})
    store.enqueue('one', {'mode': 'anthropic', 'source': 'web', 'max_results': 1})
    execute(store, store.claim(), BatchProvider(), source_loader=lambda *a: ([lead(), lead('two')], []), page_reader=read_test_pages)
    run = store.runs('one')[0]
    assert run['status'] == 'completed' and [j['id'] for j in run['jobs']] == ['two']
    assert run['rejections'][0]['source_id'] == 'one'
    assert run['rejections'][0]['origin'] == 'application_record'
