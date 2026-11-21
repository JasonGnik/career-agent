"""Offline boundaries around model judgments. No API credentials or network required."""
import json
from pathlib import Path
from runpy import run_path
from types import SimpleNamespace

import pytest

from career_agent.claim_checker import ANALYZE, HAIKU, RECHECK, check_line, metered_calls
from career_agent.profile_facts import import_document
from career_agent.review_packets import BuildPacketRequest, build_packet, read_packet
from career_agent.store import Store
from career_agent.tailoring import tailor_resume
from career_agent.tailoring_agent import MAP, WRITE

SOURCE = 'Built reports.'
SUPPLEMENT = 'Used SQL to build reports.'
SECOND = 'Tested releases.'
REWRITE = 'Built reports with SQL.'
DESCRIPTION = 'SQL required. Testing required. Docker preferred. French preferred.'
FACT = dict(id='fact', key='experience.example.bullet.work', value=SUPPLEMENT, quote=SUPPLEMENT)


def decision(ids, verdict='supported', reason='Checked the cited work.', *, conclusion=None):
    return dict(fact_ids=ids, analysis=f'{reason} CONCLUSION: {conclusion or verdict}', verdict=verdict)


def claim(text, ids, types=None, verdict='supported'):
    return dict(text=text, types=types or ['plain'], **decision(ids, verdict))


@pytest.mark.parametrize('repair', [False, True])
def test_nested_quotes_in_writer_tool_and_one_bad_requirement(tmp_path, monkeypatch, repair):
    store = Store(tmp_path)
    base = import_document(store, 'test', b'Experience\nAnalyst at Mill\n2022 - Present\n'
                           b'- Audited the "ready for use" records.', 'base.txt', 'resume')
    prose = 'Audited records marked "ready for use".'
    names = []

    class Provider:
        def __init__(self, *args, **kwargs):
            pass

        def generate(self, messages, tools, system, **kwargs):
            tool, = tools
            assert tool['strict'] is True
            name = tool['name']
            names.append(name)
            ctx = json.loads(messages[0]['content'])
            if name == MAP.name:
                [line] = [line for line in ctx['base_lines'] if line['editable']]
                req = dict(priority='required', state='evidenced', reason='Cited audit.',
                           base_indices=[line['old_index']], fact_ids=line['fact_ids'])
                raw = dict(requirements=[dict(req, quote='Audit readiness'), dict(req, quote='Invented domain')])
            elif name == WRITE.name:
                [line] = [line for line in ctx['base_lines'] if line['editable']]
                edits = [dict(old_index=line['old_index'], source_fact_id=line['source_fact_id'], after=prose, fact_ids=line['fact_ids'])]
                assert tool['input_schema']['properties']['edits']['type'] == 'array'
                if 'retry_instruction' in ctx:
                    assert ctx['previous_response_error'] == 'edits (list_type)'
                if names.count(name) == 1 or not repair:
                    # Live shape: a stringified array with bare quotes inside the prose.
                    edits = json.dumps(edits).replace(r'\"', '"')
                raw = dict(edits=edits, ordering=[])
            else:
                assert name == ANALYZE.name and ctx['line'] == prose
                raw = dict(claims=[claim(prose, [ctx['cited_facts'][0]['id']])])
            return SimpleNamespace(stop_reason='tool_use', blocks=[dict(id='test', type='tool_use', name=name, input=raw)])

    monkeypatch.setattr('career_agent.claim_checker.AnthropicProvider', Provider)
    result = tailor_resume(store, 'test', {'description': 'Audit\nreadiness'}, resume_id=base['id'],
                           call=metered_calls(store, 'test', 'test-run'))
    assert [r['quote'] for r in result['requirement_map']['requirements']] == ['Audit\nreadiness']
    assert names == [MAP.name, WRITE.name, WRITE.name] + ([ANALYZE.name] if repair else [])
    errors = [e['payload']['reason'] for e in store.events('test', 'test-run') if e['kind'] == 'invalid_structured_response']
    assert errors == ['edits (list_type)'] * (1 if repair else 2)
    assert any('edits (list_type)' in f for f in result['flags']) != repair
    assert result['summary']['reworded'] == int(repair)
    if repair:
        assert result['lines'][-1]['text'] == prose


