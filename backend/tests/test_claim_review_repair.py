"""Bounded protocol recovery with synthetic observations and a scripted reviewer."""
import pytest

from career_agent.claim_checker import ANALYZE, LETTER_ANALYZE, RECHECK, check_document, check_line


FACTS = {k: dict(id=k, key='experience.lab.bullet.' + k, value=line, quote=line)
         for k, line in [('a', 'Led calibration.'), ('b', 'Led sampling.'), ('c', 'Led inspection.')]}


def claim(fid, *, basis=None):
    row = dict(text=FACTS[fid]['value'], types=['ownership'], verdict='supported',
               reason='The observation names the activity.', fact_ids=[fid])
    if basis:
        row['basis'] = basis
    return row


def decision(index, fid, verdict='supported'):
    return dict(index=index, fact_ids=[fid], verdict=verdict, reason='Compared the source to the line.')


@pytest.mark.parametrize('final_ok', [True, False])
def test_partial_review_repairs_only_unresolved_claims_then_isolates_one(final_ok):
    phases = []
    line = 'Led calibration, sampling and inspection.'

    def call(step, ctx):
        phases.append(step.name)
        if step == ANALYZE:
            return dict(claims=[claim(fid) for fid in FACTS])
        if step.name.endswith('_batch'):
            assert [u['claims'][0]['index'] for u in ctx['units']] == [1, 2]
            assert [u['valid_fact_ids'] for u in ctx['units']] == [['b'], ['c']]
            assert all(u['eligible_ids'] == u['valid_fact_ids'] for u in ctx['units'])
            assert ctx['cited_facts'] == [FACTS['b'], FACTS['c']]
            u, v = ctx['units']
            duplicate = dict(unit=u['unit'], decisions=[decision(1, 'b')])
            return dict(units=[duplicate, duplicate, dict(unit=v['unit'], decisions=[decision(2, 'c')])])
        if 'retry_instruction' in ctx:
            assert ctx['line'] == line and ctx['valid_fact_ids'] == ['b']
            assert ctx['cited_facts'] == [FACTS['b']] and len(ctx['claims']) == 1
            return dict(decisions=[decision(1, 'b')] if final_ok else [])
        return dict(decisions=[decision(0, 'a'), decision(1, 'b'), decision(1, 'b')])

    result = check_line(call, line, list(FACTS), FACTS, list(FACTS))
    assert phases == [ANALYZE.name, RECHECK.name, RECHECK.name + '_batch', RECHECK.name]
    assert result['verdict'] == ('supported' if final_ok else 'incomplete')
    assert result['retried_step'] == RECHECK.name
    assert [c['grounded'] for c in result['claims']] == [True, final_ok, True]


def test_valid_independent_veto_survives_incomplete_sibling():
    def call(step, ctx):
        if step == ANALYZE:
            return dict(claims=[claim('a'), claim('b')])
        assert 'retry_instruction' not in ctx
        return dict(decisions=[decision(0, 'a', 'unsupported')])

    result = check_line(call, 'Led both activities.', ['a', 'b'], FACTS, list(FACTS))
    assert result['verdict'] == 'unsupported' and result['retried_step'] is None


def test_missing_document_units_repair_separately_with_scoped_ids():
    phases = []
    units = {i: dict(line=f['quote'], cited_ids=[fid], allowed_ids=[fid]) for i, (fid, f) in enumerate(FACTS.items())}

    def call(step, ctx):
        phases.append(step.name)
        if step.name.endswith('_batch'):
            assert len(ctx['units']) == 3
            return dict(units=[dict(unit=0, claims=[dict(claim('a'), types=['plain'])])])
        assert len(ctx['valid_fact_ids']) == 1
        fid, = ctx['valid_fact_ids']
        assert ctx['cited_facts'] == [FACTS[fid]] and fid in ('b', 'c')
        return dict(claims=[dict(claim(fid), types=['plain'])])

    result = check_document(call, units, FACTS)
    assert all(r['verdict'] == 'supported' for r in result.values())
    assert phases == [ANALYZE.name + '_batch', ANALYZE.name, ANALYZE.name]


