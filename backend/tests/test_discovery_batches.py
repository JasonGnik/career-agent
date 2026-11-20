"""Batch and resume outcome tests; fake providers only."""
import pytest
from career_agent.harness import execute
from career_agent.models import RunRequest
from career_agent.providers import BudgetStop
from career_agent.store import Store
from test_discovery import lead, ScriptedModel, run_agent
from support import discovery_item, read_test_pages


def test_twenty_target_is_separate_from_ten_item_tool_batches(tmp_path):
    assert RunRequest(max_results=20).max_results == 20
    with pytest.raises(ValueError): RunRequest(max_results=21)
    rows = [lead(str(i)) for i in range(20)]
    script = []
    for batch in (rows[:10], rows[10:]):
        script += [('search_jobs', {'query': 'project manager '+batch[0]['id']}),
                   ('read_postings', {'source_ids': [r['id'] for r in batch]}),
                   ('submit_jobs', {'jobs': [discovery_item(r) for r in batch]})]
    store = Store(tmp_path); store.enqueue('one', {'mode': 'anthropic', 'source': 'web', 'max_results': 20})
    def search(query, prefs): return (rows[:10] if query.endswith(' 0') else rows[10:]), []
    model = ScriptedModel(script)
    execute(store, store.claim(), model, source_loader=search, page_reader=read_test_pages)
    run = store.runs('one')[0]
    assert run['status'] == 'completed' and len({j['id'] for j in run['jobs']}) == 20
    assert model.calls == 6 and run['goal']['accepted_count'] == 20


def test_resume_uses_checkpoint_without_repeating_search_or_read(tmp_path):
    model = ScriptedModel([('search_jobs', {'query': 'project manager'}),
        ('read_postings', {'source_ids': ['one', 'two']}),
        ('submit_jobs', {'jobs': [discovery_item(lead())]}), BudgetStop('Pause before another call')])
    store, run, _ = run_agent(tmp_path, model)
    checkpoint = run['discovery_checkpoint']
    assert set(checkpoint['pages']) == {'one', 'two'} and len(run['jobs']) == 1
    resumed = {'id': run['id'], 'scope': 'one', 'payload': run}
    next_model = ScriptedModel([('submit_jobs', {'jobs': [discovery_item(lead('two'))]})])
    execute(store, resumed, next_model,
        source_loader=lambda *a: pytest.fail('Do not repeat completed search'),
        page_reader=lambda *a: pytest.fail('Do not repeat completed posting read'))
    updated = store.runs('one')[0]
    assert updated['status'] == 'completed' and {j['id'] for j in updated['jobs']} == {'one', 'two'}
    assert next_model.calls == 1


def test_bad_quote_is_repairable_and_does_not_exclude_a_good_job(tmp_path):
    invalid = {**discovery_item(lead()), 'evidence_quote': 'This quote does not appear in the posting'}
    model = ScriptedModel([('search_jobs', {'query': 'PM'}), ('read_postings', {'source_ids': ['one']}),
        ('submit_jobs', {'jobs': [invalid]}), ('submit_jobs', {'jobs': [discovery_item(lead())]})])
    _, run, events = run_agent(tmp_path, model, rows=[lead()], target=1)
    assert run['status'] == 'completed' and run['rejections'] == []
    assert any(e['kind'] == 'candidate_deferred' and e['payload']['origin'] == 'output_repair_needed' for e in events)


def test_cached_source_timestamp_is_not_replaced_by_model_assessment_time(tmp_path):
    timestamp = '2026-01-01T00:00:00+00:00'
    def reader(rows): return [{**p, 'observed_at': timestamp} for p in read_test_pages(rows)]
    from support import BatchProvider
    _, run, _ = run_agent(tmp_path, BatchProvider(), rows=[lead()], target=1, reader=reader)
    assert run['jobs'][0]['last_checked_at'] == timestamp
    assert run['jobs'][0]['assessed_at'] != timestamp


def test_durable_posting_evidence_is_full_inspected_text_not_model_summary(tmp_path):
    row = lead()
    item = discovery_item(row)
    item['description'] = 'Model summary intentionally omits qualifications.'
    inspected = row['content'] + ' Additional source-only requirement: coordinate client rollout training.'
    def reader(rows):
        return [{**read_test_pages(rows)[0], 'content': inspected, 'observed_at': '2026-11-09T12:00:00+00:00'}]
    model = ScriptedModel([('search_jobs', {'query': 'PM'}), ('read_postings', {'source_ids': ['one']}),
        ('submit_jobs', {'jobs': [item]})])
    _, run, _ = run_agent(tmp_path, model, rows=[row], target=1, reader=reader)
    job = run['jobs'][0]
    assert job['description'] == item['description']
    assert job['posting_text'] == inspected and job['posting_evidence']['source_id'] == row['id']
    assert job['posting_evidence']['url'] == row['url']
    assert job['posting_evidence']['observed_at'] == '2026-11-09T12:00:00+00:00'
    import hashlib
    assert job['posting_evidence']['content_hash'] == hashlib.sha256(inspected.encode()).hexdigest()