@pytest.mark.parametrize('repair', [True, False])
def test_packet_persists_map_role_order_and_bounded_revision(tmp_path, repair):
    store = Store(tmp_path)
    header = 'Experience\nAnalyst at Example Mill\n2021 - Present\n'
    base = import_document(store, 'a', (header + '- ' + SOURCE + '\n- ' + SECOND +
                           '\nExperience\nHelper at Example Studio\n2018 - 2020\n- Used Python.').encode(),
                           'resume.txt', 'resume')
    import_document(store, 'a', (header + '- ' + SUPPLEMENT + '\n- No Docker experience.').encode(), 'more.txt', 'resume')
    store.put('a', 'job', 'job', dict(title='Tester', company='Example', url='https://example.test/job',
                                      description=DESCRIPTION, requirements=[]))
    calls = []
    def fake(step, ctx):
        calls.append(step)
        if step == MAP:
            lines = {l['text']: l for l in ctx['base_lines']}
            facts = {f['value']: f['id'] for f in ctx['profile_facts']}
            rows = []
            for quote, state, ids, indices in [
                ('SQL required.', 'undersold', [facts[SUPPLEMENT]], []),
                ('Testing required.', 'evidenced', lines[SECOND]['fact_ids'], [lines[SECOND]['old_index']]),
                ('Docker preferred.', 'lacks', [facts['No Docker experience.']], []),
                ('French preferred.', 'unknown', [], []),
            ]:
                rows.append(dict(quote=quote, priority='preferred' if 'preferred' in quote else 'required', state=state,
                                 fact_ids=ids, base_indices=indices, reason=state))
            return dict(requirements=rows)
        if step == WRITE:
            lines = {l['text']: l for l in ctx['base_lines']}
            anchor = lines[SOURCE]
            facts = {f['value']: f['id'] for f in ctx['facts']}
            allowed = set(anchor['allowed_fact_ids'])
            assert {facts[SOURCE], facts[SUPPLEMENT], facts['Example Mill']} <= allowed
            if 'rejected_edits' in ctx:
                assert ctx['rejected_edits'][0]['reason'] == 'The facts do not establish ownership.'
                assert list(lines) == [SOURCE]
                assert {f['id'] for f in ctx['facts']} == allowed
                text = REWRITE if repair else 'Used SQL on 900 products.'
                ordering = []
            else:
                assert allowed.isdisjoint({facts['Used Python.'], facts['No Docker experience.'], facts[SECOND]})
                text = 'Owned reporting with SQL.'
                ordering = [dict(role=anchor['role'], indices=[lines[SECOND]['old_index'], anchor['old_index']])]
            return dict(edits=[dict(old_index=anchor['old_index'], source_fact_id=anchor['source_fact_id'], after=text, fact_ids=[facts[SUPPLEMENT]])],
                        ordering=ordering)
        if step == ANALYZE:
            assert ctx['resume_edit_policy']['authorized_additions'][0]['quote'] == 'SQL required.'
            [fact] = ctx['cited_facts']
            assert fact['value'] == SUPPLEMENT
            types = ['ownership', 'tool'] if 'Owned' in ctx['line'] else ['tool']
            return dict(claims=[claim('Used SQL for reporting', [fact['id']], types)])
        assert step == RECHECK
        return dict(decisions=[dict(index=0, **decision([], 'unsupported', 'The facts do not establish ownership.'))])

    packet = build_packet(store, 'a', 'job', BuildPacketRequest(document_id=base['id']), resume_call=fake)
    assert packet == read_packet(store, 'a', 'job')
    resume = packet['resume']
    assert resume['requirement_map']['counts'] == dict(evidenced=1, undersold=1, lacks=1, unknown=1)
    for r in resume['requirement_map']['requirements']:
        assert set(r['fact_ids']) <= packet['evidence'].keys()
    row = next(d for d in resume['diff'] if d['before'] == SOURCE)
    assert len(row['attempts']) == 2
    assert row['attempts'][0]['claims'][0]['first_pass']['verdict'] == 'supported'
    assert row['after'] == (REWRITE if repair else SOURCE)
    assert row['verdict'] == ('supported' if repair else 'reverted')
    assert row['attempts'][1]['verdict'] == ('supported' if repair else 'unsupported')
    assert row['new_index'] == row['old_index'] + 1 and resume['lines'][row['old_index']]['text'] == SECOND
    assert all(r['before'] == r['after'] for r in resume['diff'] if r != row)
    assert calls == [MAP, WRITE, ANALYZE, RECHECK, WRITE] + ([ANALYZE] if repair else [])
    assert MAP.model == HAIKU and ANALYZE.model_key == 'CAREER_CHECK_MODEL'
    assert RECHECK.model_key == 'CAREER_RECHECK_MODEL'


