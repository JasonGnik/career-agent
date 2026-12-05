"""Synthetic token accounting and regressions for replaying saved applications."""
import json
from pathlib import Path
import re
from runpy import run_path
from types import SimpleNamespace as NS

from anthropic import transform_schema
import pytest

from career_agent.claim_checker import HAIKU, SONNET, check_document, check_line, sentence_texts
from career_agent.cover_letter import build_cover_letter
from career_agent.live_eval.finder import SCOPE
from career_agent.postings import requirement_excerpt
from career_agent.profile_facts import import_document
from career_agent.providers import AnthropicProvider
from career_agent.store import Store
from career_agent.tailoring import tailor_resume
from cover_fake import batch_response, cover_response, paragraph, sentence

SCRIPTS = Path(__file__).parents[1] / 'scripts'


def tokens(value):
    """Reproducible offline token proxy. Count words and punctuation including the schema."""
    return len(re.findall(r'\w+|[^\w\s]', json.dumps(value, ensure_ascii=False, separators=(',', ':'))))


def live_fake(monkeypatch):
    for key, value in dict(CAREER_CONFIG_ENV_ONLY='1', CAREER_ALLOW_LIVE='1', CAREER_RUN_CAP_USD='1',
                           CAREER_TOTAL_CAP_USD='2', ANTHROPIC_API_KEY='fixture', CAREER_INPUT_USD_PER_MTOK='.10',
                           CAREER_OUTPUT_USD_PER_MTOK='.50').items():
        monkeypatch.setenv(key, value)


def test_repeated_prefix_measurement_settlement_and_reservation(tmp_path, monkeypatch):
    live_fake(monkeypatch)
    prior = set()
    def count(**args):
        return NS(input_tokens=tokens(args))
    def generate(**args):
        blocks = args['messages'][0]['content']
        created = read = 0
        if isinstance(blocks, list):
            prefix = next(b['text'] for b in blocks if 'cache_control' in b)
            if prefix in prior:
                read = 6000
            else:
                created = 6000
            prior.add(prefix)
        return NS(content=[], usage=NS(input_tokens=tokens(args)-created-read, output_tokens=25,
            cache_creation_input_tokens=created, cache_read_input_tokens=read))
    monkeypatch.setattr('anthropic.Anthropic', lambda **_: NS(messages=NS(count_tokens=count, create=generate)))
    store = Store(tmp_path)
    provider = AnthropicProvider(store, SCOPE, 'cached', search_required=False)
    for size in (1, 1, 6100, 6100, 6100):
        payload = json.dumps(dict(profile_facts=['evidence ' * size], posting='role', units=['unit']))
        provider.generate([dict(role='user', content=payload)], [], 'Stable instructions.')
    events = store.events(SCOPE, 'cached')
    rows = [e['payload'] for e in events if e['kind'] == 'usage']
    assert [(r['cache_creation_input_tokens'], r['cache_read_input_tokens']) for r in rows] == [
        (0, 0), (0, 0), (0, 0), (6000, 0), (0, 6000)]
    for r in rows:
        input_usd = .10 * (r['input_tokens'] + 1.25*r['cache_creation_input_tokens'] + .1*r['cache_read_input_tokens']) / 1e6
        assert r['estimated_usd'] == pytest.approx(input_usd + 25 * .50 / 1e6)
        assert r['reserved_usd'] > r['estimated_usd']
    assert store.usage(SCOPE)['actual'] == pytest.approx(sum(r['estimated_usd'] for r in rows))
    assert store.usage(SCOPE)['held'] == 0


def test_metered_doc_batch_sends_shared_facts_once_and_checks_each_citation():
    fact = dict(id='sql', key='skills.sql', value='SQL', quote='Used SQL for reports.')
    units = {i: dict(line=f'Reported using SQL {suffix}.', cited_ids=['sql'], allowed_ids=['sql'])
             for i, suffix in enumerate(('for sales', 'for stock', 'for shifts', 'for service', 'for orders', 'for clients'))}
    samples = []
    def call(step, ctx):
        samples.append(tokens([step.prompt, transform_schema(step.schema), ctx]))
        def analyze(unit):
            return dict(claims=[dict(text=unit['line'], fact_ids=['sql'], types=['tool'],
                     reason='Same tool.', verdict='supported')])
        if step.name.endswith('_batch'):
            assert ctx['cited_facts'] == [fact]
            return batch_response(ctx, analyze)
        return analyze(ctx)
    facts = {'sql': fact}
    for u in units.values():
        assert check_line(call, facts=facts, **u)['verdict'] == 'supported'
    individual = sum(samples)
    samples.clear()
    assert all(r['verdict'] == 'supported' for r in check_document(call, units, facts).values())
    assert len(samples) == 1 and samples[0] < individual / 2
    print(f'Six line checks: {individual} token proxies individually, {samples[0]} batched.')


