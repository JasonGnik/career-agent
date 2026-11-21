"""Select between two grounded exports using the same frozen posting rubric."""
import fcntl
import json
import os
from pathlib import Path

from ..claim_checker import HAIKU
from ..config import settings
from ..live_eval.materials import save
from .catalog import RUBRIC, RubricInputError, digest, items_for
from .grader import grade
from .posting import description_hash, posting_rubric


def select_resume(store, scope, run_id, job, facts, base, tailored):
    config = settings()
    if config['CAREER_RESUME_GATE'] == '0':
        return dict(status='disabled', selected='tailored')

    decision = dict(status='incomplete', selected='base', reason='rubric_gate', version=RUBRIC, run_id=run_id,
                    base_points=None, tailored_points=None, possible=None, margin=None)
    try:
        margin = int(config['CAREER_RESUME_GATE_MARGIN'] or '2')
        if margin < 0:
            raise ValueError('Margin must be nonnegative')
        job = {**job, 'identity': job.get('identity') or job['id']}
        decision.update(margin=margin, description_sha256=description_hash(job['description']))
        cache = Path(os.environ.get('CAREER_RUBRIC_CACHE') or store.app_path.parent / 'posting-cache')
        criteria, _ = posting_rubric(store, cache, job['description'], job['identity'], scope=scope, run_id=run_id)
        if not criteria['must']:
            raise RubricInputError('Missing mandatory posting criteria')
        items = items_for('resume', criteria)
        possible = sum(max(item['scale']) * item['weight'] for item in items)
        decision.update(criteria=criteria, possible=possible)

        def points(text):
            doc = grade(store, 'resume', text, base, job, criteria, facts, [], scope=scope, run_id=run_id)
            if (doc['status'] != 'complete' or doc['possible'] != possible or
                    any(row['flags'] for row in doc['items'])):
                raise RubricInputError('Incomplete resume grade')
            earned = doc['earned']
            if type(earned) is not int or not 0 <= earned <= possible:
                raise RubricInputError('Invalid resume grade')
            return earned

        # A changed source of evidence or denominator invalidates the base comparison.
        context = [job.get(k) for k in ('identity', 'title', 'company', 'company_aliases', 'description')]
        key = digest([scope, context, base, facts, RUBRIC, items, HAIKU])
        directory = cache / 'resume-gate-bases'
        directory.mkdir(exist_ok=True, mode=0o700)
        path = directory / (key + '.json')
        with path.with_suffix('.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            decision['base_cached'] = path.exists()
            if decision['base_cached']:
                entry = json.loads(path.read_text(encoding='utf-8'))
                if (entry['possible'] != possible or type(entry['earned']) is not int or
                        not 0 <= entry['earned'] <= possible):
                    raise RubricInputError('Invalid cached base grade')
            else:
                entry = dict(earned=points(base), possible=possible, run_id=run_id)
                save(path, entry)
        decision.update(base_points=entry['earned'], base_run_id=entry['run_id'])
        earned = entry['earned'] if base == tailored else points(tailored)
        decision.update(status='complete', tailored_points=earned)
        if earned >= entry['earned'] + margin:
            decision.update(selected='tailored', reason='margin_met')
        else:
            decision['message'] = (f'Kept your original resume: tailored version scored {earned}/{possible} '
                                   f'vs base {entry["earned"]}/{possible}.')
    except Exception as exc:
        # Provider and validation exceptions may contain private material. A failed grade
        # never supplies points or releases the proposal. Reservations stay on the run.
        decision.update(error_type=type(exc).__name__,
                        message='Kept your original resume because rubric grading was incomplete.')
    store.event(scope, run_id, 'resume_gate', {k: v for k, v in decision.items() if k != 'criteria'})
    return decision
