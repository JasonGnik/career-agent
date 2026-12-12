"""Synthetic end-to-end checks. Fake the remote transports, keep the PR3/PR4 paths and ledger."""
import json
import os
from copy import deepcopy
from pathlib import Path
from shutil import copyfile
from types import SimpleNamespace

import httpx
import pytest
from pydantic import ValidationError

from cover_fake import cover_response
from career_agent import ats_forms, config, sources, tavily_search
from career_agent.ats_schema import ApplicationForm, FormField
from career_agent.live_eval import boards, finder, judgment, materials, runner
from career_agent.file_io import write_json
from career_agent.live_eval.materials import render_diff
from career_agent.tailoring_agent import ResumeProposal
from career_agent.live_eval.report import aggregate, read
from career_agent.providers import BudgetStop

FIXTURES = Path(__file__).parent / 'fixtures' / 'profile'
UUID = '4d6327b7-b367-4a42-9741-63c91989fdc3'
URL = 'https://jobs.lever.co/acme/abc'
JOB = dict(title='Solutions Engineer', company='Acme', location='Chicago, IL',
           description='Python experience required. SQL required. Use R for analysis. Kubernetes required.', url=URL)
TARGETS = dict(roles=['solutions engineer'], locations=['Chicago, IL'], boards={'lever': ['acme', 'gone']})


def lever():
    return dict(text=JOB['title'], hostedUrl=URL, categories={'location': JOB['location']},
                descriptionPlain=JOB['description'], lists=[dict(text='Qualifications', content='<li>SQL</li>')])


def test_board_parsers_and_verification_boundary():
    [job] = boards.parse_board('lever', 'acme', [lever()])
    assert job['location'] == 'Chicago, IL' and 'SQL' in job['description']
    assert job['id'] == 'jobs.lever.co:acme:abc'
    row = dict(title='Engineer', jobUrl=f'https://jobs.ashbyhq.com/Acme/{UUID}', location='Remote',
               address={'postalAddress': {'addressCountry': 'US'}}, isRemote=True, descriptionPlain='Build APIs')
    [job] = boards.parse_board('ashby', 'ACME', {'jobs': [row, {**row, 'isListed': False}]})
    assert job['location'] == 'Remote, US' and job['remote_status'] == 'remote'
    assert not boards.parse_board('lever', 'acme', [{**lever(), 'hostedUrl': 'https://linkedin.com/jobs/view/123456'}])
    index = boards.BoardIndex()
    assert index.verify({**JOB, 'url': 'https://www.linkedin.com/jobs/view/123456'})[0] is None
    assert index.verify({**JOB, 'url': 'https://jobs.lever.co.attacker.example/acme/abc'})[0] is None


def test_diverse_selection():
    result = {'judgments': {}, 'verified': {}}
    for k, company, score in [('1', 'Acme', 3), ('2', 'Acme', 3), ('3', 'Else', 2), ('4', 'Another', 1)]:
        result['judgments'][k] = {'score': score, 'tier': 'fit' if score >= 2 else 'out'}
        result['verified'][k] = {'company': company}
    assert [j['identity'] for j in finder.select(result, 3)] == ['1', '3', '2']


@pytest.fixture
def workspace(monkeypatch, tmp_path):
    for key in (*config.KEYS, 'CAREER_DATA_DIR', 'CAREER_CONFIG_ENV_ONLY'):
        monkeypatch.delenv(key, raising=False)
        # Track runner's subsequent changes even if the original key was absent.
        monkeypatch.setenv(key, '')
        monkeypatch.delenv(key)
    for key, value in dict(CAREER_ALLOW_LIVE='1', CAREER_RUN_CAP_USD='2', CAREER_TOTAL_CAP_USD='4',
                           ANTHROPIC_API_KEY='synthetic-anthropic', TAVILY_API_KEY='synthetic-tavily').items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(config, 'dotenv_values', lambda *a, **kw: pytest.fail('Read project dotenv'))
    inputs = tmp_path / 'inputs'
    inputs.mkdir()
    (inputs / 'targets.json').write_text(json.dumps(TARGETS))
    return inputs, tmp_path / 'out'


@pytest.mark.parametrize('key,value', [('CAREER_ALLOW_LIVE', '0'), ('CAREER_RUN_CAP_USD', 'nan'),
                                        ('CAREER_TOTAL_CAP_USD', ''), ('CAREER_RUN_CAP_USD', '0'),
                                        ('CAREER_TOTAL_CAP_USD', 'inf')])
def test_refuse_before_ledger(workspace, monkeypatch, key, value):
    inputs, out = workspace
    monkeypatch.setenv(key, value)
    with pytest.raises(runner.ConfigurationError):
        runner.run(inputs, out, ['ingest'], 1, 5, False)
    assert not out.exists()


def test_caps_and_isolation(workspace, monkeypatch):
    inputs, out = workspace
    monkeypatch.setenv('CAREER_DATA_DIR', str(inputs / 'never-used'))
    runner.run(inputs, out, ['ingest'], 1, .25, False)
    assert not (inputs / 'never-used').exists()
    assert (out / 'data' / 'application.db').exists()
    assert config.readiness()['total_cap'] == config.readiness()['run_cap'] == .25
    with pytest.raises(runner.ConfigurationError, match='fresh empty'):
        runner.run(inputs, out, ['ingest'], 1, .25, False)
    assert read(out / 'costs.json')['committed_usd'] == 0