def test_cached_cursor_remains_visible_with_zero_new_searches_and_on_resume(tmp_path, monkeypatch):
    from career_agent import browser_source as browser
    used = [0]
    monkeypatch.setattr(browser, 'browser_status', lambda store: {
        'search_limit': 1, 'searches_used': used[0], 'posting_read_limit': 10, 'posting_reads_used': 0})
    monkeypatch.setattr(browser, 'cached_leads', lambda *a: [])
    def search(query, prefs, store, scope, run, cursor=None):
        assert query == 'project manager'
        if cursor:
            assert cursor == 'issued:10' and used[0] == 1
            return [lead('two')], []
        used[0] += 1
        return [lead()], []
    monkeypatch.setattr(browser, 'search_leads', search)
    monkeypatch.setattr(browser, 'search_progress', lambda store, query, prefs, cursor=None: {
        'next_cursor': None if cursor else 'issued:10', 'cached_leads_remaining': 0 if cursor else 10,
        'next_requires_navigation': False})
    store = Store(tmp_path); store.enqueue('one', {'mode': 'anthropic', 'source': 'linkedin_browser', 'max_results': 1})
    execute(store, store.claim(), ScriptedModel([('search_jobs', {'query': 'project manager'}), BudgetStop('pause')]))
    saved = store.runs('one')[0]
    assert saved['discovery_checkpoint']['continuations']['project manager']['cursor'] == 'issued:10'
    class Model(ScriptedModel):
        def respond(self, messages, tools, system, context):
            if not self.calls:
                assert context['progress']['searches_remaining'] == 0
                continuation = context['progress']['available_continuations'][0]
                assert continuation['cached_leads_remaining'] == 10 and not continuation['requires_navigation']
                tool = next(t for t in tools if t['name'] == 'search_jobs')
                assert 'cached batches when new searches remaining is zero' in tool['description']
            return super().respond(messages, tools, system, context)
    execute(store, {'id': saved['id'], 'scope': 'one', 'payload': saved}, Model([
        ('search_jobs', {'query': 'project manager', 'cursor': 'issued:10'}),
        ('read_postings', {'source_ids': ['two']}), ('submit_jobs', {'jobs': [discovery_item(lead('two'))]})]),
        page_reader=read_test_pages)
    assert store.runs('one')[0]['status'] == 'completed' and used[0] == 1


@pytest.mark.parametrize('model_level', ['Not stated (requires 5+ years)', 'mid_senior', None])
def test_years_and_model_inference_cannot_create_a_seniority_conflict(tmp_path, model_level):
    row = lead(); row['content'] += ' Requirements: 5+ years of experience.'
    item = {**discovery_item(row), 'experience_level': model_level}
    model = ScriptedModel([('search_jobs', {'query': 'PM'}), ('read_postings', {'source_ids': ['one']}),
        ('submit_jobs', {'jobs': [item]})])
    _, run, _ = run_agent(tmp_path, model, rows=[row], target=1, prefs={'experience_levels': ['entry', 'associate']})
    assert run['status'] == 'completed' and run['jobs'][0]['experience_level'] is None
    assert any('experience levels' in u for u in run['jobs'][0]['unknowns'])


def test_off_target_decision_remains_visible_for_review(tmp_path):
    model = ScriptedModel([('search_jobs', {'query': 'PM'}), ('read_postings', {'source_ids': ['one']}),
        ('submit_jobs', {'jobs': [], 'rejected': [{'source_id': 'one', 'category': 'off_target_role', 'reason': 'Engineering role, not project management.'}]}),
        BudgetStop('stop')])
    _, run, _ = run_agent(tmp_path, model, rows=[lead(title='Product Engineer')], target=1)
    assert run['rejections'] == []
    assert run['deferred'][0]['origin'] == 'role_review'


