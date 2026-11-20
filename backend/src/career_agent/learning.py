"""Evidence-linked job feedback and inexpensive local quality evaluations.

Explicit user feedback may become semantic memory. Automated findings remain
review evidence, never invented user preferences or self-deployed instructions.
"""
import hashlib
import re
from .store import ident, now
from .experience import experience_evidence

VERSION = 'job-fit-v3'
LABELS = {'strong_match', 'stretch', 'poor_fit', 'needs_review'}


def feedback_memories(store, scope):
    return [{k: f[k] for k in ('id', 'text', 'source_id', 'excerpt', 'signal') if k in f}
            for f in store.all(scope, 'fact') if f.get('origin') == 'user_feedback' and f.get('active', True)][:12]


def active_feedback(store, scope):
    return [f for f in store.all(scope, 'feedback') if f.get('remember') and f.get('episode_id')]


def preference_episode_allowed(store, scope, episode_id):
    return any(f['episode_id'] == episode_id for f in active_feedback(store, scope))


def assess_fit(job, preferences, feedback=None, memories=()):
    evidence = experience_evidence(job)
    years = max((e['years'] for e in evidence if not e.get('uncertain')), default=None)
    reasons = []
    label = 'needs_review'
    checks = job.get('filter_checks', [])
    conflicts = [c for c in checks if c['status'] == 'conflict' and c.get('importance', 'required') == 'required']
    if job.get('review_status') == 'blocked' or job.get('availability') in ('closed', 'unreadable'):
        label, reasons = 'poor_fit', ['Source is closed, unreadable or held for review.']
    elif conflicts:
        label, reasons = 'poor_fit', ['Conflicts with a required filter: '+', '.join(c['filter'] for c in conflicts)]
    else:
        disliked = [m.get('signal', {}).get('years') for m in memories
                    if m.get('signal', {}).get('reason_code') == 'too_senior' and isinstance(m.get('signal', {}).get('years'), int)]
        if years is not None and disliked and years >= min(disliked):
            label, reasons = 'stretch', [f'Posting asks for {years}+ years; your saved feedback marked requirements of {min(disliked)}+ years as too senior. This is a fit judgment, not an eligibility exclusion.']
        elif years is not None and years >= 4 and set(preferences.get('experience_levels', [])) & {'entry', 'associate'}:
            label, reasons = 'stretch', [f'Posting asks for {years}+ years despite your entry/associate preference.']
        elif any(e.get('uncertain') for e in evidence):
            label, reasons = 'needs_review', ['The experience requirement includes an alternative qualification pathway; verify it before treating the numeric years as mandatory.']
        elif job.get('preference_tradeoffs'):
            label, reasons = 'stretch', ['Preference tradeoffs: '+', '.join(job['preference_tradeoffs'])]
        elif not any(e.get('uncertain') for e in evidence) and not any(c['status'] == 'unknown' and c.get('importance', 'required') == 'required' for c in checks):
            target = set(re.findall(r'\w+', preferences.get('target_roles', '').lower())) - {'and', 'or', 'a'}
            title = set(re.findall(r'\w+', job.get('title', '').lower()))
            alignment = job.get('role_alignment') or {}
            if alignment.get('relationship') == 'adjacent':
                label, reasons = 'stretch', [alignment.get('rationale', 'Related responsibilities with a role tradeoff.')]
            elif alignment.get('relationship') == 'direct' or (target and len(target & title) >= min(2, len(target)) and checks):
                label, reasons = 'strong_match', ['Title aligns with the search and checked requirements have no known gaps. This is not a resume qualification assessment.']
        if feedback and feedback.get('decision') in LABELS:
            label, reasons = feedback['decision'], ['Your assessment'+(': '+feedback['reason'] if feedback.get('reason') else '.')]
    if not reasons: reasons = ['Insufficient evidence to call this a strong match; inspect the requirements and unknowns.']
    return {'label': label, 'reasons': reasons, 'experience_years': years, 'evidence': evidence,
            'version': VERSION, 'origin': 'user_feedback' if feedback and feedback.get('decision') in LABELS and not conflicts and job.get('review_status') != 'blocked' and job.get('availability') not in ('closed','unreadable') else 'local_evaluation',
            'evaluated_at': now(), 'memory_ids': [m['id'] for m in memories]}


