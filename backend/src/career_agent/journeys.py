"""Bounded discovery -> optional letter -> application preparation workflow.

Runs in its own local process under the shared worker lock. Never drains other queues.
Each handoff is persisted; interrupted submissions must be reconciled, never replayed.
"""
from .file_io import lock_exclusive
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from .relevance import queue_candidates
from .letter_policy import get_policy
from .store import Store, ident, now

SCOPE='local-candidate'


def view(store,row):
    runs={r['id']:r for r in store.runs(SCOPE)}
    result={**row, 'jobs':[dict(j) for j in row.get('jobs',[])]}
    result.pop('authorization', None)
    result.pop('saved_candidates', None)
    if row.get('jobs'):
        _refresh_submission_states(store,result)
        if sum(j['status']=='completed' for j in result['jobs']) >= row.get('max_results',1):
            result.update(status='completed',stage='complete',summary='Submission target confirmed',stop_reason=None)

    result['stages']=[{'agent':runs[r].get('agent'),'id':r,'status':runs[r]['status'],'summary':runs[r].get('summary',''),'cost_usd':store.run_cost(SCOPE,r)['estimated_usd']} for r in row.get('run_ids',[]) if r in runs]
    latest=next((runs[r] for r in reversed(row.get('run_ids',[])) if r in runs and runs[r].get('agent')=='applying'),{})
    from .planner import progress
    result['progress']=progress(result)
    result['questions']=[]
    if result['status']=='needs_attention':
        for item in row.get('jobs',[]):
            if item['status']!='needs_attention':continue
            for q in item.get('questions',[]):
                if not q.get('question'):continue
                qid=item['job_id']+':'+hashlib.sha256(q['question'].encode()).hexdigest()[:16]
                result['questions'].append({**q,'question_id':qid,'job_id':item['job_id'],'company':item.get('company')})
        if not row.get('jobs'):
            result['questions']=latest.get('report',{}).get('answer_assessments',[])
    lease_free=False
    with (store.app_path.parent/'worker.lock').open('a', encoding='utf-8') as lock:
        try:
            lock_exclusive(lock, blocking=False)
            lease_free=True
        except BlockingIOError:pass
    result['can_resume']=lease_free and row['status'] in ('needs_attention','queued','running') and row.get('resume_count',0)<row.get('resume_limit',3)
    if result['status']=='ready_for_review' and result['progress']['uncertain']:
        result.update(status='needs_attention', stop_reason='Inspect the employer response before continuing')
    result.pop('materials_snapshot',None)
    result.pop('preferences_snapshot',None)
    result['cost_usd']=sum(r['cost_usd'] for r in result['stages'])
    return result