@pytest.fixture
def remote(monkeypatch):
    """Exercise real Anthropic request construction, reservation, settlement, and Tavily extraction."""
    calls = []

    def feed(url, **kwargs):
        calls.append(url)
        if url == 'https://api.lever.co/v0/postings/acme?mode=json':
            return [lever()]
        if url == 'https://api.lever.co/v0/postings/gone?mode=json':
            response = httpx.Response(404, request=httpx.Request('GET', url))
            response.raise_for_status()
        pytest.fail('Unexpected public feed: ' + url)

    def search(query, domains, **kwargs):
        linkedin = domains == ['linkedin.com']
        calls.append('linkedin-index' if linkedin else 'ats-index')
        return {'results': [{'url': 'https://www.linkedin.com/jobs/view/123456' if linkedin else URL + '?utm_source=index',
                             'title': JOB['title'], 'content': JOB['description']}], 'usage': {'credits': 1}}

    def create(*, messages, tools, **kwargs):
        context = json.loads(messages[0]['content'])
        name = tools[0]['name'] if tools else 'extract'
        calls.append(name)
        if name not in ('extract', 'extract_profile_facts'):
            from datetime import date
            assert date.today().isoformat() in kwargs['system']
        if name == 'extract':
            assert kwargs['model'] == 'claude-haiku-5-5'
            item = {**JOB, 'url': context['sources'][0]['url']}
            block = {'type': 'text', 'text': json.dumps({'jobs': [item]})}
        else:
            if name == 'extract_profile_facts':
                fixture = 'resume.docx' if 'Robin Fixture' in context['document_text'] else 'resume.txt'
                reference = json.loads((FIXTURES / (fixture + '.expected.json')).read_text())
                data = {'facts': [dict(category=k.split('.')[0], key=k, value=v, quote=v)
                                  for k, v in reference.items()]}
                assert kwargs['tool_choice'] == dict(type='tool', name=name, disable_parallel_tool_use=True)
                assert kwargs['model'] == 'claude-haiku-5-5'
            elif name == 'rate_posting':
                assert kwargs['model'] == 'claude-haiku-5-5'
                data = {'tier': 'fit', 'score': 3, 'reason': 'Target role in Chicago.'}
            elif name == 'map_requirements':
                assert kwargs['model'] == 'claude-haiku-5-5'
                data = {'requirements': []}
            elif name == 'propose_resume_edits':
                assert kwargs['model'] == 'claude-haiku-5-5'
                line = next(line for line in context['base_lines'] if line['editable'])
                data = {'ordering': [], 'edits': [{'old_index': line['old_index'], 'source_fact_id': line['source_fact_id'], 'fact_ids': line['fact_ids'],
                                                  'requirement_id': 'unknown', 'posting_term': 'submarines',
                                                  'after': 'Built 50 new submarines.'}]}
            elif name in ('read_letter_instructions', 'write_cover_letter', 'check_atomic_claims', 'check_atomic_claims_batch'):
                if name == 'write_cover_letter':
                    assert context['voice_samples']['target'][0]['excerpt']
                    assert kwargs['model'] == 'claude-haiku-5-5'
                data = cover_response(name, context)
            elif name == 'extract_posting_rubric':
                assert set(context) == {'description'}
                assert 'temperature' not in kwargs and tools[0]['strict']
                data = dict(must=[dict(name='SQL', quote='SQL')], nice=[], term=[])
            elif name == 'grade_document_rubric':
                assert kwargs['model'] == 'claude-haiku-5-5' and 'temperature' not in kwargs
                assert tools[0]['strict'] and 'variant' not in context
                assert ('original_resume' in context) != ('voice_samples' in context)
                data = {'items': [dict(id=i['id'], points=0, verdict='Missing', evidence='none', fact_ids=[])
                                  for i in context['items']]}
            elif name == 'extract_requirements':
                assert 'facts' not in context and 'qualification_facts' not in context
                data = {'quotes': ['Python experience required.', 'SQL required.', 'Use R for analysis.',
                                   'Kubernetes required.', 'Invented qualification']}
            elif name == 'assess_requirements':
                facts = {f['key']: f for f in context['qualification_facts']}
                data = {'requirements': [
                    dict(requirement_quote='Python experience required.', category='B', reason='Invalid citation.',
                         fact_id='invented', fact_quote='Python', resume_quote=None),
                    dict(requirement_quote='SQL required.', category='C', reason='Appears under Skills.',
                         fact_id=facts['skills.sql']['id'], fact_quote='SQL', resume_quote='SQL'),
                    dict(requirement_quote='Use R for analysis.', category='B', reason='Skill named without a work example.',
                         fact_id=facts['skills.r']['id'], fact_quote='R', resume_quote=None),
                    dict(requirement_quote='Kubernetes required.', category='A', reason='No evidence.',
                         fact_id=None, fact_quote=None, resume_quote=None),
                ]}
            else:
                pytest.fail('Unexpected tool ' + name)
            block = {'type': 'tool_use', 'name': name, 'input': data, 'id': 'test-call'}
        return SimpleNamespace(content=[SimpleNamespace(model_dump=lambda **kw: block)],
                               usage=SimpleNamespace(input_tokens=60, output_tokens=30),
                               stop_reason='tool_use' if block['type'] == 'tool_use' else 'end_turn')
    def read_form(posting, *, get_only):
        assert get_only
        fields = [FormField(id='email', name='email', label='Email', type='email', raw_type='email', required=True)]
        return ApplicationForm(ats=posting.ats, board=posting.board, job_id=posting.job_id, title=JOB['title'],
                               source_url=posting.source_url, apply_url=posting.apply_url, fields=fields)
    monkeypatch.setattr(ats_forms, 'read_form', read_form)
    monkeypatch.setattr(sources, 'public_feed', feed)
    monkeypatch.setattr(tavily_search, 'search', search)
    monkeypatch.setattr('anthropic.Anthropic', lambda **kwargs: SimpleNamespace(
        messages=SimpleNamespace(count_tokens=lambda **kw: SimpleNamespace(input_tokens=100), create=create)))
    return calls


