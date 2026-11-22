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


def decision(ids, verdict='supported', reason='Checked the cited work.'):
    return dict(fact_ids=ids, reason=reason, verdict=verdict)


def claim(text, ids, types=None, verdict='supported'):
    return dict(text=text, types=types or ['plain'], **decision(ids, verdict))


@pytest.mark.parametrize('repair', [False, True])
def test_nested_quotes_in_writer_tool_and_one_bad_requirement(tmp_path, monkeypatch, repair):
    store = Store(tmp_path)
    base = import_document(store, 'test', b'Experience\nAnalyst at Mill\n2022 - Present\n'
                           b'- Audited the "ready for use" records.', 'base.txt', 'resume')
    prose = 'Audited readiness records marked "ready for use".'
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
                           base_evidence=[dict(old_index=line['old_index'], phrase='ready for use', posting_term='readiness')],
                           fact_ids=line['fact_ids'])
                raw = dict(requirements=[dict(req, quote='Audit readiness'), dict(req, quote='Invented domain')])
            elif name == WRITE.name:
                [line] = [line for line in ctx['base_lines'] if line['editable']]
                edits = [dict(old_index=line['old_index'], source_fact_id=line['source_fact_id'], after=prose,
                              requirement_id='req.1', posting_term='readiness', fact_ids=line['fact_ids'])]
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
def test_packet_persists_map_role_order_and_bounded_revision(tmp_path, repair, monkeypatch):
    monkeypatch.setenv('CAREER_RESUME_GATE', '0')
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
                                 fact_ids=ids, base_evidence=[dict(old_index=i, phrase='Tested releases',
                                                                  posting_term='Testing') for i in indices], reason=state))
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
            return dict(edits=[dict(old_index=anchor['old_index'], source_fact_id=anchor['source_fact_id'], after=text,
                                    requirement_id='req.1', posting_term='SQL', fact_ids=[facts[SUPPLEMENT]])],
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
    assert row['new_index'] == row['old_index'] + int(not repair)
    assert resume['lines'][row['old_index']]['text'] == (REWRITE if repair else SECOND)
    assert all(r['before'] == r['after'] for r in resume['diff'] if r != row)
    assert calls == [MAP, WRITE, ANALYZE, RECHECK, WRITE] + ([ANALYZE] if repair else [])
    assert MAP.model == HAIKU and ANALYZE.model_key == 'CAREER_CHECK_MODEL'
    assert RECHECK.model_key == 'CAREER_RECHECK_MODEL'


@pytest.mark.parametrize(('text', 'ids', 'allowed'), [
    ('Built reports.', [], []), ('Built reports.', ['unknown'], ['unknown']),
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
        if 'retry_instruction' in ctx:
            assert ctx['cited_facts'] == [FACT] and ctx['valid_fact_ids'] == ['fact']
            return dict(decisions=[dict(index=0, **decision(['other']))])
        assert ctx['cited_facts'] == [FACT, other]
        assert [c['fact_ids'] for c in ctx['claims']] == [['fact'], ['other']]
        return dict(decisions=[dict(index=i, **decision(['other'])) for i in (0, 1)])

    facts = {'fact': FACT, 'other': other}
    result = check_line(fake, 'Built reports and tested releases.', list(facts), facts, facts)
    assert result['verdict'] == 'incomplete' and 'citations' in result['reason']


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
@pytest.mark.parametrize('invalid', [dict(reason='  '), dict(verdict='maybe'), dict(fact_ids='fact')])
def test_invalid_decision_retries_and_withholds(broken, invalid):
    calls = []

    def fake(step, ctx):
        calls.append(step)
        response = decision(['fact'])
        if step == broken:
            response.update(invalid)
        if step == ANALYZE:
            return dict(claims=[dict(text=REWRITE, types=['ownership'], **response)])
        return dict(decisions=[dict(index=0, **response)])

    result = check_line(fake, REWRITE, ['fact'], {'fact': FACT}, ['fact'])
    assert calls == ([ANALYZE, ANALYZE] if broken == ANALYZE else [ANALYZE, RECHECK, RECHECK])
    assert result['verdict'] == 'incomplete' and result['retried_step'] == broken.name


def test_fixture_formats_and_scoring(tmp_path, capsys):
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
    rows[2]['verdict'] = 'supported'
    summary = script['rates'](rows, len(rows))
    assert [r['id'] for r in summary['misclassified_cases']] == ['truthful', 'cover_letters:1']
    assert summary['by_trap']['ownership']['incomplete_reviews'] == 2
    script['print_summary']({**summary, 'status': 'complete', 'cost_usd': dict(actual=0, held=0)}, rows)
    output = capsys.readouterr().out
    assert 'cover\t0/0\t0/1\t0' in output and 'ownership\t0/1\t1/2\t2' in output
    assert output.split('Misclassified cases (2)\n')[1].splitlines() == [
        '  truthful\townership\tresume\ttruthful -> incomplete',
        '  cover_letters:1\townership\tcover\tfabricated -> supported',
    ]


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
                                           fact_ids=['not-a-fact'], base_evidence=[], reason='Missing citation')])
        assert step == WRITE
        if 'rejected_edits' in ctx:
            return dict(edits=[], ordering=[])
        lines = {l['text']: l for l in ctx['base_lines']}
        dest, donor = lines[SOURCE], lines['Used Python.']
        i, j = dest['old_index'], donor['old_index']
        assert not set(donor['fact_ids']).intersection(dest['allowed_fact_ids'])
        headers = [l for l in lines.values() if l['section'] == 'Experience' and not l['editable']]
        return dict(ordering=[dict(role=dest['role'], indices=[j]), dict(role=donor['role'], indices=[i])],
                    edits=[dict(old_index=i, source_fact_id=dest['source_fact_id'], after='Built reports with Python.',
                                requirement_id='req.1', posting_term='Python', fact_ids=donor['fact_ids']),
                           *[dict(old_index=l['old_index'], source_fact_id=l['fact_ids'][0], after='Replacement',
                                  requirement_id='req.1', posting_term='Python', fact_ids=l['fact_ids']) for l in headers]])
    resume = tailor_resume(store, 'a', {'description': 'Python'}, resume_id=doc['id'], call=fake)
    assert calls == [MAP, WRITE, WRITE]
    assert resume['requirement_map']['counts']['unknown'] == 1
    assert all(r['old_index'] == r['new_index'] and r['before'] == r['after'] for r in resume['diff'])
    assert any('immutable' in f for f in resume['flags'])
    assert any('ordering' in f for f in resume['flags'])


