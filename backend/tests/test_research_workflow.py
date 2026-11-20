"""Research workflow API and queue invariants. No network and no live models."""
from concurrent.futures import ThreadPoolExecutor
import json
import pytest
from fastapi.testclient import TestClient
from career_agent.api import create_app, LOCAL_SCOPE
from career_agent.store import Store
from career_agent.config import KEYS


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr('career_agent.config.ROOT', tmp_path)
    for key in KEYS:
        monkeypatch.setenv(key, '')
    for key, value in {'ANTHROPIC_API_KEY':'synthetic-secret', 'TAVILY_API_KEY':'synthetic-search-secret',
                      'CAREER_ALLOW_LIVE':'1', 'CAREER_OPPORTUNITY_MODEL':'claude-haiku-5-5',
                      'CAREER_SEARCH_PROVIDER':'tavily', 'CAREER_INPUT_USD_PER_MTOK':'.1',
                      'CAREER_OUTPUT_USD_PER_MTOK':'.5', 'CAREER_RUN_CAP_USD':'.25',
                      'CAREER_TOTAL_CAP_USD':'5', 'CAREER_DATA_DIR':str(tmp_path)}.items():
        monkeypatch.setenv(key,value)
    # Even accidental client construction must fail these offline route tests.
    monkeypatch.setattr('anthropic.Anthropic', lambda **kw: pytest.fail('No model client in queue/API tests'))
    return create_app(tmp_path)


def job(store, scope=LOCAL_SCOPE, **changes):
    store.put(scope, 'job', 'observed-job', {'title':'Project Manager', 'company':'Example Inc',
        'url':'https://employer.example/careers/1', 'description':'Coordinate projects.',
        'availability':'page_checked', 'is_fixture':False, **changes})
    return store.get(scope, 'job', 'observed-job')


def test_routes_reject_unknown_jobs_agents_and_foreign_scope(app):
    client=TestClient(app); store=app.state.store
    assert client.post('/research',json={'job_id':'missing'}).status_code == 404
    job(store, scope='another-candidate')
    assert client.post('/research',json={'job_id':'observed-job'}).status_code == 404
    job(store)
    for agents in [[], ['application'], ['company','recruiter','company']]:
        assert client.post('/research',json={'job_id':'observed-job','agents':agents}).status_code == 422
    assert not store.runs(LOCAL_SCOPE)


@pytest.mark.parametrize('updates,status', [({'is_fixture':True},404), ({'availability':'closed'},409), ({'availability':'unreadable'},409)])
def test_research_does_not_accept_fixture_closed_or_unreadable_jobs(app,updates,status):
    job(app.state.store,**updates)
    assert TestClient(app).post('/research',json={'job_id':'observed-job'}).status_code == status


def test_research_requires_live_configuration_without_spending(app,monkeypatch):
    store=app.state.store;job(store)
    monkeypatch.setenv('CAREER_ALLOW_LIVE','0')
    assert TestClient(app).post('/research',json={'job_id':'observed-job'}).status_code == 409
    assert not store.runs(LOCAL_SCOPE)
    assert store.usage(LOCAL_SCOPE) == {'actual':0,'held':0}


@pytest.mark.parametrize('company', [None, '', '   ', 'Unknown', ' unknown ', 'UNKNOWN'])
def test_research_rejects_missing_employer_before_queue_or_spend(app, company):
    store = app.state.store
    job(store, company=company)
    response = TestClient(app).post('/research', json={'job_id': 'observed-job'})
    assert response.status_code == 409
    assert 'Employer identity is missing' in response.json()['detail']
    assert store.runs(LOCAL_SCOPE) == []
    assert store.usage(LOCAL_SCOPE) == {'actual': 0, 'held': 0}


@pytest.mark.parametrize('endpoint,body', [('/runs',{}),('/research',{'job_id':'observed-job'})])
@pytest.mark.parametrize('budget_state', ['paused','exhausted'])
def test_api_rejects_paused_or_exhausted_experiment(app,endpoint,body,budget_state):
    store=app.state.store;job(store);store.start_experiment_budget(1)
    if budget_state == 'paused': store.pause_experiment_budget('Review finished')
    else:
        charge=store.reserve('other','prior',1,5,1)
        store.settle('other',charge,1)
    assert TestClient(app).post(endpoint,json=body).status_code == 409
    assert not store.runs(LOCAL_SCOPE)