def create(store,source,*,max_results=1,cover_letter=True):
    from .writing_store import material_sources_snapshot
    if source not in ('web','greenhouse'):raise ValueError('Choose web or Greenhouse discovery')
    if isinstance(max_results,bool) or not isinstance(max_results,int) or not 1<=max_results<=20:raise ValueError('Choose between 1 and 20 jobs')
    _capacity(store)
    sources=material_sources_snapshot(store,SCOPE)
    if not sources['documents']:raise ValueError('Upload your original resume first')
    cover_letter = cover_letter and get_policy(store, SCOPE).mode == 'legacy'
    if cover_letter and not any(m['kind']=='cover_letter_base' for m in sources['materials']):raise ValueError('Upload a base cover letter first')
    from .job_identity import job_identity_keys
    # An uncertain submission is not proof of success, but must be excluded
    # from fresh discovery until reconciled, including equivalent posting URLs.
    attempted_applications = {a['id'] for a in store.all(SCOPE,'submission_attempt')}
    submitted_ids = {a.get('job_id') for a in store.all(SCOPE,'application')
                     if a.get('status') in {'applied','submitted','interview','offer','accepted','rejected'} or a.get('submitted_at') or a['id'] in attempted_applications}
    # An existing unfinished workflow owns its jobs. Resume it explicitly rather
    # than rediscovering the same account/login blocker in every new batch.
    submitted_ids.update(item['job_id'] for workflow in store.all(SCOPE,'journey')
                         if workflow.get('status') in ('queued','running','needs_attention','ready_for_review')
                         for item in workflow.get('jobs',[]) if item.get('job_id'))
    excluded_jobs = [j for j in store.all(SCOPE,'job') if j['id'] in submitted_ids]
    excluded_keys=sorted({key for j in excluded_jobs for key in job_identity_keys(j)})
    preferences=store.discovery_snapshot(SCOPE)
    if source=='greenhouse' and not preferences['preferences']['boards']:
        raise ValueError('Configure at least one employer board in Search settings')
    if source=='web':
        from .ats_schema import GREENHOUSE, LEVER, ASHBY
        from .job_identity import SMARTRECRUITERS_HOST
        preferences['preferences']['source_domains'] = sorted(GREENHOUSE | LEVER | {ASHBY, SMARTRECRUITERS_HOST})
        preferences['preferences']['search_note']=(preferences['preferences'].get('search_note','')+' Prefer a direct employer posting. Use a focused role query. For nationwide US remote jobs, do not require the city name in the keyword query; still check hiring geography.').strip()
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        if db.execute("SELECT 1 FROM records WHERE scope=? AND kind='journey' AND json_extract(payload,'$.status') IN ('queued','running')",(SCOPE,)).fetchone():raise ValueError('A workflow is already active')
        jid=ident();row={'status':'queued','stage':'discovery','source':source,'max_results':max_results,'cover_letter':cover_letter,'jobs':[],'run_ids':[],'created_at':now(),'updated_at':now(),'planner':{'version':1,'replace_blocked':True,'max_discovery_rounds':3,'discovery_rounds':1,'max_candidates':max_results*2},'planner_decisions':[],'materials_snapshot':sources,'exclude_identity_keys':excluded_keys,'exclude_job_ids':sorted(submitted_ids - {None}),'preferences_snapshot':preferences}
        db.execute('INSERT INTO records VALUES (?,?,?,?,?)',(SCOPE,'journey',jid,json.dumps(row),now()))
    return {'id':jid,**row}


def create_from_discovery(store, discovery_run_id, *, cover_letter=True):
    """Apply to the exact saved discovery result, without another search."""
    discovery = next((r for r in store.runs(SCOPE) if r['id'] == discovery_run_id), None)
    if not discovery or discovery.get('agent') != 'opportunity' or discovery['status'] not in ('completed', 'partial'):
        raise ValueError('Choose a finished discovery run')
    jobs = discovery.get('jobs', [])
    if not jobs or len(jobs) > 20 or len({j['id'] for j in jobs}) != len(jobs):
        raise ValueError('Saved discovery must contain 1–20 distinct jobs')
    row = create(store, discovery['source'], max_results=len(jobs), cover_letter=cover_letter)
    row.update(discovery_run_id=discovery_run_id, saved_discovery=True, saved_candidates=jobs)
    store.put(SCOPE, 'journey', row['id'], {k:v for k,v in row.items() if k != 'id'})
    return row


