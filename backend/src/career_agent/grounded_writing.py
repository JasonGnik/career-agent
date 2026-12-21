"""Record one grounded writing run and its metered model calls."""
import json
from contextlib import contextmanager

from .claim_checker import metered_calls
from .config import settings
from .store import now
from .providers import ProviderLimit


@contextmanager
def grounded_run(store, scope, job, inputs, rid, *, result_type, summary):
    payload = dict(agent='writing', result_type=result_type, mode=settings(store.app_path.parent)['CAREER_MODEL_PROVIDER'], source='profile',
                   harness_version='grounded-writing-v1', job={k: job.get(k) for k in ('id', 'title', 'company')},
                   snapshot={'input_hash': inputs}, summary=summary, assessments=[], jobs=[])
    checkpoint = store.get(scope, 'draft_retry', rid) if result_type == 'answer_draft' else None
    if checkpoint:
        store.finish(scope, rid, 'running', {'error_type': None})
    else:
        with store.db() as db:
            if result_type == 'answer_draft' and str(job.get('id')).startswith('finder-'):
                db.execute('BEGIN IMMEDIATE')
                if not db.execute("SELECT 1 FROM records WHERE scope=? AND kind='apply_card' AND id=?",
                                  (scope, job['id'])).fetchone():
                    raise ValueError('Review card cleared')
            db.execute('INSERT INTO runs VALUES (?,?,?,?,?)', (rid, scope, 'running', json.dumps(payload), now()))

    replies = (checkpoint or {}).get('replies', {}) if result_type == 'answer_draft' else None
    try:
        yield metered_calls(store, scope, rid, job_id=job.get('identity') or job.get('id'), replies=replies)
    except ProviderLimit:
        if replies is not None:
            store.put(scope, 'draft_retry', rid, {'replies': replies})
        store.finish(scope, rid, 'interrupted', {'summary': 'Provider limit reached'})
        raise
    except Exception as exc:
        store.finish(scope, rid, 'failed', {'summary': summary, 'error_type': type(exc).__name__})
        raise
    else:
        store.finish(scope, rid, 'completed', {'summary': summary})
