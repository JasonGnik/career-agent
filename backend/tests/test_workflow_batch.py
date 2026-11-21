"""Offline bounded journey contract. No provider, browser, network, or live data."""
import pytest
from career_agent.store import Store
from career_agent.journeys import SCOPE, create, run, resume, save_answers


def setup(tmp_path, monkeypatch, count=10, blocked=None, interrupt=None):
    from career_agent.relevance import Relevance
    monkeypatch.setattr('career_agent.relevance.rate_queue_job',
                        lambda *a: Relevance(tier='fit', score=3, reason='Matches the synthetic search.'))
    store=Store(tmp_path);store.start_experiment_budget(1)
    store.put(SCOPE,'document','resume',{'name':'resume.txt','text':'Original resume'})
    calls=[]
    def discover(s,r):
        calls.append('discovery')
        s.finish(SCOPE,r['id'],'completed',{'jobs':[{'id':str(i),'title':f'Role {i}','company':f'Company {i}','url':f'https://example.com/jobs/{i}'} for i in range(count)]})
    def apply(s,scope,job_id,**kwargs):
        calls.append(job_id)
        assert kwargs['materials_snapshot']['documents'][0]['text']=='Original resume'
        if interrupt==job_id: raise KeyboardInterrupt('process death')
        answers=(s.get(scope,'job_answers',job_id) or {}).get('answers',{})
        ready=job_id!=blocked or answers.get('Years?')=='3'
        report={'submitted':False,'status':'ready_for_review' if ready else 'blocked',
                'reason':'Review in Applications' if ready else 'Missing answer','answer_assessments':[] if ready else [{'question':'Years?','status':'ask_user'}]}
        rid=s.enqueue(scope,{'mode':'anthropic','source':'web','max_results':1})
        s.finish(scope,rid,'completed' if ready else 'partial',{'agent':'applying','journey_id':kwargs['journey_id'],'job':{'id':job_id},'report':report})
        return {'run_id':rid,'report':report}
    monkeypatch.setattr('career_agent.harness.execute',discover)
    monkeypatch.setattr('career_agent.applying.execute_application',apply)
    monkeypatch.setattr('career_agent.journeys.launch',lambda *a:None)
    return store,calls


def unpause_for_offline_test(store):
    # Simulates a separate explicit operator budget authorization, never runner behavior.
    with store.db() as db:db.execute('UPDATE experiment_budget SET paused_reason=NULL')


def test_ten_jobs_one_discovery_frozen_materials_no_replay(tmp_path,monkeypatch):
    s,calls=setup(tmp_path,monkeypatch)
    j=create(s,'web',max_results=10,cover_letter=False)
    s.put(SCOPE,'document','resume',{'name':'new.txt','text':'Changed after authorization'})
    result=run(s,j['id'])
    assert result['status']=='ready_for_review'
    assert len(result['jobs'])==10 and calls==['discovery',*[str(i) for i in range(10)]]
    run(s,j['id']);assert len(calls)==11
    assert s.experiment_budget()['status']=='paused'


def test_missing_answer_isolated_and_only_blocked_job_resumed(tmp_path,monkeypatch):
    s,calls=setup(tmp_path,monkeypatch,blocked='3')
    j=create(s,'web',max_results=10,cover_letter=False)
    result=run(s,j['id'])
    assert sum(i['status']=='ready_for_review' for i in result['jobs'])==9
    assert result['questions'][0]['question']=='Years?'
    save_answers(s,j['id'],{'Years?':'3'})
    with pytest.raises(ValueError,match='paused'):resume(s,j['id'])
    unpause_for_offline_test(s);resume(s,j['id'])
    assert run(s,j['id'])['status']=='ready_for_review'
    assert calls.count('discovery')==2 and calls.count('3')==2
    assert calls.count('9')==1


def test_restart_does_not_replay_started_application(tmp_path,monkeypatch):
    s,calls=setup(tmp_path,monkeypatch,interrupt='2')
    j=create(s,'web',max_results=10,cover_letter=False)
    with pytest.raises(KeyboardInterrupt):run(s,j['id'])
    unpause_for_offline_test(s)
    result=run(s,j['id'])
    assert calls.count('2')==1
    assert result['jobs'][2]['status']=='needs_attention'
    assert sum(i['status']=='ready_for_review' for i in result['jobs'])==9
    assert calls.count('0')==1 and calls.count('discovery')==2


