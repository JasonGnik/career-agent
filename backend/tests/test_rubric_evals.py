"""Offline calibration, private-run CLI, and point accounting on synthetic documents."""
import json
from types import SimpleNamespace

import anthropic
import pytest

from career_agent.live_eval.finder import SCOPE
from career_agent.live_eval.rubric_stage import load_profile, read, score_text
from career_agent.rubrics import cli, posting
from career_agent.rubrics.calibration import cases_from, agreement
from career_agent.rubrics.catalog import DIRECTORY, definitions, items_for
from career_agent.rubrics.deterministic import measurements
from career_agent.rubrics.matrix import config_result
from career_agent.rubrics.fit import fit_for
from career_agent.rubrics.grader import score, term_in_quote
from career_agent.rubrics.report_diff import comparison
from career_agent.store import Store

SET = read(DIRECTORY / 'calibration' / 'set.json')
CASES = cases_from(SET)
PROFILE = SET['profiles']['fixture']
JOB = SET['postings']['audit']


def test_versioned_items_and_independent_deterministic_labels():
    for kind in ('resume', 'cover', 'posting'):
        items = definitions(kind)
        assert len(items) == len({i['id'] for i in items})
        for item in items:
            assert item['scale'] in ([0, 1], [0, 1, 2])
            assert len(item['scale']) == len(item['levels'])
            assert all(item[k] for k in ('positive', 'negative', 'source', 'evidence'))
            assert item['source'].startswith(('docs/research/', 'best-practice (unverified)'))
            if item['source'].startswith('best-practice'):
                assert item['weight'] == 1
    assert len(SET['postings']) == 2
    for kind in ('cover', 'resume'):
        assert len({c['document'] for c, _, _ in CASES if c['kind'] == kind}) >= 8
    for case, job, profile in CASES:
        measured = measurements(case['kind'], case['document'], profile['original'],
                                items_for(case['kind'], job['criteria'], profile['facts']), profile['facts'])
        for key, row in measured.items():
            assert row['points'] == case['expected'][key][0], (case['id'], key)
            assert row['evidence'] == 'none' or row['evidence'] in case['document']


@pytest.mark.parametrize('words,expected', [(65, 0), (149, 0), (150, 1), (249, 1), (250, 2),
                                            (400, 2), (401, 1), (450, 1), (451, 0)])
def test_letter_length_endpoints(words, expected):
    assert measurements('cover', 'work ' * words, '')['length']['points'] == expected


def test_resume_deterministic_boundaries_and_unmarked_packet_bullets():
    original = PROFILE['original']
    # Remove bullet markers only, preserving the original tenure separators.
    text = '\n'.join(line.removeprefix('- ') for line in original.splitlines())
    result = measurements('resume', text, original)
    assert result['history']['points'] == result['duplicates']['points'] == 1
    assert result['brevity']['points'] == 2
    assert measurements('resume', text.replace('Jan 2022', 'Jun 2022'), original)['history']['points'] == 0
    assert measurements('resume', text.replace('Lantern Bench', 'Clover Test Lab'), original)['history']['points'] == 0
    for hazard in ('⚙', '| Skills | Evidence |', 'SQL   Planning', 'A\tB'):
        assert measurements('resume', original + '\n' + hazard, original)['parser']['points'] == 0
    assert measurements('resume', original.replace('Experience', 'Portfolio').replace('Skills', 'Tools'), original)['parser']['points'] == 0
    long = '- ' + 'word ' * 36 + '\n'
    assert measurements('resume', original.replace('Skills', '- ' + 'word ' * 35 + '\nSkills'), original)['brevity']['points'] == 2
    result = measurements('resume', original.replace('Skills', long + 'Skills'), original)
    assert result['brevity']['points'] == 1
    assert measurements('resume', original.replace('Skills', long * 100 + 'Skills'), original)['brevity']['points'] == 0


def test_exact_key_term_in_quoted_document_span():
    assert not term_in_quote('SQL', 'SQL', 'Used NoSQL.')
    assert not term_in_quote('C', 'C', 'Used C++.')
    assert term_in_quote('C++', 'used C++', 'We used C++.')