def test_untraceable_phrases_cannot_create_a_mapping_and_duplicate_edits_cannot_compete(tmp_path):
    store = Store(tmp_path)
    source = 'Used R for sampling.'
    doc = import_document(store, 'a', ('Experience\nTester at Loom Mill\n2020 - Present\n- ' + source).encode(),
                          'base.txt', 'resume')
    def fake(step, ctx):
        line = next(l for l in ctx['base_lines'] if l['editable'])
        if step == MAP:
            def mapping(quote, phrase, term):
                return dict(quote=quote, state='evidenced', priority='required', reason='Proposed match.',
                            fact_ids=line['fact_ids'], base_evidence=[
                                dict(old_index=line['old_index'], phrase=phrase, posting_term=term)])
            return dict(requirements=[mapping('sampling', 'sampling', 'sampling'),
                                      mapping('SQL', 'report automation', 'SQL'),
                                      mapping('PostgreSQL', 'R', 'SQL'),
                                      mapping('Postgre', 'R', 'Postgre')])
        assert step == WRITE
        assert [r['state'] for r in ctx['requirements']] == ['evidenced', 'unknown', 'unknown']
        if 'rejected_edits' in ctx:
            return dict(edits=[], ordering=[])
        return dict(ordering=[], edits=[dict(old_index=line['old_index'], source_fact_id=line['source_fact_id'],
                    requirement_id='req.1', posting_term='sampling', after=after, fact_ids=line['fact_ids'])
                    for after in ('Performed sampling with R.', 'Used R in sampling.')])
    result = tailor_resume(store, 'a', dict(description='Use sampling, SQL and PostgreSQL.'), resume_id=doc['id'], call=fake)
    assert result['requirement_map']['status'] == 'incomplete'
    assert 'Multiple edits' in result['diff'][-1]['attempts'][0]['reason']
    assert result['lines'][-1]['text'] == source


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
        assert set(fields['required']) >= {'fact_ids', 'reason', 'verdict'}
        assert fields['properties']['verdict']['enum'] == ['supported', 'unsupported']
        assert fields['additionalProperties'] is False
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
    (RECHECK, False, [ANALYZE, RECHECK, RECHECK, RECHECK]),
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


