import pytest
from career_agent.store import Store
from career_agent.journeys import create,run,SCOPE
from career_agent.writing_store import save_material


def prepared(tmp_path):
 s=Store(tmp_path);s.start_experiment_budget(1)
 s.put(SCOPE,'document','d',{'name':'resume.txt','text':'Led implementation projects with customers.'})
 save_material(s,SCOPE,'cover_letter_base','Base','I led implementation projects and trained customers on software.')
 return s


def test_requires_materials_budget_and_only_one_active_journey(tmp_path):
 s=prepared(tmp_path);first=create(s,'web')
 assert 'authorization' not in first
 with pytest.raises(ValueError,match='already active'):create(s,'web')


def test_routes_one_new_job_to_writer_and_application_without_research(tmp_path,monkeypatch):
 from career_agent.relevance import Relevance
 monkeypatch.setattr('career_agent.relevance.rate_queue_job',lambda *args: Relevance(tier='fit',score=3,reason='Matches.'))
 s=prepared(tmp_path);j=create(s,'web');calls=[]
 job={'id':'new','title':'Implementation','company':'Example','url':'https://example.com/job','posting_text':'Implement software with customers','availability':'page_checked'}
 def discovery(store,r):store.finish(SCOPE,r['id'],'completed',{'jobs':[job]})
 def writer(store,r):
  calls.append('writing');store.finish(SCOPE,r['id'],'completed',{'writing_report':{'artifacts':{'documents':{}},'no_resume_changes':True}})
 def applying(store,scope,job_id,**kwargs):
  calls.append('applying');assert 'authorized_job_id' not in kwargs;assert kwargs['writing_run_id']
  rid=store.enqueue(SCOPE,{'mode':'anthropic','source':'web','max_results':1});store.finish(SCOPE,rid,'completed',{'agent':'applying','report':{'submitted':False,'status':'ready_for_review','reason':'Review in Applications'}})
  return {'run_id':rid,'report':{'submitted':False,'status':'ready_for_review','reason':'Review in Applications'}}
 monkeypatch.setattr('career_agent.harness.execute',discovery)
 monkeypatch.setattr('career_agent.writing.execute_writing',writer)
 monkeypatch.setattr('career_agent.applying.execute_application',applying)
 result=run(s,j['id']);assert result['status']=='ready_for_review';assert calls==['writing','applying'];assert len(result['run_ids'])==3
 assert s.experiment_budget()['status']=='paused'


def test_answers_are_scoped_to_pending_questions_and_preserve_profile(tmp_path):
 from career_agent.journeys import save_answers
 s=prepared(tmp_path);j=create(s,'web');rid=s.enqueue(SCOPE,{'mode':'anthropic','source':'web','max_results':1})
 s.finish(SCOPE,rid,'partial',{'agent':'applying','report':{'answer_assessments':[{'question':'How many programs?','status':'ask_user'}]}})
 s.put(SCOPE,'journey',j['id'],{**j,'status':'needs_attention','run_ids':[rid]})
 s.put(SCOPE,'application_profile','current',{'judgment_policy':{'salary_discretion':True},'answers':{'Existing?':'Yes'}})
 with pytest.raises(ValueError):save_answers(s,j['id'],{'Unrelated?':'Yes'})
 save_answers(s,j['id'],{'How many programs?':'2'})
 profile=s.get(SCOPE,'application_profile','current')
 assert profile['judgment_policy']['salary_discretion']
 assert profile['answers']=={'Existing?':'Yes','How many programs?':'2'}


def test_discovery_excludes_submitted_not_merely_saved_jobs(tmp_path):
 s=prepared(tmp_path)
 for jid in ('saved','submitted'):
  s.put(SCOPE,'job',jid,{'url':'https://example.com/jobs/'+jid})
 s.put(SCOPE,'application','a',{'job_id':'submitted','status':'submitted'})
 j=create(s,'web')
 assert j['exclude_job_ids']==['submitted']
 assert 'https://example.com/jobs/saved' not in j['exclude_identity_keys']


def test_saved_discovery_freezes_exact_jobs_without_search(tmp_path):
 from career_agent.journeys import create_from_discovery
 s=prepared(tmp_path)
 rid=s.enqueue(SCOPE,{'mode':'anthropic','source':'web','max_results':1})
 job={'id':'saved','title':'Implementation Specialist','company':'Example','url':'https://example.com/jobs/1'}
 s.finish(SCOPE,rid,'completed',{'jobs':[job]})
 row=create_from_discovery(s,rid)
 assert row['saved_candidates']==[job] and not row['jobs']
 assert row['discovery_run_id']==rid and row['saved_discovery']
 assert 'authorization' not in row
 assert row['run_ids']==[]


def test_discovery_excludes_uncertain_submissions_by_identity(tmp_path):
 s=prepared(tmp_path)
 s.put(SCOPE,'job','uncertain',{'url':'https://example.com/jobs/123'})
 s.put(SCOPE,'application','attempted',{'job_id':'uncertain','status':'prepared'})
 s.put(SCOPE,'submission_attempt','attempted',{'status':'claimed'})
 row=create(s,'web')
 assert row['exclude_job_ids']==['uncertain']
 assert row['exclude_identity_keys']