def test_pdf_header_with_terminal_period_matches_rendered_history():
    original = ('Experience\nFixture Mill | Technician\t2019 – 2022.\n- Read the gauges.\n'
                'Analyst at Fixture Press\t2022 – Present')
    rendered = ('Experience\nTechnician at Fixture Mill\n2019 – 2022\nRead the gauges.\n'
                'Analyst at Fixture Press\n2022 – Present')
    def history(text):
        return measurements('resume', text, original)['history']
    assert history(rendered)['points'] == 1 and '2 original and 2 graded' in history(rendered)['verdict']
    assert history(rendered.replace('2019', '2020'))['points'] == 0
    assert history(rendered.split('Analyst at')[0])['points'] == 0


def test_overlong_verdict_is_clipped_without_retry_or_change_to_points(tmp_path, live_fake, monkeypatch):
    from career_agent.rubrics.grader import grade
    messages = anthropic.Anthropic().messages
    generate = messages.create
    def create(**kwargs):
        reply = generate(**kwargs)
        row = reply.content[0].model_dump()['input']['items'][0]
        row.update(points=1, evidence='SQL', fact_ids=['sql'], verdict='Reviewed. ' * 60)
        return reply
    messages.create = create
    monkeypatch.setattr(anthropic, 'Anthropic', lambda **kw: SimpleNamespace(messages=messages))
    store = Store(tmp_path)
    result = grade(store, 'resume', 'Skills\nSQL', 'Skills\nSQL', {**JOB, 'identity': 'fixture'},
                   JOB['criteria'], PROFILE['facts'], [])
    assert result['status'] == 'complete' and result['attempts'] == len(live_fake) == 1
    first = next(r for r in result['items'] if r['method'] == 'model')
    assert first['points'] == 1 and first['evidence'] == 'SQL' and first['fact_ids'] == ['sql']
    assert len(first['verdict']) == 450
    assert any(e['kind'] == 'judge_reason_truncated' and e['payload']['field'].endswith('verdict')
               for e in store.events(SCOPE, result['run_id']))


def test_baseline_uses_export_then_grounded_snapshot_then_source(tmp_path, monkeypatch):
    from career_agent.live_eval import rubric_stage
    source = tmp_path / 'posting-001'
    source.mkdir()
    (source / 'posting.json').write_text(json.dumps({**JOB, 'id': 'fixture'}))
    (source / 'resume.txt').write_text('Skills\nWeaving')
    store = Store(tmp_path / 'data')
    baselines, seen = {}, []
    def graded(store, kind, text, original, *args, **kwargs):
        seen.append((text, original))
        return dict(status='complete', earned=1, cost_usd=.001)
    monkeypatch.setattr(rubric_stage, 'grade', graded)
    def run(label, expected):
        seen.clear()
        result = rubric_stage.grade_posting(store, source, tmp_path / 'grade', tmp_path / 'cache',
                                            ('Source layout', [], []), JOB['criteria'], baselines)
        assert result['baseline'] == label and set(result['documents']) == {label, 'resume'}
        assert seen == [(expected, expected), ('Skills\nWeaving', expected)]
    run('original-resume', 'Source layout')
    lines = [dict(text='Dyeing', grounded=True, section='Skills'),
             dict(text='Removed', grounded=False, section='Skills')]
    (source / 'resume.json').write_text(json.dumps(dict(base_lines=lines)))
    run('base-resume', 'Skills\nDyeing')
    (source / 'base-resume.txt').write_text('Skills\nCarding')
    run('base-resume', 'Skills\nCarding')