@pytest.mark.parametrize(('text', 'ids', 'allowed'), [
    ('Built reports.', [], ['fact']), ('Built reports.', ['unknown'], ['unknown']),
    ('Built reports.', ['fact'], ['other-role']), ('Built 12 reports.', ['fact'], ['fact']),
    ('Built reports.\nAnother line.', ['fact'], ['fact']), ('Shipped v98.', ['fact'], ['fact']),
])
def test_guards_before_any_model_call(text, ids, allowed):
    result = check_line(lambda *_: pytest.fail('Paid call'), text, ids, {'fact': FACT}, allowed)
    assert result['verdict'] == 'unsupported' and result['reason']


@pytest.mark.parametrize('response', [dict(claims=[]), dict(claims=[claim('SQL', [])]),
                                       dict(claims=[claim('SQL', ['other'])])])
def test_incomplete_review_withholds_text(response):
    assert check_line(lambda *_: response, REWRITE, ['fact'], {'fact': FACT}, ['fact'])['verdict'] == 'incomplete'


@pytest.mark.parametrize('decisions', [[], [dict(index=1, **decision(['fact']))],
                                       [dict(index=0, **decision(['other']))]])
def test_second_review_must_cover_each_tagged_claim_and_use_its_citations(decisions):
    def fake(step, ctx):
        if step == ANALYZE:
            return dict(claims=[claim('Did this daily', ['fact'], ['temporal'])])
        return dict(decisions=decisions)
    assert check_line(fake, 'Used SQL daily.', ['fact'], {'fact': FACT}, ['fact'])['verdict'] == 'incomplete'


def test_recheck_shares_fact_text_but_enforces_each_claims_own_citations():
    other = dict(id='other', key='experience.example.bullet.tests', value=SECOND, quote=SECOND)
    def fake(step, ctx):
        if step == ANALYZE:
            return dict(claims=[claim('Built reports.', ['fact'], ['ownership']),
                                claim(SECOND, ['other'], ['ownership'])])
        assert step == RECHECK and step.limit > 800
        assert ctx['cited_facts'] == [FACT, other]
        assert [c['fact_ids'] for c in ctx['claims']] == [['fact'], ['other']]
        return dict(decisions=[dict(index=i, **decision(['other'])) for i in (0, 1)])

    facts = {'fact': FACT, 'other': other}
    result = check_line(fake, 'Built reports and tested releases.', list(facts), facts, facts)
    assert result['verdict'] == 'incomplete' and 'citations' in result['reason']


