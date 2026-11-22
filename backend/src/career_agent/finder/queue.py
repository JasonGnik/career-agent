"""Finder jobs in the shared worker queue. Inputs are frozen at enqueue time."""
import json
from pathlib import Path

from ..store import ident, now
from .criteria import Criteria
from .runtime import DEMO_SCOPE, demo_store, require_live, run_finder

EXAMPLE = Path(__file__).resolve().parents[3] / 'criteria.example.yaml'


def saved_criteria(store, scope):
    saved = store.get(scope, 'settings', 'finder_criteria')
    return Criteria.model_validate(saved['criteria']) if saved else Criteria.load(EXAMPLE)


def enqueue(store, scope, dry_run):
    if not dry_run:
        require_live()
        budget = store.experiment_budget()
        if budget and (budget['status'] == 'paused' or budget['remaining_usd'] <= 0):
            raise ValueError('Shared experiment allowance paused or exhausted')
    criteria = saved_criteria(store, scope)
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        active = db.execute("""SELECT id FROM runs WHERE scope=? AND status IN ('queued','running')
            AND json_extract(payload,'$.agent')='finder' AND json_extract(payload,'$.dry_run')=?""",
                            (scope, dry_run)).fetchone()
        if active:
            return active['id']
        run_id = ident()
        payload = {'agent': 'finder', 'result_type': 'finder', 'criteria': criteria.model_dump(),
                   'dry_run': dry_run, 'summary': 'Waiting for the local worker'}
        db.execute('INSERT INTO runs VALUES (?,?,?,?,?)', (run_id, scope, 'queued', json.dumps(payload), now()))
    return run_id


def execute_finder(store, run):
    payload, scope, run_id = run['payload'], run['scope'], run['id']
    dry = payload['dry_run']
    try:
        workspace = demo_store(store.app_path.parent) if dry else store
        _, summary = run_finder(workspace, DEMO_SCOPE if dry else scope, run_id,
                                Criteria.model_validate(payload['criteria']), dry_run=dry)
        reason = summary['stop_reason']
        status = {'budget_stop': 'partial', 'failed': 'failed'}.get(reason, 'completed')
        message = reason.replace('_', ' ')
    except ValueError as exc:
        status, message = 'failed', str(exc)
    except Exception as exc:
        # Keep the shared daemon available for the next job. Raw transport errors may be private.
        status, message = 'failed', f'Finder stopped ({type(exc).__name__})'
    store.finish(scope, run_id, status, {'summary': message})
