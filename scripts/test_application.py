"""Run one explicitly authorized application test, without draining queued work."""
import fcntl
import json
import sys
from pathlib import Path
from career_agent.api import create_app, LOCAL_SCOPE
from career_agent.applying import execute_application

app=create_app();store=app.state.store
with (store.app_path.parent/'worker.lock').open('a') as lock:
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    budget=store.experiment_budget()
    if not budget or budget['remaining_usd']<=0: raise SystemExit('No remaining authorized budget')
    reason=budget.get('paused_reason') or ''
    if reason and not reason.startswith(('Controlled discovery finished','Controlled application test finished','Controlled writing test finished')):
        raise SystemExit('Accounting pause requires review before running')
    with store.db() as db: db.execute('UPDATE experiment_budget SET paused_reason=NULL WHERE id=1')
    try:
        result=execute_application(store,LOCAL_SCOPE,sys.argv[1],authorized_job_id=sys.argv[1] if '--submit-approved' in sys.argv else None,application_url=sys.argv[sys.argv.index('--application-url')+1] if '--application-url' in sys.argv else None,writing_run_id=sys.argv[sys.argv.index('--writing-run')+1] if '--writing-run' in sys.argv else None,restart='--restart' in sys.argv,max_turns=24)
        output=store.app_path.parent/'last-application-test.json'
        output.write_text(json.dumps(result,indent=2));output.chmod(0o600)
        print(json.dumps({'run_id':result['run_id'],'report':result['report'],'cost_usd':result['cost']['estimated_usd']}),flush=True)
    finally:
        store.pause_experiment_budget('Controlled application test finished; queued writing runs remain paused')