def test_end_to_end_with_checkpoints(workspace, remote):
    inputs, out = workspace
    copyfile(FIXTURES / 'resume.docx', inputs / 'resume.docx')
    copyfile(FIXTURES / 'resume.pdf', inputs / 'cover-example.pdf')
    assert runner.run(inputs, out, ['finder'], 1, 1, False) == 0
    found = read(out / 'finder.json')
    assert found['arms']['tavily'] == dict(found=1, unique=1, duplicates=0, real_open=1, judged=1, relevant=1)
    assert found['overlap'] == ['jobs.lever.co:acme:abc']
    assert found['errors'] == [{'ats': 'lever', 'board': 'gone', 'reason': 'HTTP 404'}]
    assert remote.count('rate_posting') == 1 and 'linkedin-index' not in remote
    assert len(found['queries']) == 1 and 'linkedin.com' not in found['queries'][0]['domains']
    before = read(out / 'costs.json')['committed_usd']
    for stage in ('forms', 'select', 'tailor', 'gap', 'costs'):
        assert runner.run(inputs, out, [stage], 1, 5, True) == 0
    profile = read(out / 'ingest.json')
    assert profile['fact_count'] > 20 and {f['source_kind'] for f in profile['facts']} == {'resume'}
    assert read(out / 'gap.json')['totals'] == {'A': 1, 'B': 1, 'C': 1, 'unverified': 1}
    posting = out / 'posting-001'
    assert all((posting / file).is_file() for file in ('posting.json', 'cover.txt', 'resume.txt', 'diff.md', 'gap.json'))
    diff = (posting / 'diff.md').read_text()
    assert 'Built 50 new submarines.' in diff and 'unsupported' in diff
    assert 'submarines' not in (posting / 'resume.txt').read_text()
    costs = read(out / 'costs.json')
    assert costs['cap_usd'] == 1 and costs['total']['held_usd'] == 0
    discovery_cost = before - costs['stages']['ingest']['usd']
    assert 0 < discovery_cost < before
    assert sum(costs['arms_usd'].values()) == pytest.approx(discovery_cost)
    assert costs['total']['usd'] == pytest.approx(before + costs['per_posting'][found['overlap'][0]]['usd'])
    assert costs['per_posting'][found['overlap'][0]]['input_tokens'] == 13*60
    assert costs['stages']['resume_gate']['input_tokens'] == 2*60
    assert read(out / 'forms.json')['supported'] == 1
    goals = read(out / 'goals.json')
    sources = goals['discovery']['sources']
    assert len(sources) == 3 and sources['lever/gone']['found'] == 0
    assert sum(r['usd'] for r in sources.values()) == pytest.approx(discovery_cost)
    assert sources['Tavily ATS']['relevance_rate'] == 1 and 'Tavily LinkedIn identify' not in sources
    assert len(goals['discovery']['overlaps']) == 1
    assert {r['document'] for r in goals['writing']} == {'cover', 'base-resume', 'resume'}
    assert 'rubric-report.md' in (out / 'report.md').read_text()
    docs = read(posting / 'rubric.json')['documents']
    assert docs['resume']['reused'] and docs['resume']['items'] == docs['base-resume']['items']
    assert remote.count('grade_document_rubric') == 3
    assert remote.count('extract_posting_rubric') == 1
    report = (out / 'report.md').read_text()
    assert all(text in report for text in ('Goal 1', 'Goal 2', 'Goal 3', "What I'd change", 'HTTP 404',
                                           'Boards auto-added this run', 'Which sources scale', 'Human relevance review'))
    assert report.index('Goal 1') < report.index('Goal 2') < report.index('Goal 3')
    assert remote.count('extract') == 0


def test_missing_resume_and_budget_stop(workspace, remote):
    inputs, out = workspace
    assert runner.run(inputs, out, runner.STAGES, 1, 1, False) == 0
    state = read(out / 'run.json')
    assert state['stages']['finder'] == 'complete'
    assert all(state['stages'][s] == 'skipped' for s in ('ingest', 'tailor', 'select', 'gap'))
    assert 'No usable resume' in (out / 'report.md').read_text() and 'propose_resume_edits' not in remote

    other = out.with_name('capped')
    # Refuse the estimated remaining work before sending even the first search.
    assert runner.run(inputs, other, runner.STAGES, 1, .01, False) == 0
    assert read(other / 'run.json')['stages']['finder'] == 'budget stop'
    assert not (other / 'finder.json').exists()
    assert read(other / 'costs.json')['committed_usd'] == 0
    assert remote.count('ats-index') == 1
    assert read(other / 'run.json')['forecasts'][0]['projected_usd'] > .01
    assert 'Partial report' in (other / 'report.md').read_text()


def test_aggregate_held_and_settled_costs():
    events = []
    def event(kind, **payload):
        events.append(dict(run_id='r', kind=kind, payload=payload))
    event('eval_unit', stage='finder', arms=['tavily'])
    event('search_usage', charge_id='s', estimated_usd=.008)
    event('eval_unit', stage='tailor', posting='p')
    event('usage', charge_id='m', estimated_usd=.02, input_tokens=64, output_tokens=16)
    event('eval_unit', stage='cover', posting='p')
    event('request_started', charge_id='h')
    charges = [dict(id='s', actual=.008), dict(id='m', actual=.02), dict(id='h', actual=None, reserved=.1)]
    costs = aggregate(events, charges, [{'identity': 'p'}], 1)
    assert costs['committed_usd'] == .128 and costs['remaining_usd'] == .872
    assert costs['per_posting']['p'] == dict(input_tokens=64, cache_creation_input_tokens=0, cache_read_input_tokens=0, output_tokens=16, usd=.02, held_usd=.1)
    assert costs['finder_usd_per_selected'] == .008


def test_diff_escapes_posting_text():
    requirement = dict(quote='<bad>|text', priority='required', state='unknown', base_indices=[], fact_ids=[], reason='No evidence')
    diff = render_diff(dict(diff=[], flags=[], requirement_map=dict(status='complete', counts={'unknown': 1},
                                                                    requirements=[requirement])))
    assert '&lt;bad&gt;&#124;text' in diff and 'unknown: 1' in diff


