"""Finder jobs in the shared worker queue. Inputs are frozen at enqueue time."""
import json

from ..store import ident, now
from .criteria import Criteria
from .sources import DOMAINS, MyGreenhouse
from .runtime import require_live, require_profile, run_live


def saved_criteria(store, scope):
    saved = store.get(scope, 'settings', 'finder_criteria')
    if not saved:
        return Criteria(enabled_routes=list(DOMAINS), remote_ok=False, per_branch_search_budget=2)
    data = saved['criteria']
    routes = [r for r in data['enabled_routes'] if r in DOMAINS or r == MyGreenhouse.route]
    return Criteria.model_validate({**data, 'enabled_routes': routes})


def enqueue(store, scope, submitted=None):
    require_profile(store, scope)
    require_live()
    budget = store.experiment_budget()
    if budget and (budget['status'] == 'paused' or budget['remaining_usd'] <= 0):
        raise ValueError('Shared experiment allowance paused or exhausted')
    criteria = submitted or saved_criteria(store, scope)
    criteria.validate_for_run()
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        active = db.execute("""SELECT id FROM runs WHERE scope=? AND status IN ('queued','running')
            AND json_extract(payload,'$.agent')='finder' AND coalesce(json_extract(payload,'$.dry_run'),0)=0""",
                            (scope,)).fetchone()
        if active:
            return active['id']
        if submitted is not None:
            db.execute("""INSERT INTO records VALUES (?,?,?,?,?) ON CONFLICT(scope,kind,id)
                          DO UPDATE SET payload=excluded.payload""", (scope, 'settings', 'finder_criteria',
                          json.dumps({'criteria': criteria.model_dump()}), now()))
        run_id = ident()
        payload = {'agent': 'finder', 'result_type': 'finder', 'criteria': criteria.model_dump(),
                   'summary': 'Waiting for the local worker'}
        db.execute('INSERT INTO runs VALUES (?,?,?,?,?)', (run_id, scope, 'queued', json.dumps(payload), now()))
    return run_id


def execute_finder(store, run):
    payload, scope, run_id = run['payload'], run['scope'], run['id']
    try:
        if payload.get('dry_run'):  # A demo left queued by an older UI must never become a paid run.
            store.finish(scope, run_id, 'interrupted', {'summary': 'Legacy demo closed.'})
            return
        _, summary = run_live(store, scope, run_id, Criteria.model_validate(payload['criteria']))
        reason = summary['stop_reason']
        status = {'budget_stop': 'partial', 'failed': 'failed'}.get(reason, 'completed')
        message = {'budget_stop': 'Search paused before the next paid request. Check the budget and provider status.',
                   'failed': 'Search stopped after a provider or source error. Check the run trace.'}.get(
                       reason, reason.replace('_', ' '))
        if summary.get('warning'):
            if reason in ('budget_stop', 'failed'):
                message += ' ' + summary['warning']
            else:
                status, message = 'partial', summary['warning']
    except ValueError as exc:
        status, message = 'failed', str(exc)
    except Exception as exc:
        # Keep the shared daemon available for the next job. Raw transport errors may be private.
        status, message = 'failed', f'Finder stopped ({type(exc).__name__})'
    store.finish(scope, run_id, status, {'summary': message})
