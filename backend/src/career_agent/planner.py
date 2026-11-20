"""Pure, bounded completion planner. No browser actions or model calls.

Prepared drafts, confirmed receipts and uncertain attempts reserve target slots.
The target controls the amount of preparation. Human approval is application-scoped.
"""
from .job_identity import job_identity_keys


def progress(row):
    jobs = row.get('jobs', [])
    confirmed = sum(j.get('status') == 'completed' for j in jobs)
    uncertain = sum(j.get('status') != 'completed' and j.get('submission_uncertain', False) for j in jobs)
    pending = sum(j.get('status') == 'pending' for j in jobs)
    ready = sum(j.get('status') == 'ready_for_review' for j in jobs)
    target = row.get('max_results', 1)
    return {'target': target, 'confirmed': confirmed, 'uncertain': uncertain,
            'ready_for_review': ready, 'pending': pending, 'blocked': sum(j.get('status') == 'needs_attention' for j in jobs),
            'open_slots': max(0, target - confirmed - uncertain - ready)}


def decide(row):
    p = progress(row)
    policy = row.get('planner', {})
    if p['confirmed'] >= p['target']:
        return {'action': 'complete', 'reason': 'Confirmed submission target reached', **p}
    if p['open_slots'] == 0 and p['ready_for_review'] and not p['uncertain']:
        return {'action':'review', 'reason':'Review each prepared application in Applications', **p}
    if p['open_slots'] == 0:
        return {'action': 'reconcile', 'reason': 'Unconfirmed submissions reserve remaining target slots', **p}
    if p['pending']:
        return {'action': 'apply', 'reason': 'Process pending candidates', **p}
    if row.get('saved_discovery') or not policy.get('replace_blocked', False):
        return {'action': 'stop', 'reason': 'Exact saved-job workflow; replacement discovery is disabled', **p}
    if row.get('replacement_discovery_run_id'):
        return {'action':'discover','reason':'Reconcile persisted replacement discovery',
                'count':p['open_slots'],**p}
    if policy.get('no_progress'):
        return {'action': 'stop', 'reason': 'Replacement discovery returned no new eligible candidates', **p}
    if policy.get('discovery_rounds', 1) >= policy.get('max_discovery_rounds', 3):
        return {'action': 'stop', 'reason': 'Bounded discovery round limit reached', **p}
    remaining_candidates = policy.get('max_candidates', p['target'] * 2) - len(row.get('jobs', []))
    if remaining_candidates <= 0:
        return {'action': 'stop', 'reason': 'Bounded candidate limit reached', **p}
    return {'action': 'discover', 'reason': 'Replace blocked candidates or fill discovery shortfall',
            'count': min(p['open_slots'], remaining_candidates), **p}


def exclusions(row, jobs=()):
    ids = set(row.get('exclude_job_ids', []))
    keys = set(row.get('exclude_identity_keys', []))
    for job in [*(i.get('job_snapshot', {}) for i in row.get('jobs', [])), *jobs]:
        if job.get('id'):
            ids.add(job['id'])
        keys.update(job_identity_keys(job))
    return ids, keys


def fresh_candidates(row, candidates, count, additional_jobs=()):
    ids, keys = exclusions(row, additional_jobs)
    accepted = []
    for job in candidates:
        identity = job_identity_keys(job)
        if not job.get('id') or job['id'] in ids or identity & keys:
            continue
        accepted.append(job)
        ids.add(job['id']); keys.update(identity)
        if len(accepted) >= count:
            break
    return accepted