def test_verifier_budget_stop_prevents_further_calls(workspace, remote, monkeypatch):
    inputs, out = workspace
    copyfile(FIXTURES / 'resume.docx', inputs / 'resume.docx')
    def structured(store, scope, rid, provider, tool, context, *args):
        if tool['name'] == 'map_requirements':
            line = next(row for row in context['base_lines'] if row['text'] == 'Published a synthetic data guide.')
            return dict(requirements=[dict(quote='analysis', state='evidenced', priority='required',
                        fact_ids=line['fact_ids'], reason='Data guide.', base_evidence=[
                            dict(old_index=line['old_index'], phrase='data guide', posting_term='analysis')])])
        if tool['name'] == 'propose_resume_edits':
            line = next(row for row in context['base_lines'] if row['text'] == 'Published a synthetic data guide.')
            return {'ordering': [], 'edits': [{'old_index': line['old_index'], 'source_fact_id': line['source_fact_id'], 'fact_ids': line['fact_ids'],
                                               'requirement_id': 'req.1', 'posting_term': 'analysis',
                                               'after': 'Published a synthetic data analysis guide.'}]}
        assert tool['name'] == 'check_atomic_claims'
        raise BudgetStop('Verifier reservation exceeded the cap')

    monkeypatch.setattr('career_agent.claim_checker.structured_result', structured)
    assert runner.run(inputs, out, runner.STAGES, 1, 1, False) == 0
    assert read(out / 'run.json')['stages']['tailor'] == 'budget stop'
    assert not (out / 'posting-001' / 'cover.txt').exists()
    assert 'Verifier reservation' in (out / 'report.md').read_text()


def test_workday_public_api_filters_closed_and_unreadable_pages(monkeypatch):
    job = {**JOB, 'url': 'https://acme.wd5.myworkdayjobs.com/en-US/Public/job/Chicago/Engineer_JR42'}
    info = {'jobReqId': 'JR42', 'title': 'Engineer', 'jobDescription': '<p>Build APIs</p>'}
    def fetch(url):
        assert url == 'https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/Public/job/Chicago/Engineer_JR42'
        return {'jobPostingInfo': info}
    monkeypatch.setattr(sources, 'public_feed', fetch)
    index = boards.BoardIndex()
    assert index.verify(job)[0]['description'] == 'Build APIs'
    info['canApply'] = False
    assert index.verify(job)[0] is None
    assert index.verify({**job, 'url': 'https://acme.wd5.myworkdayjobs.com/en-US/Public/search'})[0] is None


def test_failed_stage_records_redacted_diagnostic(workspace, remote, monkeypatch, capsys):
    inputs, out = workspace
    copyfile(FIXTURES / 'resume.txt', inputs / 'resume.txt')
    diagnostic = 'The tailored resume has a nonprinting character.'
    def fail(*args):
        raise ValueError(diagnostic + ' synthetic-anthropic synthetic-tavily '
                         'Bearer private-test-token x-api-key=another-test-key')
    monkeypatch.setattr(runner, 'write_materials', fail)
    assert runner.run(inputs, out, runner.STAGES, 1, 1, False) == 1
    events = read(out / 'trace.json')['events']
    [failure] = [e['payload'] for e in events if e['kind'] == 'stage_failed']
    assert failure['error_type'] == 'ValueError' and failure['stage'] == 'tailor'
    assert diagnostic in failure['message'] and '[redacted]' in failure['message']
    report = (out / 'report.md').read_text()
    assert failure['message'] in report
    captured = capsys.readouterr()
    outputs = report + (out / 'run.json').read_text() + json.dumps(events) + captured.out + captured.err
    for secret in ('synthetic-anthropic', 'synthetic-tavily', 'private-test-token', 'another-test-key'):
        assert secret not in outputs


@pytest.fixture
def judge_reply(monkeypatch):
    events = []
    store = SimpleNamespace(event=lambda scope, rid, kind, payload: events.append((kind, payload)))
    monkeypatch.setattr(judgment, 'create_provider', lambda *args, **kwargs: object())

    def evaluate(schema, raw):
        def reply(store, scope, rid, provider, tool, context, system, stage, limit):
            if schema is not ResumeProposal:
                assert 'Keep the explanation under 60 words.' in system
            return deepcopy(raw)
        monkeypatch.setattr(judgment, 'structured_result', reply)
        return judgment.judge(store, 'test', schema, 'test_tool', 'Check evidence.', {}, 350).model_dump()

    return evaluate, events


@pytest.mark.parametrize('length', [650, 800, 801])
def test_relevance_explanation_limit(judge_reply, length):
    evaluate, events = judge_reply
    text = 'x' * length
    decision = evaluate(finder.Relevance, {'tier': 'fit', 'score': 2, 'reason': text})
    assert decision['score'] == 2 and decision['reason'] == (text if length <= 800 else 'x' * 799 + '…')
    expected = {'tool': 'test_tool', 'field': 'reason', 'original_length': length, 'max_length': 800}
    assert events == ([] if length <= 800 else [('judge_reason_truncated', expected)])


def test_judge_clips_nested_explanations_only(judge_reply):
    evaluate, events = judge_reply
    long = 'a' * 902
    short = long[:799] + '…'
    row = dict(requirement_quote=long[:900], category='C', reason=long,
               fact_id=long, fact_quote=long, resume_quote=long)
    assert evaluate(materials.Coverage, {'requirements': [row]}) == {'requirements': [{**row, 'reason': short}]}
    assert [payload['field'] for kind, payload in events if kind == 'judge_reason_truncated'] == [
        'requirements[0].reason']

    for schema, raw in [
        (finder.Relevance, {'score': '2', 'reason': 'Valid explanation.'}),
        (materials.Coverage, {'requirements': [{**row, 'requirement_quote': long}]}),
        (ResumeProposal, {'ordering': [], 'edits': [dict(old_index=0, after=long * 2, fact_ids=['c1'])]})]:
        with pytest.raises(ValidationError):
            evaluate(schema, raw)