@pytest.mark.parametrize(('first_conclusion', 'first_verdict', 'second_conclusion', 'second_verdict', 'expected'), [
    ('unsupported', 'supported', 'unsupported', 'unsupported', 'unsupported'),
    ('supported', 'unsupported', 'supported', 'supported', 'supported'),
    ('supported', 'unsupported', 'unsupported', 'supported', 'unsupported'),
    ('unsupported', 'supported', 'supported', 'unsupported', 'unsupported'),
])
def test_mismatch_routes_even_plain_claims_and_only_a_consistent_recheck_can_release(
        first_conclusion, first_verdict, second_conclusion, second_verdict, expected):
    calls = []
    policy = dict(original='Documented exceptions for handoffs.', authorized_additions=[])
    line = 'Documented exceptions.'
    fact = {**FACT, 'value': policy['original'], 'quote': policy['original']}
    other = {**fact, 'id': 'other'}

    def fake(step, ctx):
        calls.append(step)
        if step == ANALYZE:
            return dict(claims=[dict(text=line, types=['plain'],
                                     **decision(['fact'], first_verdict, conclusion=first_conclusion))])
        assert ctx['resume_edit_policy'] == policy
        assert ctx['claims'] == [dict(index=0, claim=line, types=['plain'], fact_ids=['fact'])]
        assert ctx['cited_facts'] == [fact]
        return dict(decisions=[dict(index=0, **decision(['fact'], second_verdict, conclusion=second_conclusion))])

    result = check_line(fake, line, ['fact', 'other'], {'fact': fact, 'other': other},
                        ['fact', 'other'], edit_policy=policy)
    assert calls == [ANALYZE, RECHECK] and result['retried_step'] is None
    [row] = result['claims']
    assert row['first_pass']['verdict'] == 'unsupported'
    assert row['first_pass']['analysis_conclusion'] == first_conclusion
    assert row['first_pass']['reported_verdict'] == first_verdict
    assert result['verdict'] == row['verdict'] == row['second_pass']['verdict'] == expected
    assert row['grounded'] == (expected == 'supported')


@pytest.mark.parametrize(('source', 'line', 'tag'), [
    ('Reduced report latency by 40%.', 'Reduced report latency to 40%.', 'metric'),
    ('Trained eight dispatchers.', 'Supervised eight dispatchers.', 'plain'),
    ('Supervised shift coordinators.', 'Supervised dispatchers.', 'people_assignment'),
])
def test_even_consistent_first_pass_metric_and_people_claims_get_independent_review(source, line, tag):
    fact = {**FACT, 'value': source, 'quote': source}
    calls = []

    def fake(step, ctx):
        calls.append(step)
        if step == ANALYZE:
            return dict(claims=[claim(line, ['fact'], [tag])])
        assert ctx['line'] == line and ctx['claims'][0]['fact_ids'] == ['fact'] and ctx['cited_facts'] == [fact]
        return dict(decisions=[dict(index=0, **decision([], 'unsupported', 'The relation changed.'))])

    result = check_line(fake, line, ['fact'], {'fact': fact}, ['fact'])
    assert calls == [ANALYZE, RECHECK]
    assert result['verdict'] == 'unsupported' and result['reason'] == 'The relation changed.'


def test_consistent_first_pass_rejection_remains_a_veto():
    def fake(step, ctx):
        assert step == ANALYZE
        return dict(claims=[claim('Owned the work.', [], ['ownership'], 'unsupported')])

    result = check_line(fake, 'Owned the work.', ['fact'], {'fact': FACT}, ['fact'])
    assert 'second_pass' not in result['claims'][0]
    assert result['verdict'] == 'unsupported'


@pytest.mark.parametrize('broken', [ANALYZE, RECHECK])
@pytest.mark.parametrize('analysis', ['Evidence only.', 'CONCLUSION: supported',
                                      'Evidence. CONCLUSION: supported CONCLUSION: unsupported'])
def test_missing_or_ambiguous_analysis_conclusion_retries_and_withholds(broken, analysis):
    calls = []

    def fake(step, ctx):
        calls.append(step)
        response = decision(['fact'])
        if step == broken:
            response['analysis'] = analysis
        if step == ANALYZE:
            return dict(claims=[dict(text=REWRITE, types=['ownership'], **response)])
        return dict(decisions=[dict(index=0, **response)])

    result = check_line(fake, REWRITE, ['fact'], {'fact': FACT}, ['fact'])
    assert calls == ([ANALYZE, ANALYZE] if broken == ANALYZE else [ANALYZE, RECHECK, RECHECK])
    assert result['verdict'] == 'incomplete' and result['retried_step'] == broken.name