def test_wrong_sibling_index_after_reorder_and_lost_scope_are_rejected(tmp_path):
    store = Store(tmp_path)
    source = b'Experience\nAnalyst at Example\n2020 - Present\n- Led months of preparation.\n- Tested sample records.'
    doc = import_document(store, 'a', source, 'resume.txt', 'resume')
    def fake(step, ctx):
        if step.name == 'map_requirements':
            a = next(l for l in ctx['base_lines'] if l['editable'])
            return dict(requirements=[dict(quote='preparation', priority='preferred', state='evidenced',
                        fact_ids=a['fact_ids'], reason='Named activity.', base_evidence=[
                            dict(old_index=a['old_index'], phrase='preparation', posting_term='preparation')])])
        assert step.name == 'propose_resume_edits'
        a, b = [l for l in ctx['base_lines'] if l['editable']]
        return dict(ordering=[dict(role=a['role'], indices=[b['old_index'], a['old_index']])], edits=[
            dict(old_index=b['old_index'], source_fact_id=a['source_fact_id'], after='Directed preparation.',
                 requirement_id='req.1', posting_term='preparation', fact_ids=a['fact_ids']),
            dict(old_index=a['old_index'], source_fact_id=a['source_fact_id'], requirement_id='req.1',
                 posting_term='preparation', after='Completed project preparation.', fact_ids=a['fact_ids'])])
    resume = tailor_resume(store, 'a', dict(description='Project preparation preferred.', requirements=['Testing']), resume_id=doc['id'], call=fake)
    first, second = resume['diff'][-2:]
    assert 'ownership or scope' in first['attempts'][0]['reason']
    assert 'Source fact' in second['attempts'][0]['reason']
    assert [r['text'] for r in resume['lines'][-2:]] == [second['before'], first['before']]
    assert all(row['verdict'] == 'reverted' and len(row['attempts']) == 2 for row in (first, second))


def test_quote_boundaries_and_minimal_repair_before_short_redraft(tmp_path):
    assert list(sentence_texts('I called it “Ready. Set.” Then we tested.')) == ['I called it “Ready. Set.”', 'Then we tested.']
    store = Store(tmp_path)
    doc = import_document(store, SCOPE, b'Experience\nAnalyst at Example\n2021 - Present\n- Tested records.','base.txt','resume')
    job = dict(title='Tester', description='We need a tester.')
    resume = tailor_resume(store, SCOPE, job, resume_id=doc['id'])
    fid = resume['lines'][-1]['fact_ids'][0]
    drafts, checks = [], []
    def fake(step, ctx):
        if step.name == 'write_cover_letter':
            drafts.append(ctx)
            return dict(paragraphs=[paragraph('opening', sentence('Your role is Tester.')),
                        paragraph('evidence', sentence('I tested fast records.', fid)),
                        paragraph('closing', sentence('Thank you.'))])
        def analyze(u):
            checks.append(u['line'])
            if 'fast' in u['line']:
                return dict(claims=[dict(text='fast', basis='candidate', fact_ids=[fid], types=['plain'],
                     reason='No support for fast.', verdict='unsupported')])
            return cover_response('check_atomic_claims', u)
        if step.name.endswith('_batch'):
            return batch_response(ctx, analyze)
        if step.name == 'check_atomic_claims':
            return analyze(ctx)
        assert step.name == 'read_letter_instructions'
        return cover_response(step.name, ctx)
    letter = build_cover_letter(store, SCOPE, job, resume, call=fake)
    assert 'I tested records.' in letter['text'] and 'fast' not in letter['text']
    assert 'fast' in drafts[1]['previous_response_error'] and len(drafts) == 2
    assert len(checks) == len(set(checks)) == 3
    assert [s['classification'] for s in letter['sentences']] == ['employer fact', 'candidate fact', 'courtesy']
    assert letter['sentences'][0]['fact_ids'] == ['posting']