def test_rejudge_from_checkpoint_only(workspace, remote, monkeypatch):
    inputs, out = workspace
    with monkeypatch.context() as initial:
        feed = sources.public_feed
        def two_postings(url, **kwargs):
            rows = feed(url, **kwargs)
            return [*rows, {**lever(), 'hostedUrl': URL + '2', 'descriptionPlain': 'French fluency required.'}]
        initial.setattr(sources, 'public_feed', two_postings)

        reply = judgment.structured_result
        def legacy_result(store, scope, rid, provider, tool, context, *args):
            data = reply(store, scope, rid, provider, tool, context, *args)
            if 'Python' in context['posting']['description']:
                raise ValueError('Invalid relevance judgment')
            return {**data, 'tier': 'out', 'score': 0}
        initial.setattr(judgment, 'structured_result', legacy_result)
        assert runner.run(inputs, out, runner.STAGES, 1, 1, False) == 0

    before = read(out / 'finder.json')
    [failed] = [e['identity'] for e in before['errors'] if e['reason'] == 'Invalid relevance judgment']
    assert len(before['judgments']) == 1 and failed not in before['judgments']
    assert before['arms']['boards']['judged'] == 1
    assert before['linkedin'] == {'identified': 0, 'resolved': 0}
    forms = (out / 'forms.json').read_bytes()
    spent = read(out / 'costs.json')['committed_usd']
    remote.clear()
    monkeypatch.delenv('TAVILY_API_KEY')
    monkeypatch.setattr(ats_forms, 'read_form', lambda *a, **kw: pytest.fail('Repeated a form read'))
    monkeypatch.setattr(finder, 'BoardIndex', lambda: pytest.fail('Repeated discovery'))
    # The original inputs are no longer needed to reconstruct the prompts.
    (inputs / 'targets.json').unlink()
    args = ['--inputs', str(inputs), '--out', str(out), '--continue', '--rejudge']
    mask = os.umask(0o077)
    try:
        assert runner.main(args) == 0
        assert remote == ['rate_posting']
        state = read(out / 'run.json')
        assert state['forecasts'][-1]['postings'] == 1
        assert list(state['forecasts'][-1]['stages']) == ['rejudge']
        assert state['invocations'][-1]['stages'] == ['rejudge']
        assert state['stages']['rejudge'] == 'complete'
        assert state['cap_usd'] == 1
        after = read(out / 'finder.json')
        for key in ('observations', 'queries', 'boards', 'targets', 'overlap'):
            assert after[key] == before[key]
        assert after['judgments'] == {**before['judgments'], failed: {'tier': 'fit', 'score': 3, 'reason': 'Target role in Chicago.', 'stretch_evidence': [], 'gaps': []}}
        assert after['errors'] == [e for e in before['errors'] if e.get('identity') != failed]
        assert after['arms']['boards']['judged'] == 2
        sources_report = read(out / 'goals.json')['discovery']['sources']
        assert sources_report['lever/acme']['relevance_rate'] == .5
        costs = read(out / 'costs.json')
        assert costs['committed_usd'] > spent
        assert sum(costs['source_usd'].values()) == pytest.approx(costs['committed_usd'])
        assert '1 newly relevant' in (out / 'report.md').read_text()
        assert (out / 'forms.json').read_bytes() == forms
        monkeypatch.delenv('ANTHROPIC_API_KEY')
        assert runner.main(args) == 0
        assert remote == ['rate_posting']
        assert read(out / 'costs.json') == costs
    finally:
        os.umask(mask)


def test_rejudge_requires_checkpoint_and_respects_remaining_budget(workspace, remote, monkeypatch):
    inputs, out = workspace
    with pytest.raises(runner.ConfigurationError, match='original ledger'):
        runner.run(inputs, out, [], 1, 1, False, rejudge=True)
    runner.run(inputs, out, ['ingest'], 1, 1, False)
    with pytest.raises(runner.ConfigurationError, match='finder.json'):
        runner.run(inputs, out, [], 1, 1, True, rejudge=True)
    with monkeypatch.context() as initial:
        def invalid(*args):
            raise ValueError('Invalid relevance judgment')
        initial.setattr(finder, 'judge', invalid)
        runner.run(inputs, out, ['finder'], 1, 1, True)
    checkpoint = read(out / 'finder.json')
    assert len(checkpoint['verified']) == 1 and not checkpoint['judgments']
    remote.clear()
    spent = read(out / 'costs.json')['committed_usd']
    assert runner.run(inputs, out, [], 1, spent + .00001, True, rejudge=True) == 0
    assert read(out / 'run.json')['stages']['rejudge'] == 'budget stop'
    assert read(out / 'finder.json') == checkpoint
    assert read(out / 'costs.json')['committed_usd'] == spent
    assert not remote


def test_text_resume_and_mixed_voice_samples(workspace, remote):
    inputs, out = workspace
    copyfile(FIXTURES / 'resume.txt', inputs / 'resume.txt')
    copyfile(FIXTURES / 'resume.pdf', inputs / 'cover-2.pdf')
    voice = 'I enjoy solving fictional problems with an interdisciplinary team.'
    (inputs / 'cover-1.txt').write_text(voice, encoding='utf-8-sig')
    (inputs / 'cover-3.txt').write_text('A different and informal voice.')
    (inputs / 'voice.json').write_text(json.dumps({'preferred': ['cover-1.txt', 'cover-2.pdf']}))
    assert runner.run(inputs, out, ['ingest'], 1, 1, False) == 0
    imported = read(out / 'ingest.json')
    assert imported['document'] and any(f['key'] == 'skills.python' for f in imported['facts'])
    assert [s['file'] for s in imported['voice_samples']] == ['cover-1.txt', 'cover-2.pdf', 'cover-3.txt']
    assert [s['preferred'] for s in imported['voice_samples']] == [True, True, False]
    assert imported['voice_samples'][0]['excerpt'] == voice
    assert all(f['source_kind'] == 'resume' and voice not in f['quote'] for f in imported['facts'])
    copyfile(FIXTURES / 'resume.docx', inputs / 'resume.docx')
    with pytest.raises(runner.ConfigurationError, match='Choose one'):
        runner.run(inputs, out, ['ingest'], 1, 1, True)


