"""GET-only schema measurements, fail-closed claim verification and cost forecasting."""
import json
from pathlib import Path

import httpx
import pytest

from career_agent import ats_forms
from career_agent.ats_schema import ApplicationForm, FormField, parse_posting
from career_agent.live_eval import comparison, forms
from career_agent.live_eval.finder import SCOPE
from career_agent.live_eval.metrics import weak_points, writing_metrics
from career_agent.live_eval.projection import preflight
from career_agent.providers import BudgetStop
from career_agent.store import Store


def test_ashby_read_only_query_and_no_method_fallback():
    file = next((Path(__file__).parent / 'fixtures/ats/ashby').glob('openai-*.json'))
    fixture = json.loads(file.read_text())
    posting = parse_posting(fixture['meta']['apply_url'])
    methods = []
    def respond(request):
        methods.append(request.method)
        assert request.method == 'GET' and not request.content
        assert request.url.params['query'] == ats_forms.ASHBY_QUERY
        assert json.loads(request.url.params['variables'])['jobPostingId'] == posting.job_id
        return httpx.Response(200, json={'data': {'jobPosting': fixture['payload']}})
    form = ats_forms.read_form(posting, get_only=True, transport=httpx.MockTransport(respond))
    assert form.fields and form.job_id == posting.job_id
    def deny(request):
        methods.append(request.method)
        return httpx.Response(405)
    with pytest.raises(httpx.HTTPStatusError):
        ats_forms.read_form(posting, get_only=True, transport=httpx.MockTransport(deny))
    assert methods == ['GET', 'GET']


def test_coverage_counts_all_relevant_jobs_once_even_with_unavailable_schemas(monkeypatch):
    urls = [
        'https://job-boards.greenhouse.io/example/jobs/120', 'https://jobs.lever.co/example/abc',
        'https://careers.example.icims.com/jobs/5', 'https://example.wd5.myworkdayjobs.com/en-US/job/1',
        'https://some-employer.example/jobs/5', 'https://jobs.lever.co/example/unjudged',
    ]
    jobs = {str(i): dict(id=str(i), title='Job', location='Chicago', company='Example', url=u) for i,u in enumerate(urls)}
    def field(name, label, kind='text', *, group='', required=True):
        return FormField(id=name, name=name, label=label, type=kind, raw_type=kind, required=required,
                         alternative_group=group)
    def schema(posting, *, get_only):
        assert get_only and posting.job_id != 'unjudged'
        if posting.ats == 'lever':
            raise httpx.HTTPStatusError('denied', request=httpx.Request('GET', posting.source_url),
                                        response=httpx.Response(403))
        return ApplicationForm(ats=posting.ats, board=posting.board, job_id=posting.job_id,
            title='Job', source_url=posting.source_url, apply_url=posting.apply_url, fields=[
                field('private', 'Hidden', 'hidden'), field('need', 'Consent'),
                field('one', 'Choose either', group='either'), field('two', 'Choose either', group='either'),
                field('optional', 'Notes', required=False)])
    monkeypatch.setattr(ats_forms, 'read_form', schema)
    hits = [{'identity': k, 'observed': j} for k, j in jobs.items()]
    finder = dict(verified=jobs, observations={'boards': hits, 'tavily': hits[:1]},
                  judgments={str(i): {'tier': 'fit', 'score': 2} for i in range(5)})
    result = forms.dry_run(finder, {'facts': [], 'document': None})
    assert (result['found'], result['relevant'], result['supported']) == (6, 5, 0)
    assert result['platforms'] == {'greenhouse': 1, 'lever': 2, 'icims': 1, 'workday': 1, 'custom': 1}
    assert result['jobs']['1']['status'] == 'GET returned HTTP 403'
    assert result['jobs']['0']['total'] == 4 and result['jobs']['0']['required_total'] == 3
    assert result['jobs']['0']['required_groups'] == 2 and result['missing_labels'] == {'Consent': 1, 'Choose either': 1}


def test_verification_reverts_missing_claims_bad_citations_and_wrong_role(monkeypatch):
    facts = {key: dict(id=key, key='experience.' + key, value='Used SQL', quote='Used SQL') for key in ('a','b')}
    seen = []
    def judge(store, rid, schema, tool, rubric, context, limit, *, model):
        seen.append(tool)
        if tool == 'verify_rewrite_claims':
            assert context['cited_facts'] == [facts['a']]
            return comparison.Verification(claims=[comparison.Claim(span='Used SQL', reason='Matches',
                                                                    verdict='supported')])
        return comparison.Proposal(edits=[
            comparison.Edit(index=0, text='Used SQL and invented rockets.', fact_ids=['a']),
            comparison.Edit(index=1, text='Supported a team.', fact_ids=['b']),
            comparison.Edit(index=2, text='Built a rocket.', fact_ids=['invented']),
        ])
    monkeypatch.setattr(comparison, 'judge', judge)
    job = dict(title='Engineer', company='Example', description='SQL')
    originals = ['Used SQL.', 'Original two.', 'Original three.']
    result = comparison.rewrite(None, 'r', 'resume', job, originals, dict.fromkeys(range(3), {'a'}), facts, [])
    assert result['lines'] == originals and result['changed'] == 0 and result['blocked'] == result['reverted'] == 3
    assert seen == ['rewrite_resume', 'verify_rewrite_claims'] * 2
    assert len(result['attempts']) == 6
    assert 'entire' in result['attempts'][0]['reason']