def test_repeat_clicks_share_jobs_and_dependency_snapshot_is_immutable(app):
    store=app.state.store;original=job(store)
    def enqueue(_): return store.enqueue_research(LOCAL_SCOPE,original,['company','recruiter'])
    with ThreadPoolExecutor(max_workers=5) as pool: results=list(pool.map(enqueue, range(5)))
    assert all(r == results[0] for r in results)
    assert len(store.runs(LOCAL_SCOPE)) == 2
    company=store.claim()
    assert company['payload']['agent'] == 'company'
    assert store.claim() is None  # Recruiter waits for company.
    report={'findings':[{'claim':'Company builds software.'}]}
    store.finish(LOCAL_SCOPE,company['id'],'completed',{'report':report})
    job(store,title='Edited job after queue')
    recruiter=store.claim()
    assert recruiter['payload']['job'] == original
    assert recruiter['payload']['company_report'] == report
    store.finish(LOCAL_SCOPE,company['id'],'completed',{'report':{'findings':[]}})
    saved=next(r for r in store.runs(LOCAL_SCOPE) if r['id']==recruiter['id'])
    assert saved['company_report'] == report


def test_company_failure_does_not_deadlock_recruiter(app):
    store=app.state.store;original=job(store)
    ids=store.enqueue_research(LOCAL_SCOPE,original,['company','recruiter'])
    company=store.claim();store.finish(LOCAL_SCOPE,company['id'],'failed',{'summary':'Source unavailable'})
    recruiter=store.claim()
    assert recruiter['id']==ids['recruiter']
    assert recruiter['payload']['company_report'] is None
    assert recruiter['payload']['company_run_status']=='failed'


def test_recruiter_only_request_reuses_existing_company_evidence(app):
    store=app.state.store;original=job(store)
    company_id=store.enqueue_research(LOCAL_SCOPE,original,['company'])['company']
    store.claim();report={'findings':[{'claim':'Example Inc builds software.'}]}
    store.finish(LOCAL_SCOPE,company_id,'completed',{'report':report})
    ids=store.enqueue_research(LOCAL_SCOPE,original,['recruiter'])
    recruiter=store.claim()
    assert recruiter['id']==ids['recruiter']
    assert recruiter['payload']['depends_on']==company_id
    assert recruiter['payload']['company_report']==report


def test_completed_report_reused_only_for_same_job_snapshot(app):
    store=app.state.store;original=job(store)
    first=store.enqueue_research(LOCAL_SCOPE,original,['company'])['company']
    store.claim();store.finish(LOCAL_SCOPE,first,'completed',{'report':{'findings':[]}})
    assert store.enqueue_research(LOCAL_SCOPE,original,['company'])['company']==first
    updated=job(store,company='Different employer')
    second=store.enqueue_research(LOCAL_SCOPE,updated,['company'])['company']
    assert second!=first
    assert store.enqueue_research(LOCAL_SCOPE,updated,['company'],refresh=True)['company']==second
    store.claim();store.finish(LOCAL_SCOPE,second,'completed',{'report':{'findings':[]}})
    assert store.enqueue_research(LOCAL_SCOPE,updated,['company'],refresh=True)['company']!=second


def test_research_is_visible_in_state_and_export_without_credentials(app):
    store=app.state.store;original=job(store);client=TestClient(app)
    queued=client.post('/research',json={'job_id':original['id']})
    assert queued.status_code==202
    state=client.get('/state').json()
    assert len(state['runs'])==2 and all(r['result_type']=='research' for r in state['runs'])
    assert all(not r['stale'] for r in state['runs'])
    job(store,title='Changed')
    assert all(r['stale'] for r in client.get('/state').json()['runs'])
    exported=client.get('/runs/'+queued.json()['runs']['company']+'/trace')
    assert exported.status_code==200
    assert exported.json()['run']['job']==original
    assert 'synthetic-secret' not in json.dumps(state)+exported.text
    assert store.usage(LOCAL_SCOPE)=={'actual':0,'held':0}


@pytest.mark.parametrize('operation', ['search','extract'])
def test_research_source_calls_obey_shared_allowance_before_network(app,monkeypatch,operation):
    from career_agent import research_sources
    from career_agent.providers import BudgetStop
    from career_agent.research_sources import source_id
    store=app.state.store
    store.start_experiment_budget(1)
    prior=store.reserve('other-agent','earlier-run',.997,5,1)
    store.settle('other-agent',prior,.997)
    monkeypatch.setattr(research_sources.tavily_search,'search',lambda *a,**k:pytest.fail('Shared budget must block search'))
    monkeypatch.setattr(research_sources.tavily_search,'extract',lambda *a,**k:pytest.fail('Shared budget must block extraction'))
    with pytest.raises(BudgetStop):
        if operation=='search':
            research_sources.search_sources(object(),'Example Inc company',store,LOCAL_SCOPE,'company-run')
        else:
            url='https://employer.example/about'
            research_sources.read_sources(object(),[{'id':source_id(url),'url':url}],store,LOCAL_SCOPE,'recruiter-run')
    assert store.experiment_budget()['actual_usd']==.997
    assert store.experiment_budget()['unsettled_calls']==0