def test_paused_budget_never_cleared_and_bounded_count(tmp_path,monkeypatch):
    s,calls=setup(tmp_path,monkeypatch)
    for n in (0,21,True):
        with pytest.raises(ValueError):create(s,'web',max_results=n)
    j=create(s,'web',max_results=10,cover_letter=False)
    s.pause_experiment_budget('User pause')
    assert run(s,j['id'])['status']=='needs_attention'
    assert calls==[] and s.experiment_budget()['paused_reason']=='User pause'
    with pytest.raises(ValueError,match='paused'):create(s,'web',cover_letter=False)


def test_budget_stop_between_jobs_prevents_next_external_action(tmp_path,monkeypatch):
    s,calls=setup(tmp_path,monkeypatch)
    import career_agent.applying as applying
    original=applying.execute_application
    def pause_after_one(*a,**kw):
        result=original(*a,**kw);s.pause_experiment_budget('Cap reached');return result
    monkeypatch.setattr(applying,'execute_application',pause_after_one)
    j=create(s,'web',max_results=10,cover_letter=False)
    result=run(s,j['id'])
    assert calls==['discovery','0']
    assert sum(i['status']=='ready_for_review' for i in result['jobs'])==1
    assert s.experiment_budget()['paused_reason']=='Cap reached'


def test_generic_worker_cannot_claim_workflow_owned_queued_stages(tmp_path):
    s=Store(tmp_path);s.start_experiment_budget(1)
    parent=s.enqueue(SCOPE,{'mode':'anthropic','source':'web','max_results':1})
    s.finish(SCOPE,parent,'queued',{'journey_id':'bounded-owner'})
    child=s.enqueue(SCOPE,{'mode':'anthropic','source':'web','max_results':1})
    s.finish(SCOPE,child,'queued',{'agent':'writing','parent_run_id':parent})
    assert s.claim() is None
    assert all(r['status']=='queued' for r in s.runs(SCOPE))


def test_uncertain_submission_is_never_replayed_on_explicit_resume(tmp_path,monkeypatch):
    s,calls=setup(tmp_path,monkeypatch,count=1,blocked='0')
    j=create(s,'web',max_results=1,cover_letter=False)
    run(s,j['id'])
    from career_agent.applications import prepare_application
    app=prepare_application(s,SCOPE,'0')
    s.put(SCOPE,'submission_attempt',app['id'],{'status':'uncertain'})
    unpause_for_offline_test(s);resume(s,j['id']);run(s,j['id'])
    assert calls==['discovery','0','discovery']


def test_source_alias_cannot_submit_same_requisition_twice(tmp_path,monkeypatch):
    s,calls=setup(tmp_path,monkeypatch,count=2)
    def discover(store,r):
        jobs=[{'id':str(i),'title':'Role','company':'Example','url':'https://jobs.ashbyhq.com/example/requisition'+('?utm_source=other' if i else '')} for i in range(2)]
        store.finish(SCOPE,r['id'],'completed',{'jobs':jobs})
    monkeypatch.setattr('career_agent.harness.execute',discover)
    j=create(s,'web',max_results=2,cover_letter=False)
    result=run(s,j['id'])
    assert calls==['0']
    assert result['jobs'][1]['status']=='needs_attention'


def test_confirmed_receipt_survives_crash_before_report_finalization(tmp_path,monkeypatch):
    s,calls=setup(tmp_path,monkeypatch,count=1,blocked='0')
    j=create(s,'web',cover_letter=False)
    result=run(s,j['id']);rid=result['jobs'][0]['application_run_id']
    from career_agent.applications import prepare_application
    from career_agent.application_submission import record_confirmed_submission
    app=prepare_application(s,SCOPE,'0')
    s.put(SCOPE,'submission_attempt',app['id'],{'status':'claimed','run_id':rid})
    record_confirmed_submission(s,SCOPE,app['id'],rid,'Your application was sent to Company 0','https://example.com/jobs/0','Company 0')
    # Simulate death after the atomic receipt transaction, before report finalization.
    assert not next(r for r in s.runs(SCOPE) if r['id']==rid)['report']['submitted']
    unpause_for_offline_test(s);resume(s,j['id'])
    finished=run(s,j['id'])
    assert finished['status']=='completed'
    assert finished['jobs'][0]['application_run_id']==rid
    assert calls==['discovery','0','discovery']