def save_answers(store,jid,answers):
    row=store.get(SCOPE,'journey',jid)
    if not row or row['status']!='needs_attention':raise ValueError('Workflow is not waiting for answers')
    questions=view(store,row).get('questions',[])
    if not isinstance(answers,dict) or not answers:raise ValueError('Provide displayed application answers')
    resolved=[]
    for key,answer in answers.items():
        matches=[q for q in questions if q.get('question_id')==key]
        if not matches:matches=[q for q in questions if q.get('question')==key]
        if len(matches)!=1 or not isinstance(answer,str) or not answer.strip() or len(answer)>2000:
            raise ValueError('Provide answers only to uniquely identified displayed application questions')
        resolved.append((matches[0],answer.strip()))
    if row.get('jobs'):
        for question,answer in resolved:
            job_id=question['job_id']
            local=store.get(SCOPE,'job_answers',job_id) or {}
            local.update(answers={**local.get('answers',{}),question['question']:answer},
                         journey_id=jid,origin='user_confirmation',updated_at=now())
            store.put(SCOPE,'job_answers',job_id,local)
        store.put(SCOPE,'journey_answers',ident(),{'journey_id':jid,'job_scoped':True,
            'answers':{q['question_id']:a for q,a in resolved},'origin':'user_confirmation','created_at':now()})
    else:
        # Compatibility for old single-job checkpoints that lack per-job rows.
        profile=store.get(SCOPE,'application_profile','current') or {}
        profile['answers']={**profile.get('answers',{}),**{q['question']:a for q,a in resolved}}
        store.put(SCOPE,'application_profile','current',profile)
        answer_id=ident()
        store.put(SCOPE,'journey_answers',answer_id,{'journey_id':jid,'answers':answers,'origin':'user_confirmation','created_at':now()})
        from .consolidation import record_confirmed_answers
        record_confirmed_answers(store,SCOPE,answer_id)
    return {'saved':len(answers)}


def resume(store,jid,*,job_ids=None):
    # Resume is explicit and cannot race a live worker or another browser owner.
    with (store.app_path.parent/'worker.lock').open('a', encoding='utf-8') as lock:
        try:lock_exclusive(lock, blocking=False)
        except BlockingIOError:raise ValueError('A worker still owns this workflow; wait before resuming')
        row=store.get(SCOPE,'journey',jid)
        if not row or row['status'] not in ('needs_attention','running','queued','ready_for_review'):raise ValueError('Only a stopped workflow can resume')
        if row['status']=='ready_for_review' and not job_ids:
            raise ValueError('Select the application to prepare again')
        if job_ids is not None and (not job_ids or not set(job_ids)<= {item['job_id'] for item in row.get('jobs',[])}):
            raise ValueError('Retry only jobs belonging to this workflow')
        if row.get('resume_count',0)>=row.get('resume_limit',3):raise ValueError('Resume limit reached; inspect traces before continuing')
        if any(r['id']!=jid and r['status'] in ('queued','running') for r in store.all(SCOPE,'journey')):raise ValueError('Another workflow is active')
        _capacity(store)
        from .applications import prepare_application
        for item in row.get('jobs',[]):
            if item['status']=='completed' or (item['status']=='ready_for_review' and not job_ids):continue
            if job_ids is not None and item['job_id'] not in job_ids:continue
            wid = item.get('writing_run_id')
            writing = next((r for r in store.runs(SCOPE) if r['id'] == wid), None) if wid else None
            if writing and writing['status'] not in ('completed', 'queued', 'running'):
                item.setdefault('previous_writing_run_ids', []).append(wid)
                item.pop('writing_run_id', None)
            app=prepare_application(store,SCOPE,item['job_id'])
            attempt=store.get(SCOPE,'submission_attempt',app['id'])
            if attempt and attempt.get('status')!='confirmed':
                item.update(status='needs_attention',reason='Submission attempt requires receipt reconciliation')
                continue
            item.pop('questions',None)
            item.update(status='pending',application_started=False)
        row.update(status='queued',resume_existing=True,resume_count=row.get('resume_count',0)+1,error=None)
        store.put(SCOPE,'journey',jid,row)
    launch(store,jid)
    return {'id':jid,'status':'queued'}


def launch(store,jid):
    log=store.app_path.parent/'journey-worker.log'
    with log.open('a', encoding='utf-8') as out:
        subprocess.Popen([sys.executable,'-m','career_agent.journeys',jid],stdout=out,stderr=out,start_new_session=True,env={**os.environ,'CAREER_DATA_DIR':str(store.app_path.parent)})


def _capacity(store):
    budget=store.experiment_budget()
    if not budget or budget['remaining_usd'] <= 0:
        raise ValueError('No approved testing budget remains')
    if budget['status']=='paused':
        raise ValueError('Testing budget is paused: '+str(budget.get('paused_reason') or 'operator pause'))


