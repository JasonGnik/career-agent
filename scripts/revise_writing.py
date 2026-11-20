"""Bounded editorial revision of an existing structured draft, preserving its version."""
import fcntl,json,sys
from pathlib import Path
from career_agent.api import create_app,LOCAL_SCOPE
from career_agent.store import ident,now
from career_agent.writing import execute_writing
s=create_app().state.store
with (s.app_path.parent/'worker.lock').open('a') as lock:
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    parent=next(r for r in s.runs(LOCAL_SCOPE) if r['id']==sys.argv[1])
    budget=s.experiment_budget()
    if budget['remaining_usd']<=0 or not (budget.get('paused_reason') or '').startswith('Controlled writing test finished'):raise SystemExit('Budget unavailable or accounting pause')
    rid=ident()
    payload={k:v for k,v in parent.items() if k not in ('id','created_at','status','writing_report','evaluation','summary','finished_at','duration_ms')}
    payload.update(parent_run_id=parent['id'],previous_draft=parent['writing_report']['structured_documents'],editorial_feedback=Path(sys.argv[2]).read_text(),summary='Editorial revision',writing_fingerprint=rid)
    with s.db() as db:
        db.execute('INSERT INTO runs VALUES (?,?,?,?,?)',(rid,LOCAL_SCOPE,'running',json.dumps(payload),now()))
        db.execute('UPDATE experiment_budget SET paused_reason=NULL WHERE id=1')
    try:
        execute_writing(s,{'id':rid,'scope':LOCAL_SCOPE,'payload':payload})
        r=next(r for r in s.runs(LOCAL_SCOPE) if r['id']==rid)
        print(json.dumps({'run_id':rid,'status':r['status'],'summary':r['summary'],'artifacts':r.get('writing_report',{}).get('artifacts'),'cost':s.run_cost(LOCAL_SCOPE,rid)['estimated_usd']}),flush=True)
    finally:s.pause_experiment_budget('Controlled writing test finished; queued runs remain paused')