def test_quote_validation_and_complete_weighted_denominator():
    items = items_for('cover', JOB['criteria'], PROFILE['facts'])
    text = 'Kite Ledger interests me. I used SQL.'
    def decision(key, points=1, evidence=text, ids=('sql',)):
        return dict(id=key, points=points, verdict='Checked', evidence=evidence, fact_ids=list(ids))
    rows = [decision('why', 2), decision('examples', 2, 'Absent'), decision('voice'),
            decision('filler'), decision('filler'), decision('close', 3),
            decision('grounding', ids=['invented']), decision('must.1', 2),
            decision('term.1', evidence='I used'), decision('extra')]
    doc = score('cover', text, '', items, rows, PROFILE['facts'], [], job=JOB)
    by_id = {r['id']: r for r in doc['items']}
    assert by_id['why']['earned'] == by_id['must.1']['earned'] == 4
    assert doc['earned'] == 8 and doc['possible'] == sum(max(i['scale']) * i['weight'] for i in items)
    assert score_text(doc) == f"8/{doc['possible']} ({800 / doc['possible']:.1f}%)"
    for key, flag in [('examples','invalid_document_quote'), ('voice','no_voice_samples'),
                      ('filler','missing_or_duplicate_id'), ('grounding','invalid_fact_reference'),
                      ('close','invalid_points'), ('term.1','term_missing_from_quote'), ('nice.1','missing_or_duplicate_id')]:
        assert by_id[key]['earned'] == 0 and flag in by_id[key]['flags']
    assert doc['unexpected_ids'] == ['extra']


def test_calibration_agreement_math():
    expected = {'a': [1, 'supported'], 'b': [0, 'absent'], 'c': [2, 'direct']}
    def result(a, b, c):
        rows = [dict(id=k, scale_max=scale, points=p, weight=w, method='model')
                for k, scale, w, p in [('a', 1, 3, a), ('b', 1, 1, b), ('c', 2, 2, c)]]
        return dict(expected=expected, grade=dict(earned=3*a+b+2*c, items=rows))
    metrics = agreement([result(1, 0, 0), result(0, 0, 1)])
    assert metrics['exact_pct'] == 50
    assert metrics['within_one_pct'] == pytest.approx(100 * 5/6)
    assert metrics['binary_kappa'] == .5
    assert metrics['document_mae_points'] == 4.5
    constant = result(1, 1, 2)
    constant['expected'] = dict(expected, b=[1, 'present'])
    assert agreement([constant])['binary_kappa'] is None


def test_posting_denominator_rejects_untraceable_or_duplicate_clauses():
    for bad in [dict(JOB['criteria'], must=[dict(name='Invented', quote='invented')]),
                dict(JOB['criteria'], nice=JOB['criteria']['must']),
                dict(JOB['criteria'], term=[dict(name='Spark', quote='SQL')])]:
        with pytest.raises(ValueError):
            posting.validate(JOB['description'], bad)


@pytest.fixture
def live_fake(monkeypatch):
    calls = []
    for key, value in {'CAREER_ALLOW_LIVE': '1', 'CAREER_RUN_CAP_USD': '.15', 'CAREER_TOTAL_CAP_USD': '.2',
                       'ANTHROPIC_API_KEY': 'synthetic', 'CAREER_CONFIG_ENV_ONLY': '1',
                       'CAREER_JUDGMENT_MODEL': '', 'CAREER_DATA_DIR': '',
                       'CAREER_INPUT_USD_PER_MTOK': '.10', 'CAREER_OUTPUT_USD_PER_MTOK': '.50'}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv('CAREER_RUBRIC_CACHE', raising=False)
    def create(**kwargs):
        context = json.loads(kwargs['messages'][0]['content'])
        tool = kwargs['tools'][0]
        assert 'temperature' not in kwargs and kwargs['model'] == 'claude-haiku-5-5' and tool['strict']
        calls.append(tool['name'])
        if tool['name'] == 'extract_posting_rubric':
            assert context == {'description': JOB['description']}
            data = JOB['criteria']
        else:
            assert not {'expected', 'labels', 'rationale', 'variant'} & context.keys()
            assert not {i['id'] for i in context['items']} & {'length', 'history', 'parser', 'duplicates', 'brevity', 'lead'}
            # Every document for a candidate is graded against the same full fact set (symmetric base vs tailored).
            data = dict(items=[dict(id=i['id'], evidence='none', verdict='No evidence.', fact_ids=[], points=0)
                               for i in context['items']])
        block = dict(type='tool_use', name=tool['name'], id='test', input=data)
        return SimpleNamespace(stop_reason='tool_use', usage=SimpleNamespace(input_tokens=800, output_tokens=200),
                               content=[SimpleNamespace(model_dump=lambda **kw: block)])
    messages = SimpleNamespace(create=create, count_tokens=lambda **kw: SimpleNamespace(input_tokens=800))
    monkeypatch.setattr(anthropic, 'Anthropic', lambda **kw: SimpleNamespace(messages=messages))
    return calls