@pytest.mark.parametrize('supplied', [[], ['typo'], ['b']])
def test_repaired_proposal_ids_stay_inside_callers_scope(supplied):
    def call(step, ctx):
        assert ctx['cited_facts'] == [FACTS['a']]
        if step == ANALYZE:
            assert ctx['valid_fact_ids'] == ['a'] and 'retry_instruction' in ctx
            return dict(claims=[dict(claim('a'), types=['plain'])])
        return dict(decisions=[decision(0, 'a')])

    r = check_line(call, 'Performed calibration.', supplied, FACTS, ['a'])
    assert r['verdict'] == 'supported' and r['claims'][0]['fact_ids'] == ['a']
    assert r['claims'][0]['second_pass']['verdict'] == 'supported'


def test_cover_citation_basis_has_one_repair_before_release():
    posting = dict(FACTS['a'], id='posting', key='employer.posting')
    facts = dict(a=FACTS['a'], posting=posting)
    phases = []

    def call(step, ctx):
        phases.append(step.name)
        if step == LETTER_ANALYZE:
            c = claim('a', basis='candidate')
            if 'retry_instruction' not in ctx:
                c['fact_ids'] = ['posting']
            else:
                assert ctx['valid_fact_ids'] == ['a', 'posting'] and 'basis' in ctx['previous_response_error']
            return dict(claims=[c])
        assert ctx['cited_facts'] == [FACTS['a']]
        return dict(decisions=[decision(0, 'a')])

    r = check_line(call, 'I led calibration.', list(facts), facts, list(facts), cover_letter=True)
    assert r['verdict'] == 'supported' and r['claims'][0]['fact_ids'] == ['a']
    assert phases == [ANALYZE.name, ANALYZE.name, RECHECK.name]


def test_ambiguous_count_reaches_both_reviewers_through_resume_edit_policy():
    fact = dict(id='x', key='experience.lab.work', value='Recorded 7 bench trials.', quote='Recorded 7 bench trials.')
    line = 'Recorded seven test runs.'
    phases = []

    def call(step, ctx):
        phases.append(step)
        assert ctx['quantity_hints'] == ['7 test run'] and ctx['line'] == line
        if step == ANALYZE:
            return dict(claims=[dict(text=line, types=['plain'], fact_ids=['x'], verdict='supported', reason='Checked.')])
        return dict(decisions=[decision(0, 'x', 'unsupported')])

    r = check_line(call, line, ['x'], {'x': fact}, ['x'], edit_policy=dict(original=fact['value']))
    assert r['verdict'] == 'unsupported' and phases == [ANALYZE, RECHECK]


def test_bad_citation_does_not_erase_valid_analysis_veto():
    def call(step, ctx):
        assert step == ANALYZE and 'retry_instruction' not in ctx
        return dict(claims=[dict(claim('a'), fact_ids=['out-of-scope']),
                            dict(claim('b'), verdict='unsupported', reason='The actor changed.')])

    r = check_line(call, 'I directed all the work.', list(FACTS), FACTS, list(FACTS))
    assert r['verdict'] == 'unsupported' and r['reason'] == 'The actor changed.'


def test_malformed_decision_does_not_erase_valid_independent_veto():
    def call(step, ctx):
        if step == ANALYZE:
            return dict(claims=[claim('a'), claim('b')])
        assert 'retry_instruction' not in ctx
        return dict(decisions=[dict(index=0, fact_ids='a'), decision(1, 'b', 'unsupported')])

    r = check_line(call, 'I directed all the work.', ['a', 'b'], FACTS, list(FACTS))
    assert r['verdict'] == 'unsupported' and r['retried_step'] is None