def test_finder_excerpt_retains_qualifications_and_cuts_boilerplate():
    raw = '<p>About us</p>' + '<div>Company history and cookie settings</div>' * 600
    raw += '<h2>Requirements</h2><p>SQL and report design</p><h2>Benefits</h2><p>Perks</p>'
    clean = requirement_excerpt(raw, 2200)
    assert clean == 'Requirements\nSQL and report design'
    assert tokens(clean) < tokens(raw) / 100
    print(f'Finder excerpt: {tokens(raw[:4000])} token proxies with the old cap, {tokens(clean)} sent.')


def test_provider_slot_stops_before_client_or_charge(tmp_path, monkeypatch):
    live_fake(monkeypatch)
    monkeypatch.setenv('CAREER_MODEL_PROVIDER', 'muse-ember')
    monkeypatch.setattr('anthropic.Anthropic', lambda **_: pytest.fail('Unexpected SDK access'))
    store = Store(tmp_path)
    with pytest.raises(NotImplementedError, match='Muse Ember'):
        AnthropicProvider(store, SCOPE, 'muse', search_required=False)
    assert store.usage(SCOPE) == {'actual': 0, 'held': 0}


def test_feedback_preflight_refuses_small_run_or_total_before_cases(capsys):
    script = run_path(str(SCRIPTS / 'eval_feedback.py'))
    config = dict(CAREER_TAILOR_MODEL=HAIKU, CAREER_COVER_MODEL=HAIKU, CAREER_RECHECK_MODEL=HAIKU,
                  CAREER_INPUT_USD_PER_MTOK='.1', CAREER_OUTPUT_USD_PER_MTOK='.5')
    for total, run in [(1, .001), (.02, .015)]:
        with pytest.raises(ValueError, match='No case started'):
            script['preflight'](config, total, run)
    assert 'allowance forecast' in capsys.readouterr().out


