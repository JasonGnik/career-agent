"""Select between two grounded exports using the same frozen posting rubric."""
from ..file_io import lock_exclusive
import json
import os
from pathlib import Path

from ..claim_checker import HAIKU
from ..config import settings
from ..file_io import write_json
from .catalog import RUBRIC, RubricInputError, digest, items_for
from .fit import active_facts
from .grader import grade, same_text
from .posting import description_hash, posting_rubric


def select_resume(store, scope, run_id, job, facts, base, tailored, *, force_regrade=False):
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
        facts = active_facts(facts)
        items = items_for('resume', criteria, facts)
        possible = sum(max(item['scale']) * item['weight'] for item in items)
        decision.update(criteria=criteria, possible=possible)

        def check(doc):
            if (doc['status'] != 'complete' or doc['possible'] != possible or
                    any(row['flags'] for row in doc['items'])):
                raise RubricInputError('Incomplete resume grade')
            earned = doc['earned']
            if type(earned) is not int or not 0 <= earned <= possible:
                raise RubricInputError('Invalid resume grade')
            return doc

        def document(text, **kwargs):
            return check(grade(store, 'resume', text, base, job, criteria, facts, [], scope=scope,
                               run_id=run_id, **kwargs))

        # A changed source of evidence or denominator invalidates the base comparison.
        context = [job.get(k) for k in ('identity', 'title', 'company', 'company_aliases', 'description')]
        key = digest([scope, context, base, facts, RUBRIC, items, HAIKU])
        directory = cache / 'resume-gate-bases'
        directory.mkdir(exist_ok=True, mode=0o700)
        path = directory / (key + '.json')
        with path.with_suffix('.lock').open('a', encoding='utf-8') as lock:
            lock_exclusive(lock)
            decision['base_cached'] = path.exists() and not force_regrade
            if decision['base_cached']:
                entry = check(json.loads(path.read_text(encoding='utf-8')))
            else:
                entry = {**document(base), 'run_id': run_id}
                if not force_regrade:
                    write_json(path, entry)
        decision.update(base_points=entry['earned'], base_run_id=entry['run_id'])
        reuse = same_text(base, tailored) and not force_regrade
        earned = document(tailored, **({'prior_grade': entry} if reuse else {}))['earned']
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