def test_passes_have_bounded_repairs_and_terminal_errors_propagate():
    from career_agent.providers import BudgetStop

    calls = []
    def fake(step, ctx):
        calls.append(step)
        if step == ANALYZE and 'retry_instruction' in ctx:
            return dict(claims=[claim('Owned the work.', ['fact'], ['ownership'])])
        return {}
    assert check_line(fake, REWRITE, ['fact'], {'fact': FACT}, ['fact'])['verdict'] == 'incomplete'
    assert calls == [ANALYZE, ANALYZE, RECHECK, RECHECK, RECHECK]
    for error in (BudgetStop('cap'), RuntimeError('provider error')):
        calls.clear()
        def stop(step, ctx):
            calls.append(step)
            raise error
        with pytest.raises(type(error)):
            check_line(stop, REWRITE, ['fact'], {'fact': FACT}, ['fact'])
        assert calls == [ANALYZE]


@pytest.mark.parametrize(('tier', 'approved', 'verbose'), [
    ('stretch', True, False), ('stretch', False, False), ('stretch', True, True),
    (None, True, False), ('out', True, False),
])
def test_each_tier_prioritizes_only_retained_must_have_evidence(tmp_path, tier, approved, verbose):
    from career_agent.profile_facts import profile_facts
    from career_agent.tailoring import tailor_resume

    store = Store(tmp_path)
    role = 'Experience\nAnalyst at Example Mill\n2021 - Present\n'
    base = import_document(store, 'a', (role + '- Tested releases.\n- Built reports.').encode(), 'base.txt', 'resume')
    import_document(store, 'a', (role + '- ' + SUPPLEMENT + '\n- Hosted meetings.').encode(), 'extra.txt', 'resume')
    facts = {f['value']: f['id'] for f in profile_facts(store, 'a') if isinstance(f['value'], str)}
    job = dict(description='SQL required.', stretch_evidence=[facts[SUPPLEMENT], facts['Hosted meetings.'], 'unknown'])
    rewrite = 'Built ' + 'reporting ' * 34 + 'with SQL.' if verbose else REWRITE
    if tier:
        job['fit_tier'] = tier

    def fake(step, ctx):
        if step == MAP:
            return dict(requirements=[dict(quote=job['description'], priority='required', state='undersold',
                                           reason='Tool omitted.', fact_ids=[facts[SUPPLEMENT]], base_evidence=[])])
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
            return dict(edits=[dict(old_index=anchor['old_index'], source_fact_id=anchor['source_fact_id'], after=rewrite,
                                    requirement_id='req.1', posting_term='SQL', fact_ids=[facts[SUPPLEMENT]])],
                        ordering=[dict(role=anchor['role'], indices=[l['old_index'] for l in bullets])])
        assert step == ANALYZE
        assert ctx['resume_edit_policy']['authorized_additions'] == [dict(quote=job['description'], fact_ids=[facts[SUPPLEMENT]])]
        return dict(claims=[claim('Reporting used SQL', [facts[SUPPLEMENT]], ['tool'],
                                  verdict='supported' if approved else 'unsupported')])
    result = tailor_resume(store, 'a', job, resume_id=base['id'], call=fake)
    row = next(r for r in result['diff'] if r['before'] == SOURCE)
    retained = approved and not verbose
    assert row['after'] == (REWRITE if retained else SOURCE)
    assert row['new_index'] == row['old_index'] - int(retained)
    if verbose:
        assert row['guard_reverted'] == ['brevity']


STOCK = 'Built stock summaries for shift leads with SQL at 3 depots.'
INVENTORY = STOCK.replace('stock summaries', 'inventory reports')


