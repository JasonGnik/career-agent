"""The packet writer uses the same structured tool call and spending ledger as /writing."""
import json
from contextlib import contextmanager

from .config import readiness
from .claim_checker import metered_calls
from .store import ident, now


@contextmanager
def packet_run(store, scope, job, inputs, rid, summary):
    payload = dict(agent='writing', result_type='review_packet', mode='anthropic', source='profile',
                   harness_version='review-packet-v4', job={k: job.get(k) for k in ('id', 'title', 'company')},
                   snapshot={'input_hash': inputs}, summary=summary, assessments=[], jobs=[])
    with store.db() as db:
        db.execute('INSERT INTO runs VALUES (?,?,?,?,?)', (rid, scope, 'running', json.dumps(payload), now()))

    try:
        yield metered_calls(store, scope, rid, job_id=job.get('identity') or job.get('id'))
    except Exception as exc:
        store.finish(scope, rid, 'failed', {'summary': summary, 'error_type': type(exc).__name__})
        raise
    else:
        store.finish(scope, rid, 'completed', {'summary': summary})


@contextmanager
def packet_writers(store, scope, job, inputs, use_model, *, run_id=None):
    if not use_model or not readiness(require_search=False, model_key='CAREER_TAILOR_MODEL')['ready']:
        yield None
        return
    with packet_run(store, scope, job, inputs, run_id or ident(), 'Generated proposals for grounding checks') as call:
        yield call