def test_level_preferences(workspace):
    inputs, _ = workspace
    defaults = runner.targets_at(inputs)
    assert defaults['candidate_level'] == ''
    assert defaults['exclude_levels'] == []
    path = inputs / 'targets.json'
    path.write_text(json.dumps({'candidate_level': 'early career', 'exclude_levels': []}))
    assert runner.targets_at(inputs)['exclude_levels'] == []
    for prefs in ({'candidate_level': 2}, {'exclude_levels': 'senior'}, {'exclude_levels': ['']}):
        path.write_text(json.dumps(prefs))
        with pytest.raises(runner.ConfigurationError):
            runner.targets_at(inputs)


def test_rejudge_all_after_adding_resume(workspace, remote, monkeypatch):
    inputs, out = workspace
    args = ['--inputs', str(inputs), '--out', str(out), '--continue']
    # Start with a role-only run. The fake initial judge scores all three jobs relevant.
    feed = sources.public_feed
    def three_postings(url, **kwargs):
        rows = feed(url, **kwargs)
        return [*rows, {**lever(), 'hostedUrl': URL.replace('abc', '001'), 'text': 'Staff Solutions Engineer'},
                {**lever(), 'hostedUrl': URL.replace('abc', '002'), 'descriptionPlain': 'Requires 8 years of experience.'}]
    monkeypatch.setattr(sources, 'public_feed', three_postings)
    assert runner.run(inputs, out, None, 1, 1, False) == 0
    original = read(out / 'finder.json')
    assert len(original['judgments']) == 3
    remote.clear()
    monkeypatch.delenv('TAVILY_API_KEY')
    monkeypatch.setattr(finder, 'BoardIndex', lambda: pytest.fail('Discovery was repeated'))
    level = 'Early career, 1.5 years as a project manager'
    (inputs / 'targets.json').write_text(json.dumps({'candidate_level': level, 'exclude_levels': ['staff']}))
    copyfile(FIXTURES / 'resume.txt', inputs / 'resume.txt')

    mask = os.umask(0o077)
    try:
        assert runner.main(args) == 0
        assert not read(out / 'ingest.json')['document']  # bare continuation respects skipped stages
        assert runner.main([*args, '--stages', 'ingest', 'select', '--max-postings', '3']) == 0
        facts = materials.qualifications(read(out / 'ingest.json')['facts'])
        assert facts and len(read(out / 'select.json')) == 3 and remote == ['extract_profile_facts']
        remote.clear()
        assert 'No usable resume' not in (out / 'report.md').read_text()

        reply = judgment.structured_result
        def rescore(store, scope, rid, provider, tool, context, system, *rest):
            data = reply(store, scope, rid, provider, tool, context, system, *rest)
            assert context['facts'] == facts and context['candidate_level'] == level
            assert context['exclude_levels'] == ['staff'] and context['roles'] == TARGETS['roles']
            assert 'years alone never justify out' in system and '8 or more years' in system
            if 'Staff' in context['posting']['title']:
                return dict(tier='out', score=0, reason='This opening targets staff engineers.', reason_group='Excluded level')
            if '8 years' in context['posting']['description']:
                return dict(tier='out', score=0, reason='Requires 8 years versus 1.5 years.', reason_group='Required experience')
            return data
        monkeypatch.setattr(judgment, 'structured_result', rescore)
        before = read(out / 'costs.json')['committed_usd']
        assert runner.main([*args, '--rejudge-all']) == 0
        found = read(out / 'finder.json')
        assert read(out / 'run.json')['stages']['select'] == 'pending'
        assert found['judgments_v1'] == original['judgments']
        assert found['arms']['boards']['relevant'] == 1
        for key in ('queries', 'boards', 'observations'):
            assert found[key] == original[key]
        assert remote == ['rate_posting'] * 3
        forecast = read(out / 'run.json')['forecasts'][-1]
        assert forecast['postings'] == 3 and forecast['stages']['rejudge-all'] > 0
        assert read(out / 'costs.json')['committed_usd'] > before
        report = (out / 'report.md').read_text()
        assert '2 moved from relevant to not relevant among 3' in report
        assert '| Required experience | 1 | Requires 8 years' in report
        assert '| Excluded level | 1 | This opening' in report
        assert runner.main([*args, '--rejudge-all']) == 0
        assert read(out / 'finder.json')['judgments_v1'] == original['judgments']
        assert runner.main([*args, '--stages', 'forms', 'select']) == 0
        [selected] = read(out / 'select.json')
        assert selected['slot'] == 3 and read(out / 'posting-003' / 'posting.json') == selected
        assert read(out / 'posting-001' / 'posting.json')['title'] == 'Staff Solutions Engineer'
        assert selected['judgment'] == found['judgments'][selected['identity']]
        assert list(read(out / 'forms.json')['jobs']) == [selected['identity']]
        assert remote == ['rate_posting'] * 6
        def incomplete(*args, **kwargs):
            raise ValueError('Incomplete tool result')
        monkeypatch.setattr(judgment, 'structured_result', incomplete)
        assert runner.main([*args, '--rejudge-all']) == 0
        partial = read(out / 'finder.json')
        assert partial['judgments_v1'] == original['judgments'] and not partial['judgments']
        assert not finder.select(partial, 3)
        assert '3 verified postings still need a current score' in (out / 'report.md').read_text()
    finally:
        os.umask(mask)


