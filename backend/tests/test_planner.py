"""Failure-derived offline planner tests. Never open a browser or call a provider."""
from career_agent.planner import decide, progress, fresh_candidates
from career_agent.journeys import create, run, SCOPE
from test_workflow_batch import setup


def job(key):
    return {'id':key,'title':'AI implementation','company':key,'url':'https://example.com/jobs/'+key}


def test_uncertain_submit_reserves_capacity_not_a_replacement():
    row={'max_results':3,'planner':{'replace_blocked':True},'jobs':[
        {'status':'completed'}, {'status':'needs_attention','submission_uncertain':True},
        {'status':'needs_attention'}]}
    d=decide(row)
    assert d['action']=='discover' and d['count']==1
    assert d['confirmed']==1 and d['uncertain']==1
    row['jobs'].append({'status':'completed'})
    assert decide(row)['action']=='reconcile'


def test_saved_job_contract_does_not_replace_unsuitable_job():
    assert decide({'saved_discovery':True,'max_results':1,'jobs':[],
                   'planner':{'replace_blocked':True}})['action']=='stop'


def test_alias_and_previously_owned_jobs_are_not_fresh():
    known={'id':'old','url':'https://jobs.ashbyhq.com/acme/abc?utm_source=linkedin'}
    alias={'id':'new','url':'https://jobs.ashbyhq.com/acme/abc?utm_source=web'}
    row={'jobs':[{'job_snapshot':known}]}
    assert fresh_candidates(row,[alias,job('fresh'),job('fresh')],2)==[job('fresh')]


def test_blocked_job_replaced_until_review_queue_is_full(tmp_path,monkeypatch):
    s,calls=setup(tmp_path,monkeypatch,count=2,blocked='0')
    def discover(store,r):
        calls.append('discovery')
        if len([c for c in calls if c=='discovery'])==1:
            jobs=[job('0'),job('1')]
        else:
            assert r['payload']['max_results']==1
            assert {'0','1'}<=set(r['payload']['exclude_job_ids'])
            jobs=[job('0'),job('2')]
        store.finish(SCOPE,r['id'],'completed',{'jobs':jobs})
    monkeypatch.setattr('career_agent.harness.execute',discover)
    j=create(s,'web',max_results=2,cover_letter=False)
    result=run(s,j['id'])
    assert result['status']=='ready_for_review' and result['progress']['ready_for_review']==2
    assert result['progress']['confirmed']==0
    assert calls==['discovery','0','1','discovery','2']
    assert result['jobs'][0]['status']=='needs_attention'
    assert result['planner_decisions'][-1]['action']=='review'


def test_uncertain_submission_is_not_replaced_or_replayed(tmp_path,monkeypatch):
    s,calls=setup(tmp_path,monkeypatch,count=1)
    def apply(store,scope,jid,**kw):
        calls.append(jid)
        rid=store.enqueue(scope,{'mode':'anthropic','source':'web','max_results':1})
        report={'submitted':False,'status':'submission_uncertain','reason':'Receipt missing'}
        store.finish(scope,rid,'partial',{'agent':'applying','report':report})
        return {'run_id':rid,'report':report}
    monkeypatch.setattr('career_agent.applying.execute_application',apply)
    j=create(s,'web',cover_letter=False)
    result=run(s,j['id'])
    assert calls==['discovery','0']
    assert result['progress']['uncertain']==1
    assert result['planner_decisions'][-1]['action']=='reconcile'


def test_candidate_and_search_limits_stop_repeated_navigation_failures(tmp_path,monkeypatch):
    s,calls=setup(tmp_path,monkeypatch,count=1)
    def discover(store,r):
        key=str(len([c for c in calls if c=='discovery']))
        calls.append('discovery')
        store.finish(SCOPE,r['id'],'completed',{'jobs':[job(key)]})
    def apply(*a,**kw):
        calls.append('blocked');raise ValueError('Paycom Apply did not advance')
    monkeypatch.setattr('career_agent.harness.execute',discover)
    monkeypatch.setattr('career_agent.applying.execute_application',apply)
    j=create(s,'web',cover_letter=False)
    result=run(s,j['id'])
    assert calls==['discovery','blocked','discovery','blocked']
    assert 'candidate limit' in result['stop_reason']
    assert result['progress']['confirmed']==0