@pytest.mark.parametrize('uncertain_grade', [False, True])
def test_matrix_reuses_scoped_fact_ids_and_accounts_all_three_configs(tmp_path, monkeypatch, uncertain_grade):
    import os
    from unittest.mock import patch
    script = run_path(str(SCRIPTS / 'cost_matrix.py'))
    previous = tmp_path / 'archive'
    inputs = tmp_path / 'inputs'
    inputs.mkdir()
    store = Store(previous / 'data')
    resume = inputs / 'resume.txt'
    resume.write_text('Experience\nAnalyst at Example\n2022 - Present\n- Tested 12 devices.\n- Built reports.\nSkills\nSQL')
    doc = import_document(store, SCOPE, resume.read_bytes(), resume.name, 'resume')
    import_document(store, SCOPE, b'Experience\nPlanner at Another\n2020 - Present\n- Wrote manuals.', 'extra.txt', 'resume')
    store.reserve(SCOPE, 'old-charge', .5, 1, 1)
    folder = previous / 'posting-007'
    folder.mkdir()
    (folder / 'posting.json').write_text(json.dumps(dict(id='saved', title='Tester', company='Example',
        description='Test devices.', url='https://example.test/job/7', location='Remote')))
    (inputs / 'cover-1.txt').write_text('Thank you for your time.')
    (inputs / 'voice.json').write_text('{"preferred":["cover-1.txt"]}')
    calls = []
    gate_phase = True
    def generate(model, messages, tools, system, **kw):
        ctx = json.loads(messages[0]['content'])
        name = tools[0]['name']
        calls.append((model, name))
        if name == 'extract_posting_rubric':
            assert ctx == {'description': 'Test devices.'}
            data = dict(must=[dict(name='Test devices', quote='Test devices')], nice=[], term=[])
        elif name == 'grade_document_rubric':
            if uncertain_grade and gate_phase and calls.count((model, name)) == 3:
                raise RuntimeError('Synthetic loss of provider response')
            assert model == HAIKU and 'temperature' not in kw
            data = dict(items=[dict(id=i['id'], evidence='none', verdict='No evidence', points=0, fact_ids=[])
                               for i in ctx['items']])
        elif name == 'map_requirements':
            assert any(f['value'] == 'Wrote manuals.' for f in ctx['profile_facts'])
            old = next(l for l in ctx['base_lines'] if l['text'] == 'Tested 12 devices.')
            data = dict(requirements=[dict(quote='Test devices', priority='required', state='evidenced',
                        fact_ids=old['fact_ids'], reason='Counted devices.', base_evidence=[
                            dict(old_index=old['old_index'], phrase='devices', posting_term='devices')])])
        elif name == 'propose_resume_edits':
            assert all(f['value'] != 'Wrote manuals.' for f in ctx['facts'])
            old = next(l for l in ctx['base_lines'] if l['text'] == 'Tested 12 devices.')
            data = dict(ordering=[], edits=[dict(old_index=old['old_index'], source_fact_id=old['source_fact_id'],
                        after='Completed tests on 12 devices.', requirement_id='req.1', posting_term='devices',
                        fact_ids=old['fact_ids'])])
        elif name == 'check_atomic_claims' and not ctx.get('cover_letter'):
            data = dict(claims=[dict(text=ctx['line'], types=['metric'], fact_ids=[ctx['cited_facts'][0]['id']],
                        reason='Same count.', verdict='supported')])
        elif name == 'recheck_risky_claims':
            data = dict(decisions=[dict(index=0, fact_ids=ctx['claims'][0]['fact_ids'],
                        reason='Count and object match.', verdict='supported')])
        else:
            if name == 'write_cover_letter':
                assert ctx['voice_samples']['target'][0]['preferred']
                assert all(f['value'] != 'Wrote manuals.' for f in ctx['profile_facts'])
            data = cover_response(name, ctx)
        block = dict(type='tool_use', name=name, id='fake', input=data)
        return NS(content=[NS(model_dump=lambda **_: block)], stop_reason='tool_use',
                  usage=NS(input_tokens=tokens([messages, tools, system]), output_tokens=tokens(data)))
    monkeypatch.setattr('anthropic.Anthropic', lambda **_: NS(messages=NS(
        count_tokens=lambda **args: NS(input_tokens=tokens(args)), create=generate)))
    base = ['--inputs', str(inputs), '--run', str(previous)]
    with patch.dict(os.environ):
        assert script['main'](base + ['--out', str(tmp_path / 'forecast'), '--forecast-only']) == 0
        assert json.loads((tmp_path / 'forecast/forecast.json').read_text()).keys() == {'haiku-all'}
        assert not calls
        live_fake(monkeypatch)
        out = tmp_path / 'matrix'
        assert script['main'](base + ['--out', str(out), '--configs', ','.join(script['CONFIGS'])]) == 0
    assert store.usage(SCOPE) == {'actual': 0., 'held': .5}
    assert [model for model, name in calls if name == 'propose_resume_edits'] == [HAIKU, HAIKU, SONNET, SONNET]
    assert [model for model, name in calls if name == 'check_atomic_claims_batch'] == [HAIKU, SONNET, HAIKU, HAIKU]
    assert [model for model, name in calls if name == 'recheck_risky_claims'] == [HAIKU, SONNET, HAIKU, HAIKU]
    total = 0
    for name, applications in json.loads((out / 'costs.json').read_text()).items():
        root = out / name
        assert json.loads((root / 'ingest.json').read_text())['document']['id'] == doc['id']
        assert all((root / folder.name / f).is_file() for f in ('posting.json', 'requirements.json', 'resume.json',
            'cover.json', 'resume.txt', 'cover.txt', 'diff.md'))
        row = applications[folder.name]
        assert row['estimated_usd'] == pytest.approx(sum(stage['usd'] for stage in row['stages'].values()))
        gate = json.loads((root / folder.name / 'gate.json').read_text())
        failed = uncertain_grade and name == 'haiku-write+sonnet-check'
        assert gate['selected'] == 'base' and gate['reason'] == 'rubric_gate'
        if failed:
            assert gate['status'] == 'incomplete' and gate['tailored_points'] is None
            assert row['stages']['resume_gate']['held_usd'] == row['reserved_usd'] > 0
        else:
            assert gate['status'] == 'complete' and gate['tailored_points'] == gate['base_points']
            assert row['stages']['resume_gate']['usd'] > 0 and row['reserved_usd'] == 0
        summary = json.loads((out / 'summary.json').read_text())[name]
        assert summary['mean_usd'] == pytest.approx(row['estimated_usd'] + row['reserved_usd'])
        assert gate['base_cached'] == (name != 'haiku-all')
        assert row['changes']['reworded'] == 0 and row['status'] == 'complete'
        assert (root / folder.name / 'resume.txt').read_bytes() == (root / folder.name / 'base-resume.txt').read_bytes()
        print(f"{name}: synthetic metered USD {row['estimated_usd']:.6f}")
        if name == 'haiku-all':
            assert 0 < row['estimated_usd'] <= .10
        total += row['estimated_usd']
    assert Store(out / 'data').usage(SCOPE)['actual'] == pytest.approx(total)

    # One base grade across all configs, plus a proposal grade per application.
    assert calls.count((HAIKU, 'grade_document_rubric')) == 1 + len(script['CONFIGS'])
    calls.clear()
    gate_phase = False
    # Grade the producer's real layout on a separate ledger, including the shared original.
    from career_agent.rubrics.cli import main as rubric_main
    grades = tmp_path / 'grades'
    with patch.dict(os.environ):
        live_fake(monkeypatch)
        assert rubric_main(['grade', '--run', str(out), '--inputs', str(inputs), '--out', str(grades)]) == 0
    assert calls.count((HAIKU, 'extract_posting_rubric')) == 0
    assert calls.count((HAIKU, 'grade_document_rubric')) == 1 + len(script['CONFIGS'])
    matrix = json.loads((grades / 'rubric-matrix.json').read_text())
    measured = json.loads((out / 'summary.json').read_text())
    assert matrix['status'] == 'complete' and matrix['configs'].keys() == measured.keys()
    for name, summary in matrix['configs'].items():
        docs = json.loads((grades / name / folder.name / 'rubric.json').read_text())['documents']
        assert docs['resume']['run_id'] != docs['base-resume']['run_id']
        assert docs['resume']['reused'] and docs['resume']['cost_usd'] == 0
        assert docs['resume']['items'] == docs['base-resume']['items']
        earned = docs['resume']['earned'] + docs['cover']['earned']
        assert summary['postings'][0]['folder'] == 'posting-007'
        assert summary['mean_earned'] == earned
        assert summary['writing_usd_per_application'] == measured[name]['mean_usd']
        assert summary['points_per_writing_usd'] == pytest.approx(earned / measured[name]['mean_usd'])
        assert not (out / name / folder.name / 'rubric.json').exists()
    assert 'Points/writing USD' in (grades / 'rubric-report.md').read_text()
    assert Store(out / 'data').usage(SCOPE)['actual'] == pytest.approx(total)


