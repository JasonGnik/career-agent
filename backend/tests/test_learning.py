from career_agent.store import Store
from career_agent.learning import assess_fit, save_feedback, replay_saved_jobs, feedback_memories, experience_evidence
from career_agent.models import Preferences


def job(id='one', years=2):
    return {'id':id, 'title':'Project Manager', 'company':'Example', 'url':f'https://example.com/{id}',
            'description':f'Required qualifications\n{years}+ years of project management experience.',
            'availability':'page_checked', 'filter_checks':[{'filter':'employment_types','status':'clear','importance':'required'}]}


def test_strong_stretch_and_feedback_poor_fit(tmp_path):
    store=Store(tmp_path); prefs=Preferences(target_roles='Project Manager',experience_levels=['entry','associate']).model_dump()
    store.put('u','settings','preferences',prefs)
    for j in (job('junior',2),job('stretch',5),job('senior',10)): store.put('u','job',j['id'],j)
    assert assess_fit(job(years=2),prefs)['label']=='strong_match'
    assert assess_fit(job(years=5),prefs)['label']=='stretch'
    save_feedback(store,'u','senior',{'decision':'poor_fit','reason':'10 years is too much','reason_code':'too_senior','remember':True})
    replay=replay_saved_jobs(store,'u')
    assert replay['counts']=={'strong_match':1,'stretch':1,'poor_fit':1,'needs_review':0}
    assert replay['cost_usd']==0 and replay['searches']==0
    assert store.discovery_snapshot('u')['feedback_memories'][0]['signal']['years']==10
    assert not feedback_memories(store,'other')
    assert store.episodes('u')[0]['details']['kind']=='user_feedback'


def test_auto_outliers_never_create_user_preferences(tmp_path):
    store=Store(tmp_path);store.put('u','job','one',job(years=10))
    replay_saved_jobs(store,'u')
    assert not store.all('u','fact')
    assert store.all('u','learning_review')
    assert not store.all('u','procedure')


def test_correction_and_forget_remove_ranking_signal(tmp_path):
    store=Store(tmp_path);store.put('u','job','one',job(years=10))
    save_feedback(store,'u','one',{'decision':'poor_fit','reason_code':'too_senior','reason':'Too senior','remember':True})
    save_feedback(store,'u','one',{'decision':'stretch','reason_code':'other','reason':'Actually worth a look','remember':False})
    assert not feedback_memories(store,'u')
    assert len(store.episodes('u'))==2
    assert store.get('u','job','one')['fit']['label']=='stretch'


def test_source_conflict_cannot_be_overruled_by_thumbs_up():
    j=job();j['availability']='closed'
    assert assess_fit(j,{}, {'decision':'strong_match'})['label']=='poor_fit'


def test_required_years_not_company_age_or_preferred():
    j=job();j['description']='Our company has 30 years of industry experience.\nRequired qualifications\n2+ years of project management experience.\nPreferred qualifications\n10+ years of management experience.'
    assert [e['years'] for e in experience_evidence(j)]==[2]
    j['description']='Required qualifications\nBachelor degree and 5+ years of relevant experience\nOR\nMaster degree and 3+ years of relevant experience'
    assert [e['years'] for e in experience_evidence(j)]==[3]


def test_unknowns_are_not_strong_matches():
    j=job();j['filter_checks'].append({'filter':'location','status':'unknown','importance':'required'})
    assert assess_fit(j,{'target_roles':'Project Manager'})['label']=='needs_review'


def test_proposed_procedure_not_retrieved(tmp_path):
    from career_agent.harness import retrieve
    store=Store(tmp_path)
    store.put('u','procedure','new',{'text':'Project manager experience lessons','status':'proposed','agent':'opportunity'})
    assert not retrieve(store,'u','project')['procedures']


def test_business_degree_does_not_look_like_company_age():
    evidence = experience_evidence({'description': "Required Qualifications:\nBachelor's Degree in Business AND 4+ years experience in program management\nAdditional Preferred Qualifications\nMaster's degree AND 6+ years experience"})
    assert [e['years'] for e in evidence] == [4]


def test_optout_and_correction_cannot_be_relearned(tmp_path):
    from career_agent.harness import retrieve
    from career_agent.learning import preference_episode_allowed
    s=Store(tmp_path);s.put('u','job','one',job(years=10))
    old=save_feedback(s,'u','one',{'decision':'poor_fit','reason_code':'too_senior','reason':'Project manager too senior','remember':True})
    assert preference_episode_allowed(s,'u',old['episode_id'])
    s.put('u','fact','model-copy',{'kind':'preference','text':'Project manager too senior','source_id':old['episode_id'],'origin':'model'})
    save_feedback(s,'u','one',{'decision':'comment','reason':'Please forget that project manager feedback','remember':False})
    assert not preference_episode_allowed(s,'u',old['episode_id'])
    assert not retrieve(s,'u','project')['episodes']
    assert not s.get('u','fact','model-copy')


def test_evaluation_uses_frozen_run_feedback(tmp_path):
    from career_agent.learning import evaluate_job
    s=Store(tmp_path);s.put('u','job','one',job(years=10));prefs=Preferences(experience_levels=['entry']).model_dump()
    frozen={'feedback_memories':[], 'feedback_records':[]}
    save_feedback(s,'u','one',{'decision':'poor_fit','reason_code':'too_senior','reason':'Too much experience','remember':True})
    assert evaluate_job(s,'u',job(years=10),prefs,frozen_feedback=frozen)['fit']['label']=='stretch'
    assert evaluate_job(s,'u',job(years=10),prefs)['fit']['label']=='poor_fit'


def test_next_discovery_loads_feedback_and_does_not_count_poor_fit(tmp_path):
    import json
    from career_agent.harness import execute
    from career_agent.providers import BudgetStop
    from test_discovery import lead, ScriptedModel
    from support import discovery_item, read_test_pages
    s=Store(tmp_path); rows=[lead('one'),lead('two')]
    rows[1]['content']+='\nRequired qualifications\n10+ years of project management experience.'
    s.put('u','job','two',{**rows[1],'description':rows[1]['content'],'availability':'page_checked'})
    save_feedback(s,'u','two',{'decision':'poor_fit','reason':'10 years is too much','reason_code':'too_senior','remember':True})
    class Model(ScriptedModel):
        def respond(self,messages,*args):
            assert '10 years is too much' in json.dumps(messages)
            return super().respond(messages,*args)
    provider=Model([('search_jobs',{'query':'Project Manager'}),('read_postings',{'source_ids':['one','two']}),
                    ('submit_jobs',{'jobs':[discovery_item(r) for r in rows]}),BudgetStop('test endpoint')])
    id=s.enqueue('u',{'mode':'anthropic','source':'web','max_results':2})
    execute(s,s.claim(),provider,source_loader=lambda *args:(rows,[]),page_reader=read_test_pages)
    run=s.runs('u')[0]
    assert [j['id'] for j in run['jobs']]==['one']
    assert any(j['source_id']=='two' and j['origin']=='fit_evaluation' for j in run['deferred'])
    assert next(e for e in s.events('u',id) if e['kind']=='retrieval_gate')['payload']['decision']=='retrieve'


def test_ordinary_run_episode_cannot_become_user_preference(tmp_path):
    from test_system import memory_run, MemoryProvider
    s=Store(tmp_path)
    memory_run(s,MemoryProvider())
    assert not s.all('one','fact')
    assert any(e['kind']=='tool_error' and 'current feedback episode' in str(e['payload']) for e in s.events('one',s.runs('one')[0]['id']))