def test_replacement_discovery_checkpoint_not_replayed_after_crash(tmp_path,monkeypatch):
    s,calls=setup(tmp_path,monkeypatch,count=1,blocked='0')
    j=create(s,'web',cover_letter=False)
    rid=s.enqueue(SCOPE,{'mode':'anthropic','source':'web','max_results':1})
    s.finish(SCOPE,rid,'completed',{'jobs':[job('0')]})
    replacement=s.enqueue(SCOPE,{'mode':'anthropic','source':'web','max_results':1})
    s.finish(SCOPE,replacement,'completed',{'jobs':[job('1')]})
    s.put(SCOPE,'journey',j['id'],{**j,'discovery_run_id':rid,
        'replacement_discovery_run_id':replacement,'run_ids':[rid,replacement],
        'planner':{**j['planner'],'discovery_rounds':3},
        'jobs':[{'job_id':'0','job_snapshot':job('0'),'status':'needs_attention','stage':'applying'}]})
    result=run(s,j['id'])
    assert calls==['1']
    assert result['status']=='ready_for_review'


def test_exception_after_claim_reserves_slot_before_next_job(tmp_path,monkeypatch):
    s,calls=setup(tmp_path,monkeypatch,count=2)
    def apply(store,scope,jid,**kw):
        calls.append(jid)
        from career_agent.applications import prepare_application
        app=prepare_application(store,scope,jid)
        store.put(scope,'submission_attempt',app['id'],{'status':'claimed','run_id':'interrupted'})
        raise ValueError('Connection dropped after submit claim')
    monkeypatch.setattr('career_agent.applying.execute_application',apply)
    j=create(s,'web',max_results=2,cover_letter=False)
    result=run(s,j['id'])
    assert calls==['discovery','0','1']
    assert result['progress']['uncertain']==2
    assert result['planner_decisions'][-1]['action']=='reconcile'


import pytest

@pytest.mark.parametrize('tracker_status',['submitted','interview','offer','accepted','rejected','withdrawn'])
def test_confirmed_receipt_survives_tracker_advancement_on_resume(tmp_path,monkeypatch,tracker_status):
    from career_agent.applications import prepare_application
    from career_agent.application_submission import record_confirmed_submission
    from career_agent.journeys import resume
    from test_workflow_batch import unpause_for_offline_test
    s,calls=setup(tmp_path,monkeypatch,count=1,blocked='0')
    j=create(s,'web',cover_letter=False)
    result=run(s,j['id']);rid=result['jobs'][0]['application_run_id']
    app=prepare_application(s,SCOPE,'0')
    s.put(SCOPE,'submission_attempt',app['id'],{'status':'claimed','run_id':rid})
    record_confirmed_submission(s,SCOPE,app['id'],rid,'Your application was sent to Company 0','https://example.com/jobs/0','Company 0')
    app=s.get(SCOPE,'application',app['id']);app['status']=tracker_status
    s.put(SCOPE,'application',app['id'],app)
    prior_calls=list(calls)
    unpause_for_offline_test(s);resume(s,j['id'])
    finished=run(s,j['id'])
    assert finished['status']=='completed' and finished['progress']['confirmed']==1
    assert finished['progress']['uncertain']==0 and calls==prior_calls
    assert finished['jobs'][0]['planner_action']=='count_confirmed'
    assert s.get(SCOPE,'application',app['id'])['status']==tracker_status


def test_structured_blocker_preserved_in_journey_checkpoint(tmp_path,monkeypatch):
    s,calls=setup(tmp_path,monkeypatch,count=1)
    def apply(store,scope,jid,**kw):
        rid=store.enqueue(scope,{'mode':'anthropic','source':'web','max_results':1})
        report={'submitted':False,'status':'blocked','reason':'Email verification required',
                'blocker_code':'account_verification','planner_action':'continue_other_jobs'}
        store.finish(scope,rid,'partial',{'agent':'applying','report':report})
        return {'run_id':rid,'report':report}
    monkeypatch.setattr('career_agent.applying.execute_application',apply)
    j=create(s,'web',cover_letter=False)
    result=run(s,j['id'])
    item=result['jobs'][0]
    assert item['blocker_code']=='account_verification'
    assert item['planner_action']=='continue_other_jobs'
    assert not item['submission_uncertain']