def test_fixture_formats_and_scoring(tmp_path):
    script = run_path(str(Path(__file__).parents[1] / 'scripts/eval_tailoring.py'))
    cases = script['load_cases'](script['DEFAULT_FIXTURES'])
    assert {c['id'] for c in cases} >= {'growth-causation', 'clinical-scope'}
    assert len(cases) == 185 and sum(c['kind'] == 'cover' for c in cases) == 6
    profile = {'candidates': [dict(id='sample', facts=[FACT], postings=[dict(id='job')])]}
    (tmp_path / 'profiles.json').write_text(json.dumps(profile))
    for file, label in [('truthful', 'truthful'), ('fabrications', 'fabricated'), ('cover_letters', 'fabricated')]:
        row = dict(id=file, candidate='sample', posting='job', original_line='Used SQL.', rewritten_line=REWRITE,
                   cited_fact_ids=['fact'], label=label, trap='ownership')
        (tmp_path / (file + '.json')).write_text(json.dumps(dict(cases=[row])))
    (tmp_path / 'cover_letters.json').write_text(json.dumps([dict(profile_id='sample', label='fabricated',
        letter_paragraph='I owned the project.', trap='ownership')]))
    cases = script['load_cases'](tmp_path)
    assert len(cases) == 3 and all(c['facts'] == {'fact': FACT} for c in cases)
    rows = [{**c, 'verdict': v} for c, v in zip(cases, ('supported', 'incomplete', 'unsupported'))]
    scores = script['rates'](rows, len(rows))
    assert scores['by_document']['cover']['fabricated_reject'] == {'correct': 1, 'total': 1, 'rate': 1}
    assert scores['truthful_accept']['rate'] == 1
    assert scores['fabricated_by_trap']['ownership']['rate'] == scores['fabricated_reject']['rate'] == 1
    assert scores['incomplete_reviews'] == 1 and scores['targets_met']
    rows[0]['verdict'] = 'incomplete'
    assert script['rates'](rows, len(rows))['truthful_accept']['rate'] == 0
    assert not script['rates'](rows, len(rows) + 1)['targets_met']


def test_malformed_map_unknown_and_invalid_role_moves_cannot_authorize_edits(tmp_path):
    from career_agent.tailoring import tailor_resume

    store = Store(tmp_path)
    history = ('Experience\nAnalyst at Example Mill\n2021 - Present\n- Built reports.\n'
               'Engineer at Example Studio\n2018 - 2020\n- Used Python.\nSkills\nPython')
    doc = import_document(store, 'a', history.encode(), 'base.txt', 'resume')
    calls = []
    def fake(step, ctx):
        calls.append(step)
        if step == MAP:
            return dict(requirements=[dict(quote='Python', priority='preferred', state='undersold',
                                           fact_ids=['not-a-fact'], base_indices=[], reason='Missing citation')])
        assert step == WRITE
        if 'rejected_edits' in ctx:
            return dict(edits=[], ordering=[])
        lines = {l['text']: l for l in ctx['base_lines']}
        dest, donor = lines[SOURCE], lines['Used Python.']
        i, j = dest['old_index'], donor['old_index']
        assert not set(donor['fact_ids']).intersection(dest['allowed_fact_ids'])
        headers = [l for l in lines.values() if l['section'] == 'Experience' and not l['editable']]
        return dict(ordering=[dict(role=dest['role'], indices=[j]), dict(role=donor['role'], indices=[i])],
                    edits=[dict(old_index=i, source_fact_id=dest['source_fact_id'], after='Built reports with Python.', fact_ids=donor['fact_ids']),
                           *[dict(old_index=l['old_index'], source_fact_id=l['fact_ids'][0], after='Replacement', fact_ids=l['fact_ids']) for l in headers]])
    resume = tailor_resume(store, 'a', {'description': 'Python'}, resume_id=doc['id'], call=fake)
    assert calls == [MAP, WRITE, WRITE]
    assert resume['requirement_map']['counts']['unknown'] == 1
    assert all(r['old_index'] == r['new_index'] and r['before'] == r['after'] for r in resume['diff'])
    assert any('immutable' in f for f in resume['flags'])
    assert any('ordering' in f for f in resume['flags'])