def test_full_rejudge_gate_and_forecast_refusal(workspace, remote):
    inputs, out = workspace
    with pytest.raises(runner.ConfigurationError, match='requires --continue'):
        runner.run(inputs, out, None, 1, 1, False, rejudge_all=True)
    runner.run(inputs, out, ['finder'], 1, 1, False)
    checkpoint = read(out / 'finder.json')
    spent = read(out / 'costs.json')['committed_usd']
    remote.clear()
    runner.run(inputs, out, None, 1, spent + .000001, True, rejudge_all=True)
    assert not remote and read(out / 'finder.json') == checkpoint
    assert read(out / 'run.json')['stages']['rejudge-all'] == 'budget stop'


def test_explicit_writing_reruns_and_pending_forms(workspace, remote, monkeypatch):
    inputs, out = workspace
    copyfile(FIXTURES / 'resume.docx', inputs / 'resume.docx')
    copyfile(FIXTURES / 'resume.pdf', inputs / 'cover-1.pdf')
    assert runner.run(inputs, out, None, 1, 1, False) == 0
    remote.clear()
    assert runner.run(inputs, out, ['tailor'], 1, 1, True) == 0
    assert remote.count('grade_document_rubric') == 2 and remote.count('propose_resume_edits') == 2
    assert runner.run(inputs, out, ['compare'], 1, 1, True) == 0
    assert remote.count('grade_document_rubric') == 4 and remote.count('propose_resume_edits') == 2

    remote.clear()
    called = []
    inspect_form = ats_forms.read_form
    def track_form(posting, **kwargs):
        called.append(posting.job_id)
        return inspect_form(posting, **kwargs)
    monkeypatch.setattr(ats_forms, 'read_form', track_form)
    assert runner.run(inputs, out, None, 1, 1, True) == 0
    assert not called
    state = read(out / 'run.json')
    state['stages']['forms'] = 'pending'
    write_json(out / 'run.json', state)
    assert runner.run(inputs, out, None, 1, 1, True) == 0
    assert called == ['abc'] and not remote


def test_finder_report_learns_then_scans_saved_board(workspace, remote, monkeypatch):
    inputs, out = workspace
    targets = {**TARGETS, 'boards': {}, 'max_boards_per_run': 0}
    (inputs / 'targets.json').write_text(json.dumps(targets))
    assert runner.run(inputs, out, ['finder'], 1, 1, False) == 0
    first = read(out / 'finder.json')
    [added] = first['boards_auto_added']
    assert added['ats'] == 'lever' and added['source_posting'] == URL and added['first_seen']
    assert not first['boards'] and first['jobs_via_auto_added_boards'] == 0
    assert not first['verified'] and 'rate_posting' not in remote
    (inputs / 'targets.json').write_text(json.dumps({**targets, 'max_boards_per_run': 1}))

    def search(query, domains, **kwargs):
        assert 'jobs.smartrecruiters.com' in domains and 'linkedin.com' not in domains
        return {'results': [], 'usage': {'credits': 1}}
    monkeypatch.setattr(tavily_search, 'search', search)
    feed = sources.public_feed
    def listings(url, **kwargs):
        return [*feed(url, **kwargs), {**lever(), 'hostedUrl': URL + '2'},
                {**lever(), 'hostedUrl': URL + '3', 'categories': {'location': 'Boston'}}]
    monkeypatch.setattr(sources, 'public_feed', listings)
    assert runner.run(inputs, out, ['finder'], 1, 1, True) == 0
    second = read(out / 'finder.json')
    assert second['boards_auto_added'] == [] and second['jobs_via_auto_added_boards'] == 2
    assert second['boards'][0]['origin'] == 'discovered'
    assert second['arms']['tavily']['found'] == 0 and len(second['verified']) == 2
    assert 'Unique jobs found via auto-added boards: 2' in (out / 'report.md').read_text()


@pytest.mark.parametrize('limit', [True, -1, 2.5, 51])
def test_invalid_board_bound(workspace, limit):
    inputs, _ = workspace
    (inputs / 'targets.json').write_text(json.dumps({'max_boards_per_run': limit}))
    with pytest.raises(runner.ConfigurationError, match='max_boards_per_run'):
        runner.targets_at(inputs)