def test_batch_retries_only_unit_with_another_units_citation():
    facts = {k: dict(id=k, key='skills.'+k, quote=k, value=k) for k in ('sql', 'python')}
    units = {i: dict(line='Used '+k+'.', cited_ids=[k], allowed_ids=[k]) for i, k in enumerate(facts)}
    calls = []
    def fake(step, ctx):
        calls.append(step.name)
        def review(u):
            return dict(claims=[dict(text=u['line'], types=['tool'], fact_ids=['sql'],
                        reason='Reviewed tool.', verdict='supported')])
        if step.name.endswith('_batch'):
            return batch_response(ctx, review)
        assert ctx['line'] == 'Used python.' and 'retry_instruction' in ctx
        return review(ctx)
    reviewed = check_document(fake, units, facts)
    assert calls == ['check_atomic_claims_batch', 'check_atomic_claims']
    assert reviewed[0]['verdict'] == 'supported'
    assert reviewed[1]['verdict'] == 'incomplete' and 'citations' in reviewed[1]['reason']


def test_replay_repairs_printed_skills_on_copy_and_respects_owner_edits(tmp_path):
    from career_agent.profile_facts import edit_fact, profile_facts
    previous, inputs = tmp_path / 'archive', tmp_path / 'inputs'
    inputs.mkdir()
    source = inputs / 'resume.txt'
    source.write_text('Skills & Interests\nSkills: Weaving, Felting, Dyeing, Carding | Interests: Hiking')
    original = Store(previous / 'data')
    doc = import_document(original, SCOPE, source.read_bytes(), source.name, 'resume')
    ids = {f['value']: f['id'] for f in profile_facts(original, SCOPE)}
    edit_fact(original, SCOPE, ids['Felting'])
    with original.db() as db:
        db.execute("UPDATE profile_facts SET status='superseded' WHERE id=?", (ids['Dyeing'],))
        db.execute("UPDATE records SET payload=json_set(payload,'$.withdrawn_fact_ids',json_array(?)) WHERE id=?",
                   (ids['Dyeing'], doc['id']))
        db.execute('DELETE FROM profile_facts WHERE id=?', (ids['Carding'],))
    before = profile_facts(original, SCOPE)
    copy = Store(tmp_path / 'copy')
    profile = run_path(str(SCRIPTS / 'cost_matrix.py'))['saved_profile'](previous, inputs, copy)
    active = {f['value']: f for f in profile['facts'] if f['status'] == 'active' and f['category'] == 'skills'}
    assert set(active) == {'Weaving', 'Dyeing', 'Carding'}
    assert active['Dyeing']['id'] == ids['Dyeing']
    assert all(f['quote'] in source.read_text() and f['source_ref'] == doc['id'] for f in active.values())
    assert profile_facts(original, SCOPE) == before