def _refresh_submission_states(store,row):
    """Reconcile persisted receipts/claims before allocating submission slots."""
    apps={a.get('job_id'):a for a in store.all(SCOPE,'application')}
    for item in row.get('jobs',[]):
        app=apps.get(item['job_id'])
        attempt=store.get(SCOPE,'submission_attempt',app['id']) if app else None
        if attempt and attempt.get('status')=='confirmed':
            item.update(status='completed',stage='complete',reason=None,submission_uncertain=False,
                        application_id=app['id'],application_run_id=attempt['run_id'],
                        blocker_code=None,planner_action='count_confirmed')
            row['run_ids']=list(dict.fromkeys([*row['run_ids'],attempt['run_id']]))
        elif attempt and attempt.get('phase')=='verification_pending':
            item.update(status='needs_attention',stage='verification_required',submission_uncertain=True,
                        reason='Employer verification requires your attention',blocker_code='human_verification',
                        planner_action='await_user')
        elif attempt:
            item.update(status='needs_attention',submission_uncertain=True,
                        reason='Submission attempt requires receipt reconciliation',
                        blocker_code='submission_uncertain',planner_action='reconcile_only')


def run(store,jid):
    """Explicit bounded runner. Never claims unrelated queued runs.

    A process death leaves started checkpoints for inspection, not automatic replay.
    The same graph handles one job and batches; a blocked job does not stop peers.
    """
    from .harness import execute
    from .writing_store import enqueue_writing
    from .writing import execute_writing
    from .applying import execute_application
    row=store.get(SCOPE,'journey',jid)
    if not row: raise ValueError('Workflow not found')
    def save(**changes):
        fresh=store.get(SCOPE,'journey',jid) or {}
        row['run_ids']=list(dict.fromkeys([*row.get('run_ids',[]),*fresh.get('run_ids',[])]))
        row.update(changes,updated_at=now());store.put(SCOPE,'journey',jid,row)
    def tiered_batch(rid, candidates):
        from .job_identity import job_identity_keys
        eligible = queue_candidates(store, SCOPE, rid, candidates,
                                    prefs=row['preferences_snapshot']['preferences'], queue_id=jid)
        kept = {j['id'] for j in eligible}
        excluded = [j for j in candidates if j['id'] not in kept]
        row['exclude_job_ids'] = sorted(set(row.get('exclude_job_ids', [])) | {j['id'] for j in excluded})
        row['exclude_identity_keys'] = sorted(set(row.get('exclude_identity_keys', []))
                                              .union(*(job_identity_keys(j) for j in excluded)))
        return eligible

    def getrun(rid):return next((r for r in store.runs(SCOPE) if r['id']==rid),None)
    activated=False
    try:
        with (store.app_path.parent/'worker.lock').open('a', encoding='utf-8') as lock:
            # A launched workflow may wait for an executing generic stage. The
            # daemon releases this lease before sleeping or claiming more work.
            lock_exclusive(lock)
            row=store.get(SCOPE,'journey',jid)
            if row['status'] not in ('queued','running'):return view(store,row)
            _capacity(store)
            activated=True
            save(status='running')
            rid=row.get('discovery_run_id')
            if not rid:
                rid=ident();payload={'agent':'opportunity','mode':'anthropic','source':row['source'],'max_results':row.get('max_results',1),'snapshot':row['preferences_snapshot'],'exclude_job_ids':row['exclude_job_ids'],'result_type':'discovery','journey_id':jid}
                # Commit the run and owning checkpoint together, before any remote work.
                row.update(discovery_run_id=rid,run_ids=[rid],stage='discovery')
                with store.db() as db:
                    db.execute('INSERT INTO runs VALUES (?,?,?,?,?)',(rid,SCOPE,'running',json.dumps(payload),now()))
                    db.execute("UPDATE records SET payload=? WHERE scope=? AND kind='journey' AND id=?",(json.dumps(row),SCOPE,jid))
                execute(store,{'scope':SCOPE,'id':rid,'payload':payload})
            discovery=getrun(rid)
            if not discovery or discovery['status'] in ('queued','running','interrupted'):
                raise ValueError('Discovery checkpoint interrupted; inspect and reconcile the run before continuing')
            if row.get('jobs') and not row.get('initial_queue_judged'):
                # Resume outstanding pre-tier jobs without revisiting started work or receipts.
                _refresh_submission_states(store, row)
                pending = {i['job_id']: i for i in row['jobs'] if i['status'] == 'pending'
                           and not (i.get('application_started') or i.get('writing_run_id') or i.get('application_run_id'))}
                if pending:
                    eligible = tiered_batch(rid, [i['job_snapshot'] for i in pending.values()])
                    row['jobs'] = [i for i in row['jobs'] if i['job_id'] not in pending]
                    row['jobs'].extend({**pending[j['id']], 'job_snapshot': j} for j in eligible)
                row['initial_queue_judged'] = True
                save()
            if not row.get('jobs') and not row.get('initial_queue_judged'):
                candidates = row.get('saved_candidates', discovery.get('jobs', []))
                if not candidates:
                    raise ValueError('Discovery found no new eligible jobs. '+discovery.get('summary',''))
                jobs = tiered_batch(rid, candidates)[:row.get('max_results', 1)]
                row.pop('saved_candidates', None)
                row['initial_queue_judged'] = True
                if row.get('saved_discovery') and jobs:
                    row['max_results'] = len(jobs)
                row['jobs']=[{'job_id':j['id'],'title':j['title'],'company':j.get('company'),'job_snapshot':j,'status':'pending','stage':'writing' if row.get('cover_letter',True) else 'applying'} for j in jobs]
                save()
            from .planner import decide, progress, exclusions, fresh_candidates
            while True:
                _refresh_submission_states(store,row)
                for item in row['jobs']:
                    _refresh_submission_states(store,row)
                    if item['status'] in ('completed','ready_for_review','needs_attention'):continue
                    if progress(row)['open_slots'] == 0:break
                    try:
                        _capacity(store)
                        job=item['job_snapshot']
                        import re
                        from urllib.parse import urlsplit
                        if urlsplit(job['url']).hostname in ('job-boards.greenhouse.io','boards.greenhouse.io'):
                            identity=re.fullmatch(r'Job Application for (.+) at (.+)',job['title'].strip())
                            if identity:job.update(title=identity.group(1),company=identity.group(2))
                        item.update(title=job['title'],company=job.get('company'))
                        from .job_identity import job_identity_keys
                        keys=job_identity_keys(job)
                        peers=[p for p in row['jobs'] if p is not item and p.get('application_started')]
                        if keys & set(row.get('exclude_identity_keys',[])) or any(keys & job_identity_keys(p['job_snapshot']) for p in peers):
                            raise ValueError('Equivalent requisition already saved or attempted in this batch')
                        if job['id'] in row['exclude_job_ids']:raise ValueError('Discovery returned a previously saved job')
                        if job.get('company') in (None,'Unknown','unknown',''):raise ValueError('Employer identity is missing')
                        from .applications import prepare_application
                        app=prepare_application(store,SCOPE,job['id']) if store.get(SCOPE,'job',job['id']) else None
                        attempt=store.get(SCOPE,'submission_attempt',app['id']) if app else None
                        # The transactionally persisted receipt is authoritative even
                        # when a crash prevented the run report from being finalized.
                        if attempt and attempt.get('status')=='confirmed':
                            item.update(status='completed',stage='complete',reason=None,
                                        application_run_id=attempt['run_id'],application_id=app['id'])
                            save(run_ids=list(dict.fromkeys([*row['run_ids'],attempt['run_id']])))
                            continue
                        # Reconcile a returned receipt before considering any new attempt.
                        applying_runs=[r for r in store.runs(SCOPE) if r.get('agent')=='applying' and (r.get('job') or {}).get('id')==job['id'] and (r.get('journey_id')==jid or r['id'] in row['run_ids'])]
                        confirmed=next((r for r in applying_runs if r.get('report',{}).get('submitted')),None)
                        if confirmed:
                            item.update(status='completed',stage='complete',application_run_id=confirmed['id']);save();continue
                        if attempt:
                            item['submission_uncertain']=True
                            raise ValueError('Prior submission attempt requires receipt reconciliation; never replay submission')
                        if item.get('application_started'):
                            raise ValueError('Application checkpoint interrupted; inspect before explicitly resuming')
                        store.put(SCOPE,'job',job['id'],job)
                        save(job_id=job['id'],job_title=job['title'],company=job['company'],stage=item['stage'])
                        wid=item.get('writing_run_id')
                        from .ats_schema import parse_posting
                        tailor = bool(parse_posting(job['url'], board=job.get('board_token') or job.get('board') or '', saved_id=job['id']))
                        if row.get('cover_letter',True) or tailor:
                            if not wid:
                                wid=enqueue_writing(store,SCOPE,job,tailor_resume=tailor,include_cover_letter=row.get('cover_letter',True),source_snapshot=row['materials_snapshot'],parent_run_id=row['discovery_run_id'])
                                item['writing_run_id']=wid;save(run_ids=[*row['run_ids'],wid])
                            writing=getrun(wid)
                            if writing['status']=='queued':
                                _capacity(store)
                                store.finish(SCOPE,wid,'running',{})
                                execute_writing(store,{'scope':SCOPE,'id':wid,'payload':writing})
                                writing=getrun(wid)
                            if writing['status']!='completed' or (not writing.get('writing_report',{}).get('artifacts') and
                                    not (tailor and not row.get('cover_letter', True) and writing.get('writing_report', {}).get('no_resume_changes'))):
                                raise ValueError('Writing needs inspection: '+writing.get('summary',''))
                        _capacity(store)
                        item.update(stage='applying',application_started=True);save(stage='applying')
                        result=execute_application(store,SCOPE,job['id'],writing_run_id=wid,max_turns=24,journey_id=jid,materials_snapshot=row['materials_snapshot'])
                        arid=result['run_id'];item['application_run_id']=arid;save(run_ids=list(dict.fromkeys([*row['run_ids'],arid])))
                        report=(getrun(arid) or {}).get('report') or result['report']
                        if report.get('answer_assessments'):
                            item['questions']=report['answer_assessments']
                        elif report.get('submitted'):
                            item['questions']=[]
                        else:
                            from .application_judgment import answers_for_job, normalize, confirmed_equivalent
                            saved_answers=answers_for_job(store,SCOPE,job['id'])
                            item['questions']=[q for q in item.get('questions',[]) if normalize(q['question']) not in {normalize(k) for k in saved_answers} and not confirmed_equivalent({'answers':saved_answers},q['question'],job)]
                        item['submission_uncertain']=report.get('status')=='submission_uncertain' or (report.get('status')=='verification_required' and report.get('submission_attempted',False))
                        item['application_outcome']=report.get('status','submitted' if report.get('submitted') else 'blocked')
                        item['blocker_code']=report.get('blocker_code')
                        item['planner_action']=report.get('planner_action')
                        if report.get('status')=='ready_for_review':
                            item.update(status='ready_for_review',stage='review',reason=report['reason'])
                            save()
                            continue
                        if not report.get('submitted'):raise ValueError(report.get('reason','Application requires attention'))
                        item.update(status='completed',stage='complete',reason=None)
                    except Exception as exc:
                        item.update(status='needs_attention',reason=str(exc)[:600])
                    save()
                _refresh_submission_states(store,row)
                decision=decide(row)
                row.setdefault('planner_decisions',[]).append({**decision,'at':now()})
                save(progress=progress(row))
                if decision['action'] != 'discover':break
                _capacity(store)
                # Freeze exclusions from this workflow and all other owned/attempted jobs.
                owned_ids={item['job_id'] for workflow in store.all(SCOPE,'journey')
                           for item in workflow.get('jobs',[]) if item.get('job_id')}
                owned_ids.update(a.get('job_id') for a in store.all(SCOPE,'application')
                                 if a.get('submitted_at') or a.get('status') in ('submitted','applied','interview','offer','accepted','rejected')
                                 or store.get(SCOPE,'submission_attempt',a['id']))
                owned_jobs=[j for j in store.all(SCOPE,'job') if j['id'] in owned_ids]
                excluded_ids,excluded_keys=exclusions(row,owned_jobs)
                rrid=row.get('replacement_discovery_run_id')
                if rrid:
                    replacement=getrun(rrid)
                    if not replacement or replacement['status'] in ('queued','running','interrupted'):
                        raise ValueError('Replacement discovery interrupted; reconcile before continuing')
                else:
                    rrid=ident()
                    payload={'agent':'opportunity','mode':'anthropic','source':row['source'],
                             'max_results':decision['count'],'snapshot':row['preferences_snapshot'],
                             'exclude_job_ids':sorted(excluded_ids),'exclude_identity_keys':sorted(excluded_keys),
                             'result_type':'discovery','journey_id':jid}
                    row['planner']['discovery_rounds']=row['planner'].get('discovery_rounds',1)+1
                    row.update(replacement_discovery_run_id=rrid,run_ids=[*row['run_ids'],rrid],stage='discovery')
                    with store.db() as db:
                        db.execute('INSERT INTO runs VALUES (?,?,?,?,?)',(rrid,SCOPE,'running',json.dumps(payload),now()))
                        db.execute("UPDATE records SET payload=? WHERE scope=? AND kind='journey' AND id=?",(json.dumps(row),SCOPE,jid))
                    execute(store,{'scope':SCOPE,'id':rrid,'payload':payload})
                    replacement=getrun(rrid)
                    if not replacement or replacement['status'] in ('queued','running','interrupted'):
                        raise ValueError('Replacement discovery interrupted; reconcile before continuing')
                candidates = fresh_candidates(row, replacement.get('jobs', []), len(replacement.get('jobs', [])), owned_jobs)
                fresh = tiered_batch(rrid, candidates)[:decision['count']]
                row.pop('replacement_discovery_run_id',None)
                row['jobs'].extend({'job_id':j['id'],'title':j['title'],'company':j.get('company'),
                                   'job_snapshot':j,'status':'pending','stage':'writing' if row.get('cover_letter',True) else 'applying'} for j in fresh)
                row['planner']['no_progress']=not bool(fresh)
                save()
            p=progress(row)
            complete=p['confirmed']>=p['target']
            ready=p['ready_for_review'] and not p['open_slots'] and not p['uncertain']
            shortfall=not complete and not p['blocked'] and not p['uncertain']
            save(status='completed' if complete else 'ready_for_review' if ready else 'partial' if shortfall else 'needs_attention',
                 stage='complete' if complete else 'review',progress=p,
                 stop_reason=None if complete else decision['reason'],
                 summary=f"{p['ready_for_review']} ready for review" if p['ready_for_review'] else f"{p['confirmed']}/{p['target']} applications confirmed")
    except BlockingIOError:
        # Another owner may be advancing this record: do not overwrite its state.
        return view(store,store.get(SCOPE,'journey',jid))
    except Exception as exc:
        save(status='needs_attention',error=str(exc)[:600])
    finally:
        if activated and store.experiment_budget()['status']!='paused':
            store.pause_experiment_budget('Application workflow finished; other queued work remains paused')
    return view(store,row)


if __name__=='__main__':
    store=Store(Path(os.environ['CAREER_DATA_DIR']))
    print(json.dumps(run(store,sys.argv[1])),flush=True)
