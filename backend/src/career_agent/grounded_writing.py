"""Record one grounded writing run and its metered model calls."""
import json
from contextlib import contextmanager

from .claim_checker import metered_calls
from .config import settings
from .store import now


@contextmanager
def grounded_run(store, scope, job, inputs, rid, *, result_type, summary):
    payload = dict(agent='writing', result_type=result_type, mode=settings(store.app_path.parent)['CAREER_MODEL_PROVIDER'], source='profile',
                   harness_version='grounded-writing-v1', job={k: job.get(k) for k in ('id', 'title', 'company')},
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