def test_discovery_shortfall_stops_after_refill_has_no_new_candidates(tmp_path,monkeypatch):
    s,calls=setup(tmp_path,monkeypatch,count=7)
    j=create(s,'web',max_results=10,cover_letter=False)
    result=run(s,j['id'])
    assert result['status']=='partial' and result['can_resume'] is False
    assert result['progress']['ready_for_review']==7 and result['progress']['confirmed']==0
    assert 'no new eligible candidates' in result['stop_reason']
    with pytest.raises(ValueError):resume(s,j['id'])
    assert calls.count('discovery')==2


def test_identical_employer_questions_require_scoped_ids(tmp_path,monkeypatch):
    s,calls=setup(tmp_path,monkeypatch,count=2)
    j=create(s,'web',max_results=2,cover_letter=False)
    result=run(s,j['id'])
    stored=s.get(SCOPE,'journey',j['id']);stored['status']='needs_attention'
    for item in stored['jobs']:
        item.update(status='needs_attention',questions=[{'question':'Why this company?','status':'ask_user'}])
    s.put(SCOPE,'journey',j['id'],stored)
    from career_agent.journeys import view
    questions=view(s,stored)['questions']
    assert len({q['question_id'] for q in questions})==2
    with pytest.raises(ValueError):save_answers(s,j['id'],{'Why this company?':'Ambiguous'})
    save_answers(s,j['id'],{questions[0]['question_id']:'Company zero reasons'})
    assert s.get(SCOPE,'job_answers','0')['answers']=={'Why this company?':'Company zero reasons'}
    assert s.get(SCOPE,'job_answers','1') is None
    assert s.get(SCOPE,'application_profile','current') is None


def test_ten_job_letters_stay_bound_to_job_and_frozen_base(tmp_path,monkeypatch):
    from career_agent.writing_store import save_material
    s,calls=setup(tmp_path,monkeypatch)
    save_material(s,SCOPE,'cover_letter_base','Base','Original base letter about implementation work.')
    def discover(store,r):
        calls.append('discovery')
        store.finish(SCOPE,r['id'],'completed',{'jobs':[{'id':str(i),'title':f'Role {i}','company':f'Company {i}', 'url':f'https://example.com/jobs/{i}', 'description':'Lead implementation projects with customers.', 'posting_text':'Lead implementation projects with customers.', 'availability':'page_checked'} for i in range(10)]})
    def writer(store,r):
        snapshot=r['payload']['snapshot']
        assert snapshot['resume_base']['text']=='Original resume'
        assert snapshot['cover_letter_base']['text']=='Original base letter about implementation work.'
        jid=snapshot['job']['id']
        calls.append('letter:'+jid)
        store.finish(SCOPE,r['id'],'completed',{'writing_report':{'artifacts':{'job_id':jid},'no_resume_changes':True}})
    import career_agent.applying as applying
    original=applying.execute_application
    writer_ids=[]
    def apply(store,scope,job_id,**kwargs):
        wid=kwargs['writing_run_id'];writer_ids.append(wid)
        writing=next(r for r in store.runs(scope) if r['id']==wid)
        assert writing['writing_report']['artifacts']['job_id']==job_id
        return original(store,scope,job_id,**kwargs)
    monkeypatch.setattr('career_agent.harness.execute',discover)
    monkeypatch.setattr('career_agent.writing.execute_writing',writer)
    monkeypatch.setattr(applying,'execute_application',apply)
    j=create(s,'web',max_results=10,cover_letter=True)
    s.put(SCOPE,'document','resume',{'name':'changed.txt','text':'Changed resume after dispatch'})
    result=run(s,j['id'])
    assert result['status']=='ready_for_review', result
    assert len(set(writer_ids))==10
    assert calls==['discovery',*[step for i in range(10) for step in (f'letter:{i}',str(i))]]
    run(s,j['id'])
    assert len(writer_ids)==10
