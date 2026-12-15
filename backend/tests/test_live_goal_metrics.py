"""GET-only schema measurements, fail-closed claim verification and cost forecasting."""
import json
from pathlib import Path

import httpx
import pytest

from career_agent import ats_forms
from career_agent.ats_schema import ApplicationForm, FormField, parse_posting
from career_agent.live_eval import forms
from career_agent.live_eval import SCOPE
from career_agent.live_eval.metrics import weak_points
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
    finder = dict(verified=jobs, observations={'boards': [*hits, hits[0]]},
                  judgments={str(i): {'tier': 'fit', 'score': 2} for i in range(5)})
    result = forms.dry_run(finder, {'facts': [], 'document': None})
    assert (result['found'], result['relevant'], result['supported']) == (6, 5, 0)
    assert result['platforms'] == {'greenhouse': 1, 'lever': 2, 'icims': 1, 'workday': 1, 'custom': 1}
    assert result['jobs']['1']['status'] == 'GET returned HTTP 403'
    assert result['jobs']['0']['total'] == 4 and result['jobs']['0']['required_total'] == 3
    assert result['jobs']['0']['required_groups'] == 2 and result['missing_labels'] == {'Consent': 1, 'Choose either': 1}


def test_measured_weak_points():
    costs = {'stages': {'cover': {'usd': .1}, 'llm_cover': {'usd': .2}, 'quality': {'usd': .05}}}
    notes = weak_points({'sources': {'Test': dict(judged=10, relevant=1, relevance_rate=.1)}},
                        {'relevant': 3, 'supported': 2}, costs, 2)
    assert any('Test' in n for n in notes) and any('33.3%' in n for n in notes)
    assert any('llm_cover' in n for n in notes)


def test_projection_counts_outstanding_reservations_and_pending_stages(tmp_path, capsys):
    store = Store(tmp_path)
    store.reserve(SCOPE, 'uncertain', .99, 1, 1)
    state = dict(cap_usd=1., targets={'roles':['engineer'], 'locations':['US'], 'boards':{'lever': ['a', 'b', 'c', 'd']}})
    config = dict(CAREER_OPPORTUNITY_MODEL='claude-haiku-5-5', CAREER_INPUT_USD_PER_MTOK='.1',
                  CAREER_OUTPUT_USD_PER_MTOK='.5')
    with pytest.raises(BudgetStop, match='Projected spend'):
        preflight(store, state, ['finder', 'forms'], config, {'facts': []}, 1, None)
    assert state['forecasts'][0]['remaining_usd'] == pytest.approx(.01)
    assert set(state['forecasts'][0]['stages']) == {'finder'} and 'Projected spend' in capsys.readouterr().out
    assert store.usage(SCOPE) == {'actual': 0., 'held': .99}
