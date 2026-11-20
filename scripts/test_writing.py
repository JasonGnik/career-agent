"""One controlled structured-writing run; never drains queued work or uploads files."""
import fcntl
import json
import sys
from career_agent.api import create_app,LOCAL_SCOPE
from career_agent.writing_store import enqueue_writing
from career_agent.writing import execute_writing
s=create_app().state.store
with (s.app_path.parent/'worker.lock').open('a') as lock:
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    budget=s.experiment_budget()
    if not budget or budget['remaining_usd']<=0:raise SystemExit('Approved allowance exhausted')
    reason=budget.get('paused_reason') or ''
    if reason and not reason.startswith(('Controlled application test finished','Controlled writing test finished','Controlled discovery finished')):raise SystemExit('Accounting pause requires review')
    job=s.get(LOCAL_SCOPE,'job',sys.argv[1]);s.assert_job_usable(LOCAL_SCOPE,job)
    rid=enqueue_writing(s,LOCAL_SCOPE,job,include_cover_letter=True,tailor_resume="--tailor-resume" in sys.argv[2:])
    row=next(r for r in s.runs(LOCAL_SCOPE) if r['id']==rid)
    if row['status']=='completed':raise SystemExit('Existing completed artifacts; inspect them instead of regenerating')
    if '--text-only' in sys.argv[2:]:
        row['render_artifacts'] = False
        with s.db() as db:
            db.execute("UPDATE runs SET payload=json_set(payload, '$.render_artifacts', json('false')) WHERE id=?", (rid,))
    with s.db() as db:db.execute('UPDATE experiment_budget SET paused_reason=NULL WHERE id=1')
    try:
        s.finish(LOCAL_SCOPE,rid,'running',{})
        execute_writing(s,{'scope':LOCAL_SCOPE,'id':rid,'payload':row})
        result=next(r for r in s.runs(LOCAL_SCOPE) if r['id']==rid)
        print(json.dumps({'run_id':rid,'status':result['status'],'summary':result['summary'],'artifacts':result.get('writing_report',{}).get('artifacts'),'cost':s.run_cost(LOCAL_SCOPE,rid)['estimated_usd']}),flush=True)
    finally:s.pause_experiment_budget('Controlled writing test finished; queued runs remain paused')