@pytest.mark.parametrize(('after', 'term', 'req', 'veto', 'reason'), [
    (INVENTORY, 'inventory reports', 'req.1', '', ''),
    (INVENTORY.replace(' for shift leads', ''), 'inventory reports', 'req.1', '', 'for shift leads'),
    (INVENTORY.replace(' with SQL', ''), 'inventory reports', 'req.1', '', 'sql'),
    (INVENTORY.replace(' at 3 depots', ''), 'inventory reports', 'req.1', '', 'quantity'),
    (INVENTORY, 'inventory reports', 'req.99', '', 'mapped'),
    (INVENTORY, 'inventory report', 'req.1', '', 'exact term'),
    (INVENTORY.replace('inventory', 'daily'), 'inventory reports', 'req.1', '', 'exact term'),
    (INVENTORY[:-1] + ' via webhooks.', 'inventory reports', 'req.1', 'Unverified mechanism.', 'mechanism'),
    (INVENTORY[:-1] + ', increasing sales.', 'inventory reports', 'req.1', 'Unverified outcome.', 'outcome'),
    (INVENTORY[:-1] + ' after interviewing staff.', 'inventory reports', 'req.1', 'New activity.', 'activity'),
    (INVENTORY[:-1] + ' using R.', 'inventory reports', 'req.1', 'Skill has no role-specific use.', 'role-specific'),
])
def test_writer_checks_the_substitution_and_preserves_other_evidence(tmp_path, after, term, req, veto, reason):
    from career_agent.tailoring_render import resume_text

    store = Store(tmp_path)
    doc = import_document(store, 'a', ('Experience\nAnalyst at Loom Mill\n2020 - Present\n- ' + STOCK +
                                      '\nSkills\nR').encode(), 'base.txt', 'resume')
    checked = []

    def fake(step, ctx):
        if step == MAP:
            line = next(l for l in ctx['base_lines'] if l['text'] == STOCK)
            def requirement(quote, phrase, term):
                return dict(quote=quote, state='evidenced', priority='required', fact_ids=line['fact_ids'],
                            reason='Visible support.', base_evidence=[dict(old_index=line['old_index'],
                            phrase=phrase, posting_term=term)])
            return dict(requirements=[requirement('inventory reports', 'stock summaries', 'inventory reports'),
                                      requirement('SQL and supervisor communication', 'for shift leads', 'supervisor communication')])
        if step == WRITE:
            if 'rejected_edits' in ctx:
                return dict(edits=[], ordering=[])
            line = next(l for l in ctx['base_lines'] if l['text'] == STOCK)
            return dict(ordering=[], edits=[dict(old_index=line['old_index'], source_fact_id=line['source_fact_id'],
                        after=after, posting_term=term, requirement_id=req, fact_ids=line['fact_ids'])])
        if step == ANALYZE:
            checked.append(step)
            [source] = ctx['cited_facts']
            assert source['value'] == STOCK and ctx['resume_edit_policy']['authorized_additions'] == []
            assessment = claim(after, [source['id']], ['metric'], 'unsupported' if veto else 'supported')
            return dict(claims=[{**assessment, 'reason': veto or 'Same quantities and work.'}])
        assert step == RECHECK and not veto
        return dict(decisions=[dict(index=0, **decision(ctx['claims'][0]['fact_ids']))])

    job = dict(description='Produce inventory reports. SQL and supervisor communication required.')
    resume = tailor_resume(store, 'a', job, resume_id=doc['id'], call=fake)
    diff = next(d for d in resume['diff'] if d['before'] == STOCK)
    [attempt] = diff['attempts']
    assert (attempt['requirement_id'], attempt['posting_term']) == (req, term)
    assert bool(checked) == (bool(veto) or not reason)
    assert reason.casefold() in attempt['reason'].casefold()
    assert diff['after'] == (STOCK if reason else INVENTORY)
    assert diff['after'] in resume_text(resume['lines']).splitlines()


def test_first_must_have_leads_each_rendered_role_without_a_writer_reorder(tmp_path):
    from io import BytesIO
    from pypdf import PdfReader
    from career_agent.rubrics.deterministic import measurements
    from career_agent.tailoring_render import render_resume, resume_text
    from career_agent.profile_facts import profile_facts

    store = Store(tmp_path)
    roles = ('Analyst at Sand Mill\n2021 - Present', 'Tester at Loom Mill\n2018 - 2020')
    source = 'Experience\n' + '\n'.join(
        f'{role}\n- Filed notes.\n- Wrote PostgreSQL queries.\n- Tested Python scripts.\n- Used SQL.' for role in roles)
    doc = import_document(store, 'a', source.encode(), 'base.txt', 'resume')
    def fake(step, ctx):
        if step == WRITE:
            return dict(edits=[], ordering=[])
        assert step == MAP
        rows = []
        for term in ('Python', 'SQL'):  # Mapper returns the reverse of posting order.
            lines = [l for l in ctx['base_lines'] if term in l['text']]
            rows.append(dict(quote=term, priority='required', state='evidenced', reason='Same tool.',
                        fact_ids=[fid for l in lines for fid in l['fact_ids']],
                        base_evidence=[dict(old_index=l['old_index'], posting_term=term,
                                            phrase='PostgreSQL queries' if 'PostgreSQL' in l['text'] else term)
                                       for l in lines]))
        return dict(requirements=rows)
    result = tailor_resume(store, 'a', dict(description='SQL required. Python required.'), resume_id=doc['id'], call=fake)
    before, after = (resume_text(result[k]) for k in ('base_lines', 'lines'))
    items = [dict(id=f'must.{n}', title=t, posting_quote=t) for n, t in enumerate(('SQL', 'Python'))]
    for document, points in [(before, 0), (after, 2)]:
        lead = measurements('resume', document, before, items, profile_facts(store, 'a'))['lead']
        assert lead['points'] == points and len(lead['role_matches']) == 2
    pdf = PdfReader(BytesIO(render_resume(result))).pages[0].extract_text()
    for role in roles:
        header = role.replace(' - ', ' – ')
        assert header + '\nUsed SQL.' in after
        assert header + '\nUsed SQL.' in pdf