def test_standalone_grade_readonly_source_and_compare(tmp_path, live_fake, capsys, monkeypatch):
    source, inputs, out, cache = [tmp_path / name for name in ('source', 'inputs', 'grades', 'cache')]
    store = Store(source / 'data')
    store.put(SCOPE, 'document', 'selected', {'text': PROFILE['original']})
    with store.db() as db:
        for f in [*PROFILE['facts'], dict(id='unrelated', key='skills.x', value='Zig', quote='Zig')]:
            db.execute('INSERT INTO profile_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                       (f['id'], SCOPE, 'experience', f['key'], json.dumps(f['value']), 'resume',
                        'selected', f['quote'], 1, 'active', 'now', 'now'))
    assert load_profile(source)[0] == PROFILE['original']
    inputs.mkdir()
    (inputs / 'resume.txt').write_text(PROFILE['original'])
    (inputs / 'cover-1.txt').write_text(PROFILE['voice_samples'][0]['excerpt'])
    (inputs / 'voice.json').write_text('{"preferred":["cover-1.txt"]}')
    folder = source / 'posting-003'
    folder.mkdir()
    (folder / 'posting.json').write_text(json.dumps(dict(id='abc', **JOB)))
    for name in ('llm-resume', 'resume', 'cover', 'llm-cover'):
        (folder / f'{name}.txt').write_text(PROFILE['original'] if 'resume' in name else 'A short cover.')
    (folder / 'requirements.json').write_text('{"quotes":["SQL"]}')
    cmd = ['grade','--run',str(source),'--inputs',str(inputs),'--out',str(out),'--cache',str(cache)]
    assert cli.main(cmd) == 0
    text = capsys.readouterr().out
    assert '3 document calls and 1 posting extractions' in text
    assert live_fake.count('grade_document_rubric') == 3 and live_fake.count('extract_posting_rubric') == 1
    assert not (folder / 'rubric.json').exists() and store.usage(SCOPE)['actual'] == 0
    result = read(out / folder.name / 'rubric.json')
    assert result['status'] == 'complete' and len(result['documents']) == 5
    assert result['documents']['resume']['reused'] and result['documents']['resume']['cost_usd'] == 0
    assert result['documents']['resume']['earned'] == result['documents']['original-resume']['earned']
    assert result['documents']['cover']['cost_usd'] == pytest.approx(.00018)
    report = (out / 'rubric-report.md').read_text()
    assert 'rubric.v3' in report and 'original-resume' in report and 'llm-cover' in report and 'Document quote' in report
    assert 'Led months of preparation' in report and 'Level × weight' in report
    changed = tmp_path / 'grades2'
    assert cli.main([str(changed) if arg == str(out) else arg for arg in cmd]) == 0
    assert live_fake.count('extract_posting_rubric') == 1
    assert '3 document calls and 0 posting extractions' in capsys.readouterr().out
    # A mixed comparison reuses the frozen criteria and identical base on a fresh ledger.
    assert cli.main(['compare','--before',str(out),'--after',str(source),'--inputs',str(inputs),
                     '--out',str(tmp_path / 'mixed')]) == 0
    assert live_fake.count('extract_posting_rubric') == 1
    assert '2 document calls and 0 posting extractions' in capsys.readouterr().out
    assert live_fake.count('grade_document_rubric') == 8
    assert (tmp_path / 'mixed/after/posting-003/rubric.json').is_file()
    forced = [str(tmp_path / 'retest') if arg == str(out) else arg for arg in cmd]
    assert cli.main([*forced, '--force-regrade']) == 0
    assert '5 document calls and 0 posting extractions' in capsys.readouterr().out
    assert live_fake.count('grade_document_rubric') == 13
    # A saved raw run is comparable offline until the operator changes one of its documents.
    (folder / 'rubric.json').write_text(json.dumps(result))
    assert cli.saved_results(source, inputs)
    (folder / 'resume.txt').write_text('Changed content')
    assert cli.saved_results(source, inputs) is None
    calls = len(live_fake)
    monkeypatch.setenv('CAREER_ALLOW_LIVE', '0')
    assert cli.main(['compare','--before',str(out),'--after',str(changed)]) == 0
    assert 'Δ points' in capsys.readouterr().out and len(live_fake) == calls
    result['documents']['cover']['rubric_hash'] = 'different'
    assert 'Posting or rubric changed' in comparison([result], [read(changed / folder.name / 'rubric.json')])
    assert store.usage(SCOPE) == {'actual': 0, 'held': 0}