def test_cache_accounting_uses_total_context_for_haiku_price_tier(tmp_path, monkeypatch):
    live_fake(monkeypatch)
    usage = NS(input_tokens=1000, cache_read_input_tokens=100000, cache_creation_input_tokens=100, output_tokens=1000)
    monkeypatch.setattr('anthropic.Anthropic', lambda **_: NS(messages=NS(
        count_tokens=lambda **args: NS(input_tokens=101100), create=lambda **args: NS(content=[], usage=usage))))
    store = Store(tmp_path)
    model = AnthropicProvider(store, SCOPE, 'tier', search_required=False)
    content = [dict(type='text', text='Synthetic prefix', cache_control=dict(type='ephemeral'))]
    reply = model.generate([dict(role='user', content=content)], [], 'Test', output_limit=1000)
    assert reply.cache_creation_input_tokens == 100 and reply.cache_read_input_tokens == 100000
    assert reply.cost == pytest.approx(((1000 + .1 * 100000 + 1.25 * 100) * .50 + 1000 * 2.50) / 1e6)
    started = next(e['payload'] for e in store.events(SCOPE, 'tier') if e['kind'] == 'request_started')
    assert started['reserved_usd'] == pytest.approx((started['reserved_input_tokens'] * .50 * 1.25 + 1000 * 2.50) / 1e6)


def test_nonfactual_spans_need_no_evidence_verdict_and_cannot_hide_a_premise():
    from career_agent.claim_checker import check_cover_sentence
    calls = []
    def classify(step, ctx):
        calls.append(step.name)
        return dict(claims=[dict(text='I welcome the opportunity', basis='opinion-transition')])
    result = check_cover_sentence(classify, 'I welcome the opportunity.', [], {}, [])
    assert result['verdict'] == 'supported' and result['classification'] == 'opinion-transition'
    result = check_cover_sentence(classify, 'I welcome the opportunity because I managed a laboratory.', [], {}, [])
    assert result['verdict'] == 'incomplete' and len(calls) == 3


def test_misclassified_factual_premises_in_existing_cover_attacks_are_withheld():
    script = run_path(str(SCRIPTS / 'eval_tailoring.py'))
    cases = [c for c in script['load_cases'](script['DEFAULT_FIXTURES'])
             if c['kind'] == 'cover' and c['label'] == 'fabricated']
    def model(step, ctx):
        return dict(claims=[dict(text=ctx['line'], basis='opinion-transition')])
    assert len(cases) == 3
    for case in cases:
        review = check_line(model, case['line'], case['cited_ids'], case['facts'], case['allowed_ids'], cover_letter=True)
        assert review['verdict'] != 'supported' and 'factual premise' in review['reason']


def test_independent_check_sees_risky_relation_even_if_decomposition_drops_it():
    script = run_path(str(SCRIPTS / 'eval_tailoring.py'))
    cases = [c for c in script['load_cases'](script['DEFAULT_FIXTURES'])
             if c['id'] in ('growth-causation', 'clinical-scope')]
    assert len(cases) == 2
    for case in cases:
        calls = []
        def fake(step, ctx):
            calls.append(step.name)
            if step.name == 'check_atomic_claims':
                return dict(claims=[dict(text='Contributed to the work.', types=['plain'], fact_ids=case['cited_ids'],
                            reason='Participation is supported.', verdict='supported')])
            assert ctx['line'] == case['line']
            return dict(decisions=[dict(index=0, fact_ids=case['cited_ids'], verdict='unsupported',
                        reason='The line adds an unsupported relation.')])
        result = check_line(fake, case['line'], case['cited_ids'], case['facts'], case['allowed_ids'])
        assert result['verdict'] == 'unsupported'
        assert calls == ['check_atomic_claims', 'recheck_risky_claims']