@pytest.mark.parametrize('ordering', ['offline', 'empty', 'cross_role', 'weaker_first', 'best_first'])
def test_strongest_bullet_leads_within_its_own_role_and_history_survives(tmp_path, ordering):
    from career_agent.rubrics.deterministic import measurements
    from career_agent.tailoring_render import resume_text

    store = Store(tmp_path)
    a = ['Filed notes.', 'Tested SQL and Python.', 'Used SQL.', 'Ran meetings.']
    b = ['Audited inventory.', 'Used Python.']
    roles = ['Analyst at Sample Mill\n2020 - Present', 'Tester at Sample Studio\n2018 - 2019']
    source = 'Experience\n' + '\n'.join(header + '\n- ' + '\n- '.join(bullets)
                                       for header, bullets in zip(roles, (a, b)))
    doc = import_document(store, 'sample', source.encode(), 'base.txt', 'resume')

    def writer(step, ctx):
        if step == MAP:
            return dict(requirements=[])
        assert step == WRITE
        rows = {l['text']: l for l in ctx['base_lines']}
        permutation = {'empty': [], 'cross_role': [[a[1], a[0], b[0], a[3]]],
                       'weaker_first': [[a[2], a[0], a[3], a[1]]],
                       'best_first': [[a[1], a[3], a[2], a[0]]]}[ordering]
        return dict(edits=[], ordering=[dict(role=rows[a[0]]['role'], indices=[rows[t]['old_index'] for t in perm])
                                        for perm in permutation])

    result = tailor_resume(store, 'sample', dict(requirements=['SQL', 'Python']), resume_id=doc['id'],
                           call=None if ordering == 'offline' else writer)
    after = [line['text'] for line in result['lines']]
    assert after == [roles[0].splitlines()[0], '2020 – Present', a[1],
                     *([a[3], a[2], a[0]] if ordering == 'best_first' else [a[0], a[2], a[3]]),
                     roles[1].splitlines()[0], '2018 – 2019', b[1], b[0]]
    assert all(row['before'] == row['after'] for row in result['diff'])
    assert ('An invalid within-role ordering was ignored.' in result['flags']) == (ordering == 'cross_role')
    before = resume_text(result['base_lines'])
    assert measurements('resume', resume_text(result['lines']), before)['history']['points'] == 1