def test_resume_invalidates_old_parser_pages_and_accepted_jobs_before_target_check(tmp_path, monkeypatch):
    from career_agent import browser_source as browser
    from career_agent.store import now
    model = ScriptedModel([('search_jobs', {'query': 'PM'}), ('read_postings', {'source_ids': ['one']}),
        ('submit_jobs', {'jobs': [discovery_item(lead())]})])
    store, saved, _ = run_agent(tmp_path, model, rows=[lead()], target=1)
    saved['source'] = 'linkedin_browser'
    saved['discovery_checkpoint']['pages']['one'].update(extractor_version=6, observed_at=now())
    monkeypatch.setattr(browser, 'cached_leads', lambda *a: [])
    monkeypatch.setattr(browser, 'browser_status', lambda store: {
        'search_limit': 0, 'searches_used': 0, 'posting_read_limit': 10, 'posting_reads_used': 1})
    read_count = []
    def reader(rows):
        read_count.append(len(rows))
        return [{**p, 'extractor_version': browser.EXTRACTOR_VERSION, 'observed_at': now()} for p in read_test_pages(rows)]
    class Model(ScriptedModel):
        def respond(self, messages, tools, system, context):
            assert context['progress']['accepted_count'] == 0
            return super().respond(messages, tools, system, context)
    execute(store, {'id': saved['id'], 'scope': 'one', 'payload': saved}, Model([
        ('read_postings', {'source_ids': ['one']}), ('submit_jobs', {'jobs': [discovery_item(lead())]})]), page_reader=reader)
    updated = store.runs('one')[0]
    assert read_count == [1] and updated['status'] == 'completed'
    assert updated['discovery_checkpoint']['reads'] == 2
    assert any(e['kind'] == 'checkpoint_evidence_invalidated' for e in store.events('one', saved['id']))


@pytest.mark.parametrize('same_id', [True, False])
def test_quarantined_job_cannot_reenter_from_search_or_submission(tmp_path, same_id):
    bad, good = lead('bad'), lead('good')
    store = Store(tmp_path)
    store.put('one', 'job', bad['id'] if same_id else 'older-source-id', {**bad, 'review_status': 'blocked', 'review_reason': 'Employer contradiction'})
    store.enqueue('one', {'mode': 'anthropic', 'source': 'web', 'max_results': 1})
    model = ScriptedModel([('search_jobs', {'query': 'PM'}), ('read_postings', {'source_ids': ['good']}),
        ('submit_jobs', {'jobs': [discovery_item(bad)]}), ('submit_jobs', {'jobs': [discovery_item(good)]})])
    execute(store, store.claim(), model, source_loader=lambda *a: ([bad, good], []), page_reader=read_test_pages)
    run = store.runs('one')[0]
    assert run['status'] == 'completed' and [j['id'] for j in run['jobs']] == ['good']
    assert run['goal']['held_for_review_count'] == 1
    assert any(d['source_id'] == 'bad' and d['origin'] == 'source_review_required' for d in run['deferred'])
    result = next(e['payload']['result'] for e in store.events('one', run['id']) if e['kind'] == 'tool_result' and e['payload']['tool'] == 'search_jobs')
    assert [r['id'] for r in result['leads']] == ['good']


def test_model_employer_contradiction_stays_pending_with_durable_exact_evidence(tmp_path):
    row = lead(); row['content'] += ' As a project manager at Different Employer, you will lead our internal rollout.'
    quote = 'As a project manager at Different Employer, you will lead our internal rollout.'
    model = ScriptedModel([('search_jobs', {'query': 'PM'}), ('read_postings', {'source_ids': ['one']}),
        ('submit_jobs', {'jobs': [], 'rejected': [{'source_id': 'one', 'category': 'source_identity_conflict',
            'reason': 'Body identifies Different Employer while header says Example.', 'evidence_quote': quote}]}), BudgetStop('stop')])
    store, run, _ = run_agent(tmp_path, model, rows=[row], target=1)
    blocked = store.get('one', 'job', 'one')
    assert blocked['review_status'] == 'blocked' and blocked['review_origin'] == 'model_reported'
    assert blocked['review_evidence']['quote'] == quote and blocked['review_evidence']['header_employer'] == 'Example'
    assert not run['jobs'] and not run['rejections'] and run['goal']['held_for_review_count'] == 1
    assert run['deferred'][0]['origin'] == 'model_reported_identity_conflict'


def test_quarantined_browser_seed_never_reaches_model_or_reader(tmp_path, monkeypatch):
    from career_agent import browser_source as browser
    rows = [lead('bad'), lead('good')]
    store = Store(tmp_path); store.put('one', 'job', 'bad', {**rows[0], 'review_status': 'blocked'})
    store.enqueue('one', {'mode': 'anthropic', 'source': 'linkedin_browser', 'max_results': 1})
    monkeypatch.setattr(browser, 'cached_leads', lambda *a: rows)
    monkeypatch.setattr(browser, 'browser_status', lambda store: {'search_limit': 0, 'searches_used': 0, 'posting_read_limit': 10, 'posting_reads_used': 0})
    class Model(ScriptedModel):
        def respond(self, messages, tools, system, context):
            assert [r['id'] for r in context['jobs']] == ['good']
            return super().respond(messages, tools, system, context)
    execute(store, store.claim(), Model([('read_postings', {'source_ids': ['good']}),
        ('submit_jobs', {'jobs': [discovery_item(rows[1])]})]), page_reader=read_test_pages)
    assert [j['id'] for j in store.runs('one')[0]['jobs']] == ['good']