def test_calibrate_private_labels_and_cap(tmp_path, live_fake, capsys, monkeypatch):
    private = tmp_path / 'labels.json'
    private.write_text(json.dumps(dict(SET, cases=SET['cases'][-2:])))
    cmd = ['calibrate', '--fixtures', str(private), '--out', str(tmp_path / 'cal')]
    with pytest.raises(SystemExit):
        cli.main([*cmd, '--cap-usd', '.00001'])
    assert not live_fake
    monkeypatch.setenv('CAREER_RUN_CAP_USD', '.2')
    monkeypatch.setenv('CAREER_TOTAL_CAP_USD', '.2')
    assert cli.main(['calibrate','--labels',str(private),'--out',str(tmp_path / 'larger')]) == 0
    results = read(tmp_path / 'larger/calibration.json')
    assert results['metrics']['documents'] == 2 and results['metrics']['exact_pct'] < 100
    assert results['cost']['actual'] > 0 and len(live_fake) == 2
    assert 'document_mae_points' in capsys.readouterr().out


def test_matrix_means_weight_each_posting_once_and_keep_omitted_denominators():
    def doc(earned, possible):
        return dict(earned=earned, possible=possible, pct=100*earned/possible)
    criteria = {'must': [dict(name='NetSuite', quote='NetSuite required'),
                         dict(name='Travel', quote='Willing to travel')], 'nice': [], 'term': []}
    a = dict(identity='a', folder='posting-002', fit=fit_for(criteria, []), documents={
        'original-resume': doc(28, 28), 'resume': doc(17, 28), 'cover': dict(status='omitted')})
    b = dict(identity='b', folder='posting-004', criteria=JOB['criteria'], documents={
        'original-resume': doc(34, 34), 'resume': doc(30, 34), 'cover': doc(20, 28)})
    result = config_result([a, b], .04)
    assert result['mean_earned'] == 33.5 and result['mean_possible'] == 56
    assert result['mean_pct'] == pytest.approx(50 * (17/50 + 50/62))
    assert result['points_per_writing_usd'] == pytest.approx(33.5/.04)
    assert result['postings'][0]['documents']['cover']['status'] == 'omitted'
    assert config_result([a], 0)['points_per_writing_usd'] is None


def test_lead_counts_only_roles_with_supported_must_have_terms():
    original = PROFILE['original']
    both = dict(JOB['criteria'], must=JOB['criteria']['must'] + SET['postings']['rollout']['criteria']['must'])
    items = items_for('resume', both, PROFILE['facts'])
    def lead(text, facts=PROFILE['facts']):
        return measurements('resume', text, original, items, facts)['lead']
    # Only Clover moves its audit to the front. Test the unmarked text export as well.
    top = '- Used SQL to audit pilot records and flagged duplicate entries.'
    guide = '- Wrote a field guide for the audit handoff.'
    text = original.replace(guide + '\n' + top, top + '\n' + guide)
    for exported in (text, text.replace('\n- ', '\n')):
        result = lead(exported)
        assert result['points'] == 1 and '1/2 matching roles' in result['verdict']
        assert result['evidence'] in exported and len(result['fact_ids']) == 2
    # Unrelated roles, skills lists and unsupported copies cannot supply a role's source.
    no_evidence = [f for f in PROFILE['facts'] if '.bullet.' not in f['key']]
    assert lead(text, no_evidence)['points'] == 0