def test_targeted_resume_leaves_other_blocked_jobs_untouched(tmp_path,monkeypatch):
 from career_agent.journeys import resume
 s=prepared(tmp_path);j=create(s,'web')
 jobs=[{'job_id':key,'status':'needs_attention','reason':'pending answer','stage':'applying'} for key in ('retry','waiting')]
 s.put(SCOPE,'journey',j['id'],{**j,'status':'needs_attention','jobs':jobs})
 monkeypatch.setattr('career_agent.applications.prepare_application',lambda *args:{'id':'application'})
 monkeypatch.setattr('career_agent.journeys.launch',lambda *args:None)
 resume(s,j['id'],job_ids=['retry'])
 result=s.get(SCOPE,'journey',j['id'])
 assert result['jobs'][0]['status']=='pending'
 assert result['jobs'][1]==jobs[1]
 with pytest.raises(ValueError,match='belonging'):
  resume(s,j['id'],job_ids=['unrelated'])


def test_new_discovery_skips_jobs_owned_by_unfinished_workflow(tmp_path):
 s=prepared(tmp_path)
 for jid in ('waiting','saved'):
  s.put(SCOPE,'job',jid,{'url':'https://example.com/jobs/'+jid})
 s.put(SCOPE,'journey','prior',{'status':'needs_attention','jobs':[{'job_id':'waiting','status':'needs_attention'}]})
 row=create(s,'web')
 assert row['exclude_job_ids']==['waiting']
 assert 'https://example.com/jobs/waiting' in row['exclude_identity_keys']


def test_queue_handoff_judges_with_scoped_facts_and_reuses_decisions(tmp_path, monkeypatch):
    from career_agent.profile_facts import import_document
    from career_agent.relevance import queue_candidates
    from career_agent import providers, writing_structured
    from career_agent.writing_store import writing_snapshot

    store = prepared(tmp_path)
    import_document(store, SCOPE, b'Example Candidate\nSkills\nSQL\n', 'resume.txt', 'resume')
    row = create(store, 'web')
    roles = ['Senior Solutions Engineer', 'Solutions Engineer', 'Staff Solutions Engineer', 'Uncited stretch']
    jobs = [dict(id=str(i), title=title, company='Example', url=f'https://example.test/jobs/{i}',
                 description='SQL and customer implementations', location='Chicago') for i, title in enumerate(roles)]
    for job in jobs[1:]:
        store.put(SCOPE, 'job', job['id'], job)
    def provider(store, scope, run_id, *, model, search_required):
        assert model == 'claude-haiku-5-5' and scope == SCOPE and run_id == 'discovery' and not search_required
        return object()
    calls = []
    def structured(store, scope, rid, provider, tool, context, system, stage, limit):
        calls.append(context['posting']['title'])
        assert context['exclude_levels'] == []
        assert context['candidate_level'] == 'entry, associate'
        if calls[-1].startswith('Senior'):
            sql = next(f for f in context['facts'] if f['key'] == 'skills.sql')
            return dict(tier='stretch', score=1, reason='SQL implementation overlap.', stretch_evidence=[sql['id']],
                        gaps=['Depth of customer deployment experience'])
        if calls[-1].startswith('Staff'):
            return dict(tier='out', score=3, reason='Staff level.')
        if calls[-1] == 'Uncited stretch':
            return dict(tier='stretch', score=3, reason='Unsupported.', stretch_evidence=['missing'], gaps=['Ownership'])
        return dict(tier='fit', score=2, reason='Realistic implementation duties.')
    monkeypatch.setattr(providers, 'AnthropicProvider', provider)
    monkeypatch.setattr(writing_structured, 'structured_result', structured)
    prefs = {**row['preferences_snapshot']['preferences'], 'experience_levels': ['entry', 'associate'],
             'candidate_level': 'legacy text'}
    context = {'prefs': prefs, 'queue_id': row['id']}
    batch = queue_candidates(store, SCOPE, 'discovery', jobs, **context)
    assert [j['id'] for j in batch] == ['1', '0']
    assert queue_candidates(store, SCOPE, 'discovery', jobs[:3], **context) == batch and calls == roles
    assert not queue_candidates(store, SCOPE, 'discovery', [{**jobs[0], 'fit_tier': 'out'}], **context)
    assert not store.get(SCOPE, 'job', '3').get('fit_tier')
    stretch = store.get(SCOPE, 'job', '0')
    assert stretch['fit_tier'] == 'stretch' and store.get(SCOPE, 'job', '2')['fit_tier'] == 'out'
    snapshot = writing_snapshot(store, SCOPE, stretch)
    assert snapshot['job']['stretch_evidence'] == stretch['stretch_evidence'] and snapshot['job']['fit_tier'] == 'stretch'