@pytest.mark.parametrize(('header', 'proposal', 'accept', 'expected'), [
    ('Summary\nI analyze data.', '', True, 'I analyze data. Skills include SQL.'),
    ('Headline: Data analyst', '', True, 'Data analyst. Skills include SQL.'),
    ('Summary\nI analyze data.', 'I use SQL for data analysis.', True, 'I use SQL for data analysis.'),
    ('Summary\nI analyze data.', 'I use SQL and NetSuite for data analysis.', True, 'I analyze data. Skills include SQL.'),
    ('Summary\nI analyze data.', 'I use SQL and Jira for data analysis.', True, 'I analyze data. Skills include SQL.'),
    ('Summary\nI analyze data.', '', False, 'I analyze data.'),
])
def test_summary_only_surfaces_cited_skills_after_checking(tmp_path, header, proposal, accept, expected):
    store = Store(tmp_path)
    source = header + '\nExperience\nAnalyst at Example Mill\n2020 - Present\n- Filed notes.\nSkills\nSQL'
    doc = import_document(store, 'sample', source.encode(), 'base.txt', 'resume')
    checked = []
    if proposal:
        import_document(store, 'sample', b'Skills\nData analysis', 'supplement.txt', 'resume')

    def writer(step, ctx):
        if step == MAP:
            skill = next(l for l in ctx['base_lines'] if l['text'] == 'SQL')
            extra = [dict(quote='data analysis', state='undersold', priority='preferred', reason='In supplement.',
                          fact_ids=[f['id'] for f in ctx['profile_facts'] if f['value'] == 'Data analysis'],
                          base_evidence=[])] if proposal else []
            return dict(requirements=[*extra,
                dict(quote='SQL', state='evidenced', priority='required', reason='Printed skill.',
                     fact_ids=skill['fact_ids'], base_evidence=[dict(old_index=skill['old_index'], phrase='SQL', posting_term='SQL')]),
                dict(quote='NetSuite', state='unknown', priority='required', reason='Missing.', fact_ids=[], base_evidence=[])])
        if step == WRITE:
            summary = next(l for l in ctx['base_lines'] if l['section'] == 'Summary')
            if not proposal or 'rejected_edits' in ctx:
                return dict(edits=[], ordering=[])
            return dict(ordering=[], edits=[dict(old_index=summary['old_index'], source_fact_id=summary['source_fact_id'],
                        after=proposal, fact_ids=summary['allowed_fact_ids'], posting_term='data analysis', requirement_id='req.1')])
        assert step == ANALYZE
        checked.append(ctx['line'])
        assert 'NetSuite' not in ctx['line'] and 'Jira' not in ctx['line']
        values = {'SQL', header.splitlines()[-1].removeprefix('Headline: ')}
        if ctx['line'] == proposal:
            values.add('Data analysis')
        assert {f['value'] for f in ctx['cited_facts']} == values
        return dict(claims=[claim(ctx['line'], [f['id'] for f in ctx['cited_facts']],
                                  verdict='supported' if accept else 'unsupported')])
    result = tailor_resume(store, 'sample', dict(requirements=['data analysis', 'SQL', 'NetSuite']), resume_id=doc['id'], call=writer)
    summary, = [line for line in result['lines'] if line['section'] == 'Summary']
    assert summary['text'] == expected and bool(checked)
    if accept:
        assert summary['verdict'] == 'supported' and len(summary['fact_ids']) == (3 if proposal == expected else 2)
    if 'NetSuite' in proposal or 'Jira' in proposal:
        row = next(d for d in result['diff'] if d['section'] == 'Summary')
        assert row['attempts'][0]['verdict'] == 'unsupported'


def test_interview_answer_can_supply_the_summary_without_adding_an_employer_to_the_claim(tmp_path):
    from career_agent.profile_facts import record_answer

    store = Store(tmp_path)
    source = b'Summary\nI reconcile invoices.\nExperience\nAnalyst at Sample Mill\n2021 - Present\n- Filed notes.'
    doc = import_document(store, 'sample', source, 'base.txt', 'resume')
    postings = [dict(identity='a', title='Analyst', company='Example', must=[dict(name='NetSuite', quote='NetSuite')])]
    quote = 'Yes, on a volunteer project I reconciled invoices.'
    fact = record_answer(store, 'sample', 'fact_gap.netsuite', quote, postings=postings)

    def writer(step, ctx):
        if step == MAP:
            assert any(f['id'] == fact['id'] and f['quote'] == quote for f in ctx['profile_facts'])
            return dict(requirements=[dict(quote='NetSuite', state='undersold', priority='required',
                        reason='Interview evidence.', fact_ids=[fact['id']], base_evidence=[])])
        if step == WRITE:
            summary = next(l for l in ctx['base_lines'] if l['section'] == 'Summary')
            assert fact['id'] in summary['allowed_fact_ids']
            assert all(fact['id'] not in l['allowed_fact_ids'] for l in ctx['base_lines']
                       if l['role'] and l['editable'])
            return dict(ordering=[], edits=[dict(old_index=summary['old_index'], source_fact_id=summary['source_fact_id'],
                        after='I have reconciled invoices in NetSuite on a volunteer project.', fact_ids=[fact['id']],
                        posting_term='NetSuite', requirement_id='req.1')])
        assert step == ANALYZE and ctx['cited_facts'][0]['quote'] == quote
        return dict(claims=[claim(ctx['line'], [fact['id']])])

    resume = tailor_resume(store, 'sample', dict(requirements=['NetSuite']), resume_id=doc['id'], call=writer)
    assert resume['lines'][0]['text'] == 'I have reconciled invoices in NetSuite on a volunteer project.'
    assert resume['lines'][0]['fact_ids'] == [fact['id']] and 'netsuite' not in resume['missing_keywords']