def test_rejudge_score_only_baseline_keeps_supported_stretches(workspace, remote, monkeypatch):
    inputs, out = workspace
    copyfile(FIXTURES / 'resume.txt', inputs / 'resume.txt')
    feed = sources.public_feed
    def listings(url, **kwargs):
        return [*feed(url, **kwargs),
                {**lever(), 'hostedUrl': URL + '2', 'text': 'Senior Solutions Engineer', 'descriptionPlain': '5–6 years required. SQL.'},
                {**lever(), 'hostedUrl': URL + '3', 'text': 'Principal Solutions Engineer'}]
    monkeypatch.setattr(sources, 'public_feed', listings)
    assert runner.run(inputs, out, ['finder'], 3, 1, False) == 0
    old = read(out / 'finder.json')
    # The old rubric judged all three results by score alone.
    for job in old['verified'].values():
        for field in ('fit_tier', 'stretch_evidence', 'stretch_gaps', 'judgment'):
            del job[field]
    for j in old['judgments'].values():
        for field in ('tier', 'stretch_evidence', 'gaps'):
            del j[field]
    write_json(out / 'finder.json', old)
    assert not finder.select(old, 3)
    fact = next(f for f in materials.qualifications(read(out / 'ingest.json')['facts']) if f['key'] == 'skills.sql')
    def assess(store, scope, rid, provider, tool, context, system, *args):
        assert tool['name'] == 'rate_posting'
        assert context['exclude_levels'] == [] and 'never justify out' in system
        if 'Senior' in context['posting']['title']:
            return dict(tier='stretch', score=1, reason='SQL overlaps; greater tenure requested.',
                        stretch_evidence=[fact['id'], fact['id']], gaps=['5–6 years requested'])
        if 'Principal' in context['posting']['title']:
            return dict(tier='out', score=3, reason='Principal-level opening.')
        return dict(tier='fit', score=1, reason='Realistic duties for this candidate.')
    monkeypatch.setattr(judgment, 'structured_result', assess)
    assert runner.run(inputs, out, [], 3, 1, True, rejudge_all=True) == 0
    assert runner.run(inputs, out, ['forms', 'select'], 3, 1, True) == 0
    after = read(out / 'finder.json')
    assert after['judgments_v1'] == old['judgments']
    assert after['observations'] == old['observations']
    fit, stretch = read(out / 'select.json')
    assert [fit['fit_tier'], stretch['fit_tier']] == ['fit', 'stretch']
    assert stretch['stretch_evidence'] == [fact['id']] and stretch['stretch_gaps'] == ['5–6 years requested']
    assert read(out / 'posting-002/posting.json') == stretch
    assert after['verified'][stretch['identity']]['fit_tier'] == 'stretch'
    assert set(read(out / 'forms.json')['jobs']) == {fit['identity'], stretch['identity']}
    metrics = read(out / 'goals.json')['discovery']['sources']
    assert metrics['lever/acme']['tier_counts'] == dict(fit=1, stretch=1, out=1, score_only=0, unjudged=0)
    assert metrics['lever/acme']['previous_tier_counts']['score_only'] == 3
    assert metrics['Tavily ATS']['tier_counts']['fit'] == 1
    report = (out / 'report.md').read_text()
    assert '| lever/acme | Baseline | 0 | 0 | 0 | 3 | 0 |' in report
    assert '| lever/acme | Current | 1 | 1 | 1 | 0 | 0 |' in report


@pytest.mark.parametrize('ids,gaps', [
    ([], ['Level']), (['known'], []), (['known'], ['   ']), (['invented'], ['Level']),
])
def test_stretch_requires_real_overlap_and_gaps(monkeypatch, ids, gaps):
    job = {**JOB, 'title': 'Mid-level Solutions Engineer'}
    result = dict(verified={'x': job}, judgments={}, observations={'boards': [], 'tavily': []},
                  targets=TARGETS, errors=[])
    def assess(*args):
        return finder.Relevance(tier='stretch', score=2, reason='Adjacent role.', stretch_evidence=ids, gaps=gaps)
    monkeypatch.setattr(finder, 'judge', assess)
    finder.judge_missing(SimpleNamespace(event=lambda *args: None), result, [{'id':'known'}])
    assert not result['judgments'] and not finder.select(result, 1)
    assert result['errors'] == [{'identity': 'x', 'reason': 'Invalid relevance judgment'}]


def test_fit_precedes_stretch_even_across_employers_and_overlap_breaks_stretch_ties():
    rows = [('1', 'fit', 1, [], 'A'), ('2', 'stretch', 3, ['f1'], 'B'),
            ('3', 'stretch', 1, ['f2', 'f3'], 'A'), ('4', 'fit', 2, [], 'A'),
            ('5', 'out', 3, [], 'C')]
    result = {'verified': {}, 'judgments': {}}
    for key, tier, score, ids, company in rows:
        result['verified'][key] = {'company': company}
        result['judgments'][key] = {'tier': tier, 'score': score, 'stretch_evidence': ids}
    assert [j['identity'] for j in finder.select(result, 5)] == ['4', '1', '3', '2']


@pytest.mark.parametrize('required', [True, False])
def test_relevance_selection_respects_required_graduation_window(monkeypatch, required):
    window = 'Expected graduation: May 2027' if required else 'Graduation in 2027 preferred'
    job = dict(JOB, description=window, title='Entry-level consultant')
    result = dict(verified={'x': job}, judgments={}, observations={'boards': [], 'tavily': []},
                  targets=TARGETS, errors=[])
    fact = dict(id='degree', key='education.college.dates', value='2024', quote='Graduated 2024')
    conflict = 'The cohort requires May 2027 graduation and the degree was completed in 2024.'
    def assess(store, rid, schema, name, rubric, context, limit):
        assert context['facts'] == [fact] and context['posting']['description'] == window
        assert 'mandatory graduation windows' in rubric
        return schema(tier='fit', score=3, reason='Strong skills overlap.',
                      graduation_window_conflict=conflict if required else None)
    monkeypatch.setattr(finder, 'judge', assess)
    finder.judge_missing(SimpleNamespace(event=lambda *args: None), result, [fact])
    assert bool(finder.select(result, 1)) != required
    judgment = result['judgments']['x']
    if required:
        assert judgment['tier'] == 'out' and judgment['reason'] == conflict


@pytest.mark.parametrize('cli,total,expected', [(10, 10, 10), (12, 15, 10), (9, 7, 7), (6, 8, 6)])
def test_total_ceiling_and_lower_operator_caps(workspace, monkeypatch, cli, total, expected):
    _, out = workspace
    monkeypatch.setenv('CAREER_TOTAL_CAP_USD', str(total))
    assert runner.configure(cli, out / 'data') == (expected, 2)


def test_judge_decodes_stringified_nested_objects():
    from career_agent.live_eval.judgment import decode_stringified
    schema = {'properties': {'A': {'$ref': '#/$defs/Ratings'}, 'note': {'type': 'string'}}}
    raw = {'A': '{"relevance": 4}', 'note': '{not json'}
    assert decode_stringified(raw, schema, {'Ratings': {}}) == {'A': {'relevance': 4}, 'note': '{not json'}
