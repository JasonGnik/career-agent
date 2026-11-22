"""The packet and both attachments use the grounded export chosen by the additive gate."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from career_agent.profile_facts import import_document
from career_agent.review_packets import BuildPacketRequest, build_packet
from career_agent.rubrics import resume_gate
from career_agent.rubrics.catalog import items_for
from career_agent.rubrics.posting import posting_rubric
from career_agent.store import Store
from career_agent.tailoring_render import render_resume, resume_text


@pytest.fixture
def setup_gate(tmp_path, monkeypatch):
    store = Store(tmp_path / 'data')
    scope = 'fixture-candidate'
    cache = tmp_path / 'cache'
    monkeypatch.setenv('CAREER_CONFIG_ENV_ONLY', '1')
    monkeypatch.setenv('CAREER_ALLOW_LIVE', '0')
    monkeypatch.setenv('CAREER_RUBRIC_CACHE', str(cache))
    monkeypatch.delenv('CAREER_RESUME_GATE', raising=False)
    monkeypatch.delenv('CAREER_RESUME_GATE_MARGIN', raising=False)
    criteria = dict(must=[dict(name='Testing', quote='Testing')], nice=[], term=[])
    job = dict(id='job', description='Testing required.', title='Tester', company='Example',
               url='https://example.test/job', fit_tier='fit')
    posting_rubric(store, cache, job['description'], job['id'], frozen=criteria, scope=scope)
    possible = sum(max(item['scale']) * item['weight'] for item in items_for('resume', criteria))
    return store, scope, job, possible


@pytest.mark.parametrize('result, selected', [(9, 'base'), (11, 'base'), (12, 'tailored'),
                                              ('incomplete', 'base'), ('bad_evidence', 'base'), ('error', 'base')])
def test_packet_selection(setup_gate, monkeypatch, result, selected):
    store, scope, job, possible = setup_gate
    source = b'Experience\nAnalyst at Example\n2020 - Present\n- Prepared samples.\n- Tested records.'
    doc = import_document(store, scope, source, 'fixture.txt', 'resume')
    store.put(scope, 'job', job['id'], job)
    def writer(step, context):
        if step.name == 'map_requirements':
            return dict(requirements=[])
        assert step.name == 'propose_resume_edits'
        a, b = [r for r in context['base_lines'] if r['editable']]
        return dict(ordering=[dict(role=a['role'], indices=[b['old_index'], a['old_index']])], edits=[])

    graded = []
    def grade(_store, kind, text, original, _job, _criteria, facts, samples, **kwargs):
        graded.append((text, original, kwargs))
        assert kind == 'resume' and facts and not samples
        if text != original:
            if result == 'incomplete':
                return dict(status='incomplete')
            if result == 'error':
                raise RuntimeError('synthetic provider failure')
        flagged = result == 'bad_evidence' and text != original
        return dict(status='complete', possible=possible, earned=10 if text == original else result,
                    items=[dict(flags=['invalid_document_quote'] if flagged else [])])
    monkeypatch.setattr(resume_gate, 'grade', grade)
    packet = build_packet(store, scope, job['id'], BuildPacketRequest(document_id=doc['id']), resume_call=writer)
    resume = packet['resume']
    gate = resume['gate']
    assert gate['selected'] == selected and gate['margin'] == 2 and gate['possible'] == possible
    assert gate['base_points'] == 10
    base, proposal = [text for text, _, _ in graded]
    assert base != proposal and all(original == base for _, original, _ in graded)
    assert graded[0][2] == graded[1][2] and graded[0][2]['scope'] == scope
    events = store.events(scope, graded[0][2]['run_id'])
    assert [e['payload']['selected'] for e in events if e['kind'] == 'resume_gate'] == [selected]
    assert resume_text(resume['lines']) == (base if selected == 'base' else proposal)
    if selected == 'base':
        assert gate['reason'] == 'rubric_gate'
        assert resume['summary']['reordered'] == 0 and all(r['before'] == r['after'] for r in resume['diff'])
        assert resume['lines'] == resume['base_lines']
        assert packet['review_focus'] == 'resume' and packet['review_focus_reason'] == resume['flags'][0]
        if isinstance(result, int):
            assert f'tailored version scored {result}/{possible} vs base 10/{possible}' in resume['flags'][0]
        else:
            assert gate['status'] == 'incomplete' and gate['tailored_points'] is None
            assert 'incomplete' in resume['flags'][0]
    else:
        assert gate['status'] == 'complete' and gate['tailored_points'] == gate['base_points'] + gate['margin']
        assert resume['summary']['reordered'] == 2
    files = store.app_path.parent / 'packets'
    for fmt in ('docx', 'pdf'):
        saved, = files.rglob('resume.' + fmt)
        expected = resume['base_lines'] if selected == 'base' else resume['lines']
        assert saved.read_bytes() == render_resume({'lines': expected}, fmt)


def test_cached_base_only_after_complete_grade_and_for_same_inputs(setup_gate, monkeypatch):
    store, scope, job, possible = setup_gate
    seen = []
    def grade(_store, kind, text, base, *args, **kwargs):
        seen.append(text)
        if len(seen) == 1:
            return dict(status='incomplete')
        return dict(status='complete', possible=possible, earned=8, items=[dict(flags=[])])
    monkeypatch.setattr(resume_gate, 'grade', grade)
    def select(base='Base', facts=(), candidate=scope, ledger=store):
        return resume_gate.select_resume(ledger, candidate, 'run', job, facts, base, 'Tailored')
    assert select()['base_points'] is None
    assert select()['base_cached'] is False
    assert select(ledger=Store(store.app_path.parent / 'new-ledger'))['base_cached'] is True
    assert select('New base')['base_cached'] is False
    assert select(facts=[dict(id='new', key='skills.sql', value='SQL', quote='SQL')])['base_cached'] is False
    assert select(candidate='other')['base_cached'] is False
    assert seen == ['Base', 'Base', 'Tailored', 'Tailored', 'New base', 'Tailored',
                    'Base', 'Tailored', 'Base', 'Tailored']
    monkeypatch.setenv('CAREER_RESUME_GATE_MARGIN', '0')
    assert select()['selected'] == 'tailored'
    monkeypatch.setenv('CAREER_RESUME_GATE_MARGIN', '-1')
    assert select()['status'] == 'incomplete'
    monkeypatch.setenv('CAREER_RESUME_GATE', '0')
    monkeypatch.setattr(resume_gate, 'posting_rubric', lambda *args, **kw: pytest.fail('disabled gate called'))
    assert select()['status'] == 'disabled'


def test_concurrent_builds_pay_once_for_a_base(setup_gate, monkeypatch):
    store, scope, job, possible = setup_gate
    start = Barrier(2)
    calls = []
    def grade(_store, kind, text, base, *args, **kwargs):
        calls.append(text)
        return dict(status='complete', possible=possible, earned=8, items=[dict(flags=[])])
    monkeypatch.setattr(resume_gate, 'grade', grade)
    def build(run_id):
        start.wait(timeout=5)
        return resume_gate.select_resume(store, scope, run_id, job, [], 'Base', 'Tailored')
    with ThreadPoolExecutor(max_workers=2) as pool:
        decisions = list(pool.map(build, ['first', 'second']))
    assert calls.count('Base') == 1 and calls.count('Tailored') == 2
    assert {d['base_cached'] for d in decisions} == {True, False}
    assert len({d['base_run_id'] for d in decisions}) == 1


def test_identical_proposal_skips_judge_and_force_regrade_bypasses_cache(setup_gate, monkeypatch):
    from career_agent.rubrics import grader
    store, scope, job, fixed = setup_gate
    calls = []
    def judge(store, rid, schema, tool, instructions, context, limit, **kwargs):
        calls.append(context['document'])
        return schema(items=[dict(id=i['id'], points=0, evidence='none', verdict='Checked', fact_ids=[])
                             for i in context['items']])
    monkeypatch.setattr(grader, 'judge', judge)
    facts = [dict(id='e', key='skills.testing', value='Testing', quote='Testing')]
    def select(proposal, **kwargs):
        return resume_gate.select_resume(store, scope, 'gate', job, facts, 'Base', proposal, **kwargs)
    result = select('Base')
    assert result['selected'] == 'base' and result['possible'] == fixed + 4
    assert result['base_points'] == result['tailored_points'] and calls == ['Base']
    assert select('Base')['base_cached'] and calls == ['Base']
    assert select('Changed')['status'] == 'complete' and calls == ['Base', 'Changed']
    assert select('Base', force_regrade=True)['status'] == 'complete'
    assert calls == ['Base', 'Changed', 'Base', 'Base']
    assert sum(e['kind'] == 'rubric_identical_skip' for e in store.events(scope, 'gate')) == 2
