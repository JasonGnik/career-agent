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
    for case, _, profile in CASES:
        measured = measurements(case['kind'], case['document'], profile['original'])
        for key, row in measured.items():
            assert row['points'] == case['expected'][key][0], (case['id'], key)
            assert row['evidence'] == 'none' or row['evidence'] in case['document']


@pytest.mark.parametrize('words,expected', [(249, 0), (250, 1), (400, 1), (401, 0)])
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
    result = measurements('resume', original.replace('Skills', long + 'Skills'), original)
    assert result['brevity']['points'] == 1
    assert measurements('resume', original.replace('Skills', long * 100 + 'Skills'), original)['brevity']['points'] == 0


def test_exact_key_term_in_quoted_document_span():
    assert not term_in_quote('SQL', 'SQL', 'Used NoSQL.')
    assert not term_in_quote('C', 'C', 'Used C++.')
    assert term_in_quote('C++', 'used C++', 'We used C++.')


def test_quote_validation_and_complete_weighted_denominator():
    items = items_for('cover', JOB['criteria'])
    text = 'I used SQL.'
    def decision(key, points=1, evidence=text, ids=('sql',)):
        return dict(id=key, points=points, verdict='Checked', evidence=evidence, fact_ids=list(ids))
    rows = [decision('why', 2), decision('examples', 2, 'Absent'), decision('voice'),
            decision('filler'), decision('filler'), decision('close', 3),
            decision('grounding', ids=['invented']), decision('must.1', 2),
            decision('term.1', evidence='I used'), decision('extra')]
    doc = score('cover', text, '', items, rows, PROFILE['facts'], [])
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
            assert not {i['id'] for i in context['items']} & {'length', 'history', 'parser', 'duplicates', 'brevity'}
            assert all(f['id'] != 'unrelated' for f in context['profile_facts'])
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
    assert '5 document calls and 1 posting extractions' in text
    assert live_fake.count('grade_document_rubric') == 5 and live_fake.count('extract_posting_rubric') == 1
    assert not (folder / 'rubric.json').exists() and store.usage(SCOPE)['actual'] == 0
    result = read(out / folder.name / 'rubric.json')
    assert result['status'] == 'complete' and len(result['documents']) == 5
    assert result['documents']['cover']['cost_usd'] == pytest.approx(.00018)
    report = (out / 'rubric-report.md').read_text()
    assert 'original-resume' in report and 'llm-cover' in report and 'Document quote' in report
    assert 'Led months of preparation' in report and 'Level × weight' in report
    changed = tmp_path / 'grades2'
    assert cli.main([str(changed) if arg == str(out) else arg for arg in cmd]) == 0
    assert live_fake.count('extract_posting_rubric') == 1
    assert '5 document calls and 0 posting extractions' in capsys.readouterr().out
    # A mixed comparison reuses the frozen denominator even on a fresh extraction cache.
    assert cli.main(['compare','--before',str(out),'--after',str(source),'--inputs',str(inputs),
                     '--out',str(tmp_path / 'mixed')]) == 0
    assert live_fake.count('extract_posting_rubric') == 1
    assert '5 document calls and 0 posting extractions' in capsys.readouterr().out
    assert (tmp_path / 'mixed/after/posting-003/rubric.json').is_file()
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
    criteria = {'must': [], 'nice': [], 'term': []}
    a = dict(identity='a', folder='posting-002', criteria=criteria, documents={
        'original-resume': doc(28, 28), 'resume': doc(17, 28), 'cover': dict(status='omitted')})
    b = dict(identity='b', folder='posting-004', criteria=JOB['criteria'], documents={
        'original-resume': doc(34, 34), 'resume': doc(30, 34), 'cover': doc(20, 25)})
    result = config_result([a, b], .04)
    assert result['mean_earned'] == 33.5 and result['mean_possible'] == 53
    assert result['mean_pct'] == pytest.approx(50 * (17/47 + 50/59))
    assert result['points_per_writing_usd'] == pytest.approx(33.5/.04)
    assert result['postings'][0]['documents']['cover']['status'] == 'omitted'
    assert config_result([a], 0)['points_per_writing_usd'] is None