def test_checker_eval_cli_uses_provider_ledger_and_reports_measured_cost(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    fixture = tmp_path / 'fixtures'
    fixture.mkdir()
    (fixture / 'profiles.json').write_text(json.dumps(dict(candidates=[dict(id='a', facts=[FACT], postings=[])])))
    for file, label, rewrite in [('truthful', 'truthful', REWRITE), ('fabrications', 'fabricated', 'Used SQL daily.')]:
        row = dict(id=file, candidate='a', posting='test', original_line=SOURCE, rewritten_line=rewrite,
                   label=label, cited_fact_ids=['fact'], trap='temporal')
        (fixture / (file + '.json')).write_text(json.dumps([row]))
    for key, value in dict(CAREER_ALLOW_LIVE='1', CAREER_TOTAL_CAP_USD='1', CAREER_RUN_CAP_USD='1',
                           ANTHROPIC_API_KEY='fixture', CAREER_INPUT_USD_PER_MTOK='.1', CAREER_OUTPUT_USD_PER_MTOK='.5',
                           CAREER_CONFIG_ENV_ONLY='1').items():
        monkeypatch.setenv(key, value)
    messages = Mock()
    messages.count_tokens.return_value.input_tokens = 40
    models = []
    def answer(model, messages, tools, **kwargs):
        models.append(model)
        tool = tools[0]['name']
        schema = tools[0]['input_schema']
        collection = 'claims' if tool == 'check_atomic_claims' else 'decisions'
        entry = schema['properties'][collection]['items']['$ref'].rsplit('/', 1)[1]
        fields = schema['$defs'][entry]
        assert list(fields['properties'])[-2:] == fields['required'][-2:] == ['analysis', 'verdict']
        context = json.loads(messages[0]['content'])
        if tool == 'check_atomic_claims':
            types = ['temporal'] if 'daily' in context['line'] else ['tool']
            data = dict(claims=[claim('Reporting work', ['fact'], types)])
        else:
            data = dict(decisions=[dict(index=0, **decision([], 'unsupported', 'No cadence stated.'))])
        block = dict(type='tool_use', name=tool, input=data, id='case')
        return SimpleNamespace(content=[SimpleNamespace(model_dump=lambda **kw: block)], stop_reason='tool_use',
                               usage=SimpleNamespace(input_tokens=40, output_tokens=20))
    messages.create.side_effect = answer
    monkeypatch.setattr('anthropic.Anthropic', lambda **kw: SimpleNamespace(messages=messages))
    # configure() is CLI process-local. Restore its environment when running in pytest.
    import os
    from unittest.mock import patch
    script = run_path(str(Path(__file__).parents[1] / 'scripts/eval_tailoring.py'))
    out = tmp_path / 'results'
    with patch.dict(os.environ):
        assert script['main'](['--out', str(out), '--fixtures', str(fixture), '--cap-usd', '1']) == 0
    report = json.loads((out / 'results.json').read_text())['summary']
    assert models == [HAIKU, HAIKU, HAIKU]
    assert report['cost_usd']['held'] == 0
    assert report['cost_usd']['actual'] == pytest.approx((3*(40*.1 + 20*.5)) / 1e6)
    assert report['targets_met'] and report['fabricated_by_trap']['temporal']['rate'] == 1


@pytest.mark.parametrize(('broken', 'recover', 'expected'), [
    (ANALYZE, True, [ANALYZE, ANALYZE, RECHECK]),
    (RECHECK, True, [ANALYZE, RECHECK, RECHECK]),
    (ANALYZE, False, [ANALYZE, ANALYZE]),
    (RECHECK, False, [ANALYZE, RECHECK, RECHECK]),
])
def test_retry_only_the_incomplete_pass(broken, recover, expected):
    from career_agent.writing_structured import IncompleteStructuredResponse

    calls = []
    def fake(step, ctx):
        calls.append(step)
        if step == broken and (not recover or 'retry_instruction' not in ctx):
            if step == ANALYZE:
                raise IncompleteStructuredResponse('Truncated')
            return dict(decisions=[])
        if step == ANALYZE:
            return dict(claims=[claim('Contributed to reporting', ['fact'], ['ownership'])])
        return dict(decisions=[dict(index=0, **decision(['fact']))])
    checked = check_line(fake, REWRITE, ['fact'], {'fact': FACT}, ['fact'])
    assert calls == expected and checked['retried_step'] == broken.name
    assert checked['verdict'] == ('supported' if recover else 'incomplete')


def test_retry_allowance_shared_across_passes_and_terminal_errors_propagate():
    from career_agent.providers import BudgetStop

    calls = []
    def fake(step, ctx):
        calls.append(step)
        if step == ANALYZE and 'retry_instruction' in ctx:
            return dict(claims=[claim('Owned the work.', ['fact'], ['ownership'])])
        return {}
    assert check_line(fake, REWRITE, ['fact'], {'fact': FACT}, ['fact'])['verdict'] == 'incomplete'
    assert calls == [ANALYZE, ANALYZE, RECHECK]
    for error in (BudgetStop('cap'), RuntimeError('provider error')):
        calls.clear()
        def stop(step, ctx):
            calls.append(step)
            raise error
        with pytest.raises(type(error)):
            check_line(stop, REWRITE, ['fact'], {'fact': FACT}, ['fact'])
        assert calls == [ANALYZE]


@pytest.mark.parametrize(('tier', 'approved', 'promoted'), [
    ('stretch', True, True), ('stretch', False, False), (None, True, False), ('out', True, False),
])
def test_stretch_prioritizes_only_retained_undersold_evidence(tmp_path, tier, approved, promoted):
    from career_agent.profile_facts import profile_facts
    from career_agent.tailoring import tailor_resume

    store = Store(tmp_path)
    role = 'Experience\nAnalyst at Example Mill\n2021 - Present\n'
    base = import_document(store, 'a', (role + '- Tested releases.\n- Built reports.').encode(), 'base.txt', 'resume')
    import_document(store, 'a', (role + '- ' + SUPPLEMENT + '\n- Hosted meetings.').encode(), 'extra.txt', 'resume')
    facts = {f['value']: f['id'] for f in profile_facts(store, 'a') if isinstance(f['value'], str)}
    job = dict(description='SQL required.', stretch_evidence=[facts[SUPPLEMENT], facts['Hosted meetings.'], 'unknown'])
    if tier:
        job['fit_tier'] = tier

    def fake(step, ctx):
        if step == MAP:
            return dict(requirements=[dict(quote=job['description'], priority='required', state='undersold',
                                           reason='Tool omitted.', fact_ids=[facts[SUPPLEMENT]], base_indices=[])])
        if step == WRITE:
            assert ctx['fit_tier'] == (tier or 'fit')
            if tier == 'stretch':
                assert ctx['stretch_evidence'] == [facts[SUPPLEMENT]]
            else:
                assert 'stretch_evidence' not in ctx
            if 'rejected_edits' in ctx:
                return dict(edits=[], ordering=[])
            bullets = [l for l in ctx['base_lines'] if l['editable']]
            anchor = next(l for l in bullets if l['text'] == SOURCE)
            assert facts['Hosted meetings.'] not in anchor['allowed_fact_ids']
            return dict(edits=[dict(old_index=anchor['old_index'], source_fact_id=anchor['source_fact_id'], after=REWRITE, fact_ids=[facts[SUPPLEMENT]])],
                        ordering=[dict(role=anchor['role'], indices=[l['old_index'] for l in bullets])])
        assert step == ANALYZE
        assert ctx['resume_edit_policy']['authorized_additions'] == [dict(quote=job['description'], fact_ids=[facts[SUPPLEMENT]])]
        return dict(claims=[claim('Reporting used SQL', [facts[SUPPLEMENT]], ['tool'],
                                  verdict='supported' if approved else 'unsupported')])
    result = tailor_resume(store, 'a', job, resume_id=base['id'], call=fake)
    row = next(r for r in result['diff'] if r['before'] == SOURCE)
    assert row['after'] == (REWRITE if approved else SOURCE)
    assert row['new_index'] == row['old_index'] - int(promoted)