def test_cover_code_gates_against_positive_model_verdicts():
    for case, job, profile in CASES:
        if case['id'] not in ('wrong-employer', 'short-65', 'rollout-letter'):
            continue
        items = items_for('cover', job['criteria'], profile['facts'])
        quote = case['document'].split('.')[0]
        replies = [dict(id=key, points=2, evidence=quote, verdict='Supported', fact_ids=['lantern-bullet.1'])
                   for key in ('why', 'examples')]
        def scored(text, target):
            doc = score('cover', text, profile['original'], items, replies, profile['facts'], [], job=target)
            return {i['id']: i for i in doc['items']}
        rows = scored(case['document'], job)
        assert rows['why']['points'] == case['expected']['why'][0]
        assert rows['examples']['points'] == case['expected']['examples'][0]
        if case['id'] == 'wrong-employer':
            assert 'posting_company_absent' in rows['why']['flags']
            assert scored(case['document'] + ' Thimble InstrumentsLab', job)['why']['points'] == 0
            assert scored(case['document'] + ' THIMBLE.', dict(job, company_aliases=['Thimble']))['why']['points'] == 2
        if case['id'] == 'short-65':
            assert 'short_letter_examples_cap' in rows['examples']['flags']
            assert rows['length']['possible'] == 4


@pytest.mark.parametrize('malformation,times', [('schema', 1), ('schema', 2), ('ids', 2), ('max_tokens', 2)])
def test_format_retry_is_bounded_costed_and_continues_calibration(tmp_path, live_fake, monkeypatch, malformation, times):
    messages = anthropic.Anthropic().messages
    generate = messages.create
    def create(**kwargs):
        reply = generate(**kwargs)
        if len(live_fake) <= times:
            block = reply.content[0].model_dump()
            if malformation == 'schema':
                block['input']['items'][0]['points'] = 'two'
            elif malformation == 'ids':
                block['input']['items'].pop()
            else:
                reply.stop_reason = 'max_tokens'
        return reply
    messages.create = create
    monkeypatch.setattr(anthropic, 'Anthropic', lambda **kw: SimpleNamespace(messages=messages))
    fixtures = tmp_path / 'labels.json'
    fixtures.write_text(json.dumps(dict(SET, cases=SET['cases'][-2:])))
    out = tmp_path / 'output'
    assert cli.main(['calibrate', '--labels', str(fixtures), '--out', str(out)]) == 0
    result = read(out / 'calibration.json')
    first, second = [r['grade'] for r in result['results']]
    assert len(live_fake) == 3 and first['attempts'] == 2 and second['attempts'] == 1
    assert first['cost_usd'] == pytest.approx(2 * second['cost_usd'])
    assert result['cost']['actual'] == pytest.approx(first['cost_usd'] + second['cost_usd'])
    assert result['metrics']['documents'] == 2 - (times == 2)
    assert result['metrics']['incomplete_documents'] == (times == 2)
    assert result['metrics']['by_item']['why']['graded'] == result['metrics']['documents']
    assert result['version'] == 'rubric.v3' and first['version'] == 'cover.v3'
    if times == 2:
        assert result['status'] == first['status'] == 'incomplete'
        assert 'earned' not in first and score_text(first) == 'Incomplete'
        assert agreement([result['results'][0]])['exact_pct'] is None
    else:
        assert first['status'] == 'complete'


def test_matrix_and_comparison_distinguish_incomplete_from_omitted(tmp_path):
    from career_agent.rubrics.matrix import write_matrix_report
    packet = dict(identity='p', folder='posting-001', version='rubric.v3', criteria=JOB['criteria'],
                  documents=dict(resume=dict(earned=20, possible=34, pct=58.82, items=[],
                                             rubric_hash='same', description_sha256='same'),
                                 cover=dict(status='incomplete', cost_usd=.001)))
    config = config_result([packet], .03)
    assert config['postings'][0]['status'] == 'incomplete'
    assert config['points_per_writing_usd'] is config['mean_pct'] is None
    write_matrix_report(tmp_path, {'test': config}, [], [], {'actual': .001, 'held': 0})
    assert read(tmp_path / 'rubric-matrix.json')['status'] == 'incomplete'
    assert 'Incomplete' in (tmp_path / 'rubric-report.md').read_text()
    display = comparison([dict(packet, version='rubric.v1')], [packet])
    assert 'rubric.v3' in display and 'rubric.v1' in display
    assert 'Posting or rubric changed' in display and 'Incomplete' in display