@pytest.mark.parametrize(('line', 'spans', 'blocked'), [
    ('I reviewed the team’s “pilot”.', ['I reviewed the team\'s "pilot".'], ''),
    ('I built APIs—then tested them.', ['I built APIs - then tested them.'], ''),
    ('I tested the release.', ['I tested the release'], ''),
    ('I built ＡＰＩs,  then tested them.', ['i built apis', 'THEN  tested them!'], ''),
    ('I audited the teamʼs A−B tests.', ["I audited the team's A-B tests."], ''),
    ('I built APIs, trained the team, and shipped.', ['I built APIs', 'and shipped'],
     'Verifier span differs from the proposed line'),
    ('I built APIs and shipped.', ['and shipped', 'I built APIs'],
     'Verifier span differs from the proposed line'),
    ('I built APIs and shipped.', ['I built APIs'],
     'Verifier did not cover the entire proposed line'),
    ('I built a long report.', ['I built along report.'], 'Verifier span differs from the proposed line'),
])
def test_claim_spans_cover_the_proposed_line(monkeypatch, line, spans, blocked):
    verification = comparison.Verification(claims=[
        comparison.Claim(span=span, verdict='supported', reason='Supported by the cited fact.') for span in spans])
    monkeypatch.setattr(comparison, 'judge', lambda *args, **kw: verification)
    edit = comparison.Edit(index=0, text=line, fact_ids=['a'])
    claims, reason = comparison.check_line(None, 'r', edit, {'a': {'id': 'a'}}, {'a'})
    assert reason == blocked
    assert [claim['span'] for claim in claims] == spans


@pytest.mark.parametrize('phrase', ['real-time', 'optimal', 'consultative pre-sales'])
def test_unsupported_claim_still_blocks_after_normalization(monkeypatch, phrase):
    verification = comparison.Verification(claims=[
        comparison.Claim(span='My role included', verdict='supported', reason='Role is cited.'),
        comparison.Claim(span=phrase + ' work', verdict='unsupported', reason=f'No evidence for {phrase}.')])
    monkeypatch.setattr(comparison, 'judge', lambda *args, **kw: verification)
    edit = comparison.Edit(index=0, text=f'My role included “{phrase}” work.', fact_ids=['a'])
    _, reason = comparison.check_line(None, 'r', edit, {'a': {'id': 'a'}}, {'a'})
    assert reason == f'No evidence for {phrase}.'


def test_paired_metrics_and_measured_weak_points():
    scores = {arm: dict.fromkeys(comparison.METRICS, score) for arm, score in [('strict', 3), ('llm', 4)]}
    stats = {arm: dict(changed=2, blocked=1, reverted=1) for arm in scores}
    costs = {'stages': {'cover': {'usd': .1}, 'llm_cover': {'usd': .2}, 'quality': {'usd': .05}}}
    result = writing_metrics([dict(scores=scores, stats=stats)], costs)
    assert result['recommendation'] == 'llm' and result['arms']['strict']['usd'] == .1
    assert result['arms']['llm']['usd'] == .2
    notes = weak_points({'sources': {'Test': dict(judged=10, relevant=1, relevance_rate=.1)}},
                        {'relevant': 3, 'supported': 2}, result, costs, 2)
    assert any('Test' in n for n in notes) and any('33.3%' in n for n in notes)
    assert any('strict' in n for n in notes) and any('llm_cover' in n for n in notes)


def test_projection_counts_outstanding_reservations_and_pending_stages(tmp_path, capsys):
    store = Store(tmp_path)
    store.reserve(SCOPE, 'uncertain', .99, 1, 1)
    state = dict(cap_usd=1., targets={'roles':['engineer'], 'locations':['US'], 'boards':{}})
    config = dict(CAREER_OPPORTUNITY_MODEL=comparison.SONNET, CAREER_INPUT_USD_PER_MTOK='.1',
                  CAREER_OUTPUT_USD_PER_MTOK='.5')
    with pytest.raises(BudgetStop, match='Projected spend'):
        preflight(store, state, ['finder', 'forms'], config, {'facts': []}, 1, None)
    assert state['forecasts'][0]['remaining_usd'] == pytest.approx(.01)
    assert set(state['forecasts'][0]['stages']) == {'finder'} and 'Projected spend' in capsys.readouterr().out
    assert store.usage(SCOPE) == {'actual': 0., 'held': .99}


@pytest.mark.parametrize('reverse', [True, False])
def test_blind_review_keeps_the_key_out_of_the_payload_and_maps_scores(monkeypatch, reverse):
    class Order:
        def shuffle(self, arms):
            if reverse:
                arms.reverse()
    monkeypatch.setattr(comparison, 'SystemRandom', Order)
    def judge(store, rid, schema, tool, rubric, context, limit, *, model):
        assert model == comparison.SONNET
        assert set(context) == {'posting', 'facts', 'documents'}
        assert set(context['documents']) == {'A', 'B'}
        scores = {}
        for arm, pair in context['documents'].items():
            assert set(pair) == {'resume', 'cover'} and 'private@example.test' not in pair['resume']
            score = 4 if 'Improved' in pair['resume'] else 3
            scores[arm] = {**dict.fromkeys(comparison.METRICS, score), 'rationale': 'Readable.'}
        return schema.model_validate(scores)
    monkeypatch.setattr(comparison, 'judge', judge)
    contact = dict(section='Contact', text='private@example.test', grounded=True)
    def version(text):
        return ([contact, dict(section='Experience', text=text, grounded=True)], 'Letter')
    mapping, scores = comparison.blind_review(None, 'run', dict(title='Job', company='Example', description='SQL'), {},
        {'strict': version('Original wording'), 'llm': version('Improved wording')})
    assert mapping['A'] == ('llm' if reverse else 'strict')
    assert scores['llm']['readability'] == 4 and scores['strict']['readability'] == 3