def evaluate_job(store, scope, job, preferences=None, *, run_id=None, frozen_feedback=None):
    feedback = store.get(scope, 'feedback', job['id']) if frozen_feedback is None else next((f for f in frozen_feedback.get('feedback_records', []) if f['job_id'] == job['id']), None)
    memories = feedback_memories(store, scope) if frozen_feedback is None else frozen_feedback.get('feedback_memories', [])
    fit = assess_fit(job, preferences or store.preferences(scope), feedback, memories)
    updated = {**job, 'fit': fit}
    store.put(scope, 'job', job['id'], updated)
    digest = hashlib.sha256((str(job.get('posting_evidence', {})) + str(fit['label']) + str(fit['reasons'])).encode()).hexdigest()[:20]
    review_id = 'fit:'+job['id']+':'+digest
    review = {'job_id': job['id'], 'job_title': job.get('title'), 'company': job.get('company'), 'origin': fit['origin'], 'status': 'needs_review' if fit['label'] != 'strong_match' else 'passed',
              'findings': fit['reasons'], 'fit': fit, 'version': VERSION, 'run_id': run_id,
              'proposed_skill': 'Check experience requirements in the description; an Associate title alone does not establish junior suitability.' if fit['label'] == 'stretch' and fit['experience_years'] else None,
              'skill_status': 'proposal_only', 'updated_at': now()}
    store.put(scope, 'learning_review', review_id, review)
    if run_id: store.event(scope, run_id, 'match_evaluation', {'job_id': job['id'], **fit})
    return updated


def save_feedback(store, scope, job_id, body, *, origin='product_ui'):
    job = store.get(scope, 'job', job_id)
    if not job: raise ValueError('Job not found')
    prior = store.get(scope, 'feedback', job_id)
    if prior and prior.get('episode_id'):
        for fact in store.all(scope, 'fact'):
            if fact.get('kind') == 'preference' and fact.get('source_id') == prior['episode_id']:
                store.remove(scope, 'fact', fact['id'])
    fid = ident()
    payload = {**body, 'job_id': job_id, 'episode_id': fid, 'updated_at': now(), 'origin': origin}
    store.put(scope, 'feedback', job_id, payload)
    summary = f"User feedback on {job['title']} at {job['company']}: {body['decision']}. {body.get('reason', '')}"
    store.episode(scope, fid, summary, {'kind': 'user_feedback', **payload})
    memory_id = 'feedback:'+job_id
    if body.get('remember', False):
        evidence = [e for e in experience_evidence(job) if not e.get('uncertain')]
        signal = {'reason_code': body.get('reason_code', 'none')}
        # A negative seniority chip refers to the observed requirement on this
        # posting. It does not invent years of candidate experience.
        if body.get('reason_code') == 'too_senior' and body['decision'] in ('poor_fit', 'dismissed') and evidence:
            signal['years'] = max(e['years'] for e in evidence)
        text = summary
        if 'years' in signal: text += f" Posting requirement: {signal['years']}+ years. User marked this too senior; use as ranking feedback, not a hard filter."
        store.put(scope, 'fact', memory_id, {'kind': 'preference', 'agent': 'candidate', 'text': text,
            'source_id': fid, 'excerpt': body.get('reason') or body['decision'], 'origin': 'user_feedback',
            'signal': signal, 'active': True, 'updated_at': now()})
    else:
        store.remove(scope, 'fact', memory_id)
    store.event(scope, 'feedback:'+fid, 'feedback_recorded', {'job_id': job_id, 'episode_id': fid, 'semantic_memory_id': memory_id if body.get('remember') else None, 'origin': origin})
    evaluate_job(store, scope, job)
    return payload


def replay_saved_jobs(store, scope, job_ids=None):
    jobs = store.all(scope, 'job')
    if job_ids is not None: jobs = [j for j in jobs if j['id'] in job_ids]
    jobs = [j for j in jobs if not j.get('is_fixture')]
    rid = 'fit-replay:'+ident()
    results = [evaluate_job(store, scope, j, run_id=rid) for j in jobs]
    counts = {label: sum(j['fit']['label'] == label for j in results) for label in sorted(LABELS)}
    report = {'id': rid, 'count': len(results), 'counts': counts, 'cost_usd': 0, 'searches': 0,
              'version': VERSION, 'created_at': now(), 'jobs': [{'job_id': j['id'], 'fit': j['fit']} for j in results]}
    store.put(scope, 'fit_replay', rid, report)
    store.event(scope, rid, 'fit_replay_finished', {k:v for k,v in report.items() if k != 'jobs'})
    return report