def test_posting_clean_drops_duplicates_and_non_verbatim():
    from career_agent.rubrics.posting import clean
    desc = 'Must know SQL. Must know SQL well. Nice: Python.'
    got = clean(desc, {'must': [{'name': 'SQL', 'quote': 'Must know SQL'}, {'name': 'sql', 'quote': 'Must know SQL well'},
                                {'name': 'Go', 'quote': 'Must know Go'}],
                       'nice': [{'name': 'Python', 'quote': 'Nice: Python'}], 'term': []})
    assert [c['name'] for c in got['must']] == ['SQL'] and len(got['nice']) == 1
    empty = dict(must=[], nice=[], term=[])
    assert clean('No requirements listed.', empty) == empty
    with pytest.raises(ValueError, match='No valid must-have'):
        clean(desc, dict(empty, must=[dict(name='Invented', quote='Invented')]))


def test_quote_found_normalizes_wrapping_and_segments():
    from career_agent.rubrics.grader import quote_found
    text = "Experience\n\u2022 Built Power BI dashboards that gave 500+ employees\nvisibility into contracts.\nSkills: Project management"
    assert quote_found('"Built Power BI dashboards that gave 500+ employees visibility into contracts."', text)
    assert quote_found('Skills: "Project management"; "Built Power BI dashboards"', text)
    assert not quote_found('"Built Tableau dashboards for 900 employees"', text)
    assert not quote_found('Skills: "Project management"; "Led a 12-person team"', text)


def test_quote_found_accepts_heading_joined_with_punctuation():
    from career_agent.rubrics.grader import quote_found
    text = "Skills\nProject management, Power BI, python\nEducation\nState University | Business School\nMay 2024"
    assert quote_found('Skills: Project management, Power BI, python', text)
    assert quote_found('State University | Business School May 2024', text)
    assert not quote_found('Skills: Project management, Tableau, python', text)


def test_citation_repair_rescoring_only_bad_items(monkeypatch):
    from career_agent.rubrics import grader
    calls = []
    def fake_judge(store, rid, schema, tool, instructions, context, limit, **kw):
        calls.append([i['id'] for i in context['items']])
        return schema.model_validate({'items': [dict(id='skills', points=1, verdict='ok', evidence='Project management', fact_ids=[])]})
    monkeypatch.setattr(grader, 'judge', fake_judge)
    monkeypatch.setattr(grader, 'SCOPE', 'live-eval')
    class S:
        def event(self, *a): pass
    decisions = [dict(id='skills', points=2, verdict='x', evidence='Skills: Project management, Tableau', fact_ids=[]),
                 dict(id='terms', points=1, verdict='y', evidence='Project management', fact_ids=[])]
    items = [dict(id='skills'), dict(id='terms')]
    out = grader.repair_citations(S(), 'r', 'i', {'items': items}, items, {'skills': [0, 1, 2], 'terms': [0, 1, 2]},
                                  decisions, 'Skills\nProject management\nPower BI', [])
    assert calls == [['skills']] and out[0]['points'] == 1 and out[1] == decisions[1]


def test_v3_catalog_fixed_points_and_cache_edition(tmp_path):
    from career_agent.rubrics.catalog import RUBRIC, VERSION, digest
    assert RUBRIC == SET['version'] == 'rubric.v3'
    assert SET['labels_origin'] == 'synthetic' and 'validity' in SET['labels_note']
    for kind in ('posting', 'resume', 'cover'):
        data = read(DIRECTORY / f'{kind}.{VERSION}.yaml')
        old = read(DIRECTORY / f'{kind}.v2.yaml')['items']
        assert data['version'] == f'{kind}.v3' and data['items'] == definitions(kind)
        shape = lambda items: [(i['id'], i['scale'], i['weight']) for i in items]
        assert shape(data['items']) == shape(old)
        if kind == 'posting':
            assert digest(old) != digest(data['items'])
    cache = posting.cache_file(tmp_path, JOB['description'])
    assert cache.name == f"posting.v3-{posting.description_hash(JOB['description'])}.json"


def test_judge_receives_identical_serialized_context_after_fact_reordering(tmp_path, live_fake, monkeypatch):
    from career_agent.rubrics.grader import grade
    messages = anthropic.Anthropic().messages
    generate = messages.create
    payloads = []
    def create(**kwargs):
        payloads.append(kwargs['messages'][0]['content'])
        return generate(**kwargs)
    messages.create = create
    monkeypatch.setattr(anthropic, 'Anthropic', lambda **kw: SimpleNamespace(messages=messages))
    facts = PROFILE['facts'] + [dict(id='unic', key='skills.language', value='français', quote='français')]
    for ordered in (facts, [dict(reversed(f.items())) for f in reversed(facts)]):
        grade(Store(tmp_path), 'cover', 'A brief letter.', 'Original', dict(JOB, identity='job'),
              JOB['criteria'], ordered, [])
    first, second = payloads
    assert first == second and 'français' in first
    ctx = json.loads(first)
    assert first == json.dumps(ctx, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    assert [f['id'] for f in ctx['profile_facts']] == sorted(f['id'] for f in facts)


def test_prior_grade_reuses_only_identical_context_and_remeasures_code(tmp_path, live_fake, monkeypatch):
    from career_agent.rubrics import grader
    from unittest.mock import Mock
    measured = Mock(wraps=grader.measurements)
    monkeypatch.setattr(grader, 'measurements', measured)
    store = Store(tmp_path)
    base = PROFILE['original']
    def run(text=base, facts=PROFILE['facts'], **kwargs):
        return grader.grade(store, 'resume', text, base, dict(JOB, identity='job'), JOB['criteria'], facts, [], **kwargs)
    prior = run()
    reused = run(base + '\n', prior_grade=prior)
    assert reused['items'] == prior['items'] and reused['earned'] == prior['earned']
    assert reused['attempts'] == reused['cost_usd'] == 0 and reused['reused']
    assert len(live_fake) == 1 and measured.call_count == 2
    event, = [e for e in store.events(SCOPE, reused['run_id']) if e['kind'] == 'rubric_identical_skip']
    assert event['payload']['base_run_id'] == prior['run_id']
    assert run(prior_grade=prior, force_regrade=True)['attempts'] == 1
    assert run(base.replace('checklist', 'guide'), prior_grade=prior)['attempts'] == 1
    assert run(prior_grade=prior, facts=[])['attempts'] == 1
    assert len(live_fake) == 4


def test_saved_profile_supplies_logistics_only_to_fit(tmp_path, live_fake, monkeypatch):
    from career_agent.live_eval.rubric_stage import grade_posting
    from career_agent.rubrics.catalog import digest
    (tmp_path / 'ingest.json').write_text(json.dumps({'facts': []}))
    assert load_profile(tmp_path) == ('', [], [])
    raw = [dict(id='place', key='identity.location', value='Maine', quote='Maine', status='active', confidence=1),
           dict(id='travel', key='application.answers.Willing to travel?', value=False, quote='No',
                status='active', confidence=1)]
    (tmp_path / 'ingest.json').write_text(json.dumps({'facts': raw}))
    folder = tmp_path / 'posting-001'
    folder.mkdir()
    criteria = dict(must=[dict(name='Location', quote='Must be located in Maine'),
                          dict(name='Travel', quote='Willing to travel')], nice=[], term=[])
    (folder / 'posting.json').write_text(json.dumps(dict(id='job', description='Must be located in Maine. Willing to travel.')))
    (folder / 'base-resume.txt').write_text('Skills\nSQL')
    messages = anthropic.Anthropic().messages
    generate = messages.create
    def create(**kwargs):
        assert json.loads(kwargs['messages'][0]['content'])['profile_facts'] == []
        return generate(**kwargs)
    messages.create = create
    monkeypatch.setattr(anthropic, 'Anthropic', lambda **kw: SimpleNamespace(messages=messages))
    result = grade_posting(Store(tmp_path / 'grading-ledger'), folder, tmp_path / 'grade', tmp_path / 'cache',
                           load_profile(tmp_path), frozen=criteria)
    assert result['fit']['logistics_answered'] == 2 and result['fit']['skill_fraction'] is None
    assert result['documents']['base-resume']['possible'] == 28
    assert result['documents']['base-resume']['rubric_hash'] == digest(['v3', definitions('resume')])
