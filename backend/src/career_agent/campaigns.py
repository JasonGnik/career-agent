"""Persistent discovery-to-draft routing. No LLM coordinator and no external actions.

The single worker advances this graph. Stage enqueue operations have stable identity,
so a crash between queueing and checkpointing can safely repeat the advance.
"""
import hashlib
import json
from .letter_policy import get_policy
from .store import ident, now
from .relevance import queue_candidates
from .models import StrictModel
from pydantic import Field
from typing import Literal


class CampaignRequest(StrictModel):
    source: Literal['web', 'greenhouse'] = 'web'
    max_results: int = Field(default=5, ge=1, le=20)
    cover_letter: bool = True
    company_research: bool = False
    recruiter_research: bool = False


def create_campaign(store, scope, request):
    from .writing_store import material_sources_snapshot
    if get_policy(store, scope).mode != 'legacy':
        request = {**request, 'cover_letter': False}
    preferences = store.discovery_snapshot(scope)
    sources = material_sources_snapshot(store, scope)
    documents = sources['documents']
    if not documents and not any(m['kind'] == 'resume_variant' for m in sources['materials']):
        raise ValueError('Upload a resume before preparing application materials')
    fingerprint = hashlib.sha256(json.dumps({'request': request, 'preferences': preferences}, sort_keys=True).encode()).hexdigest()
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        rows = db.execute("SELECT id,payload FROM records WHERE scope=? AND kind='campaign'", (scope,)).fetchall()
        for row in rows:
            c = json.loads(row['payload'])
            if c.get('fingerprint') == fingerprint and c['status'] in ('queued', 'discovering', 'preparing'):
                return {'id': row['id'], **c}
        campaign_id, run_id = ident(), ident()
        payload = {'mode': 'anthropic', **request, 'snapshot': preferences,
                   'result_type': 'discovery', 'agent': 'opportunity', 'campaign_id': campaign_id,
                   'harness_version': 'opportunity-v0.12', 'summary': 'Waiting for discovery', 'assessments': []}
        # Campaign owns a discovery run; never silently attaches an unrelated active run.
        if db.execute("SELECT 1 FROM runs WHERE scope=? AND status IN ('queued','running') AND COALESCE(json_extract(payload,'$.agent'),'opportunity')='opportunity'", (scope,)).fetchone():
            raise ValueError('A discovery run is already queued or running')
        db.execute('INSERT INTO runs VALUES (?,?,?,?,?)', (run_id, scope, 'queued', json.dumps(payload), now()))
        campaign = {**request, 'status': 'queued', 'fingerprint': fingerprint,
                    'discovery_run_id': run_id, 'jobs': [], 'preferences': preferences['preferences'],
                    'created_at': now(), 'updated_at': now(), 'stop_reason': None,
                    'materials_snapshot': sources}
        db.execute('INSERT INTO records VALUES (?,?,?,?,?)', (scope, 'campaign', campaign_id, json.dumps(campaign), now()))
        return {'id': campaign_id, **campaign}


def _run(store, scope, run_id):
    with store.db() as db:
        row = db.execute('SELECT * FROM runs WHERE scope=? AND id=?', (scope, run_id)).fetchone()
    return {**dict(row), **json.loads(row['payload'])} if row else None


def campaign_view(store, scope, campaign):
    result = {k: v for k, v in campaign.items() if k not in ('candidate_documents', 'materials_snapshot')}
    run_ids = {campaign['discovery_run_id']}
    for job in campaign['jobs']:
        run_ids.update(job[k] for k in ('writing_run_id', 'company_run_id', 'recruiter_run_id') if job.get(k))
        run_ids.update(job.get('prior_writing_run_ids', []))
    owned = [rid for rid in run_ids if rid == campaign['discovery_run_id'] or (_run(store, scope, rid) or {}).get('campaign_id') == campaign['id']]
    # Research runs created for this discovery carry its parent ID.
    owned += [rid for rid in run_ids if rid not in owned and (_run(store, scope, rid) or {}).get('parent_run_id') == campaign['discovery_run_id']]
    costs = [store.run_cost(scope, rid) for rid in owned]
    result['cost'] = {'estimated_usd': sum(c['estimated_usd'] for c in costs),
                      'reserved_usd': sum(c['reserved_usd'] for c in costs)}
    result['reused_runs'] = len(run_ids) - len(owned)
    return result


def advance_campaigns(store, scope='local-candidate'):
    from .writing_store import enqueue_writing
    for campaign in store.all(scope, 'campaign'):
        if campaign['status'] not in ('queued', 'discovering', 'preparing'):
            continue
        discovery = _run(store, scope, campaign['discovery_run_id'])
        if not discovery:
            continue
        if discovery['status'] in ('queued', 'running'):
            campaign['status'] = 'discovering'
        else:
            campaign['status'] = 'preparing'
            known = {j['job_id'] for j in campaign['jobs']} | set(campaign.get('assessed_ids', []))
            candidates = []
            for job in discovery.get('jobs', []):
                if job['id'] not in known:
                    job = dict(job)
                    current = store.get(scope, 'job', job['id']) or {}
                    # Review annotations may arrive after discovery; carry them
                    # without replacing its frozen posting evidence.
                    for field in ('review_notes', 'review_status', 'review_reason'):
                        if field in current:
                            job[field] = current[field]
                    page = discovery.get('discovery_checkpoint', {}).get('pages', {}).get(job['id'], {})
                    if not job.get('posting_text') and page.get('read_status') == 'page_checked' and page.get('content'):
                        job['posting_text'] = page['content']
                        job['posting_evidence'] = {'source_id': job['id'], 'url': page.get('url'),
                            'observed_at': page.get('observed_at') or page.get('fetched_at'),
                            'content_hash': hashlib.sha256(page['content'].encode()).hexdigest()}
                        store.event(scope, discovery['id'], 'writing_handoff_evidence', {'source_id': job['id'], 'content_hash': job['posting_evidence']['content_hash']})
                    candidates.append(job)
                    known.add(job['id'])
            if candidates:
                try:
                    eligible = queue_candidates(store, scope, discovery['id'], candidates,
                                                prefs=campaign['preferences'], queue_id=campaign['id'])
                except Exception as exc:
                    # Repeated worker ticks must not retry uncertain paid calls.
                    campaign.update(status='partial', stop_reason=f'Relevance assessment stopped ({type(exc).__name__})',
                                    updated_at=now())
                    store.put(scope, 'campaign', campaign['id'], campaign)
                    continue
                campaign['jobs'].extend({'job_id': j['id'], 'title': j['title'], 'company': j['company'],
                                         'status': 'pending', 'job_snapshot': j} for j in eligible)
                campaign['assessed_ids'] = sorted(known)
            for item in campaign['jobs']:
                try:
                    job = item['job_snapshot']
                    stages = [a for a in ('company', 'recruiter') if campaign.get(a + '_research')]
                    if stages and not all(item.get(a + '_run_id') for a in stages):
                        ids = store.enqueue_research(scope, job, stages, parent_run_id=discovery['id'])
                        item.update({a + '_run_id': rid for a, rid in ids.items()})
                    research = [_run(store, scope, item[a + '_run_id']) for a in stages]
                    if any(r and r['status'] in ('queued', 'running') for r in research):
                        item['status'] = 'researching'
                        continue
                    company = next((r.get('report') for r in research if r and r.get('agent') == 'company'), None)
                    item['research_warnings'] = [f"{r['agent']}: {r['status']}" for r in research if r and r['status'] != 'completed']
                    company_run = next((r for r in research if r and r.get('agent') == 'company'), None)
                    if company_run and company_run['status'] != 'completed':
                        item.update(status='needs_attention', reason='Selected company research is incomplete; resume it before writing')
                        continue
                    existing = _run(store, scope, item['writing_run_id']) if item.get('writing_run_id') else None
                    if existing and existing['status'] == 'completed':
                        matching = enqueue_writing(store, scope, job, structured=existing.get('document_format') == 'structured_v2',
                            tailor_resume=(existing['snapshot']['tailor_resume'] if existing.get('document_format') == 'tailored_materials' else None), include_cover_letter=campaign['cover_letter'],
                            company_report=company, source_snapshot=campaign.get('materials_snapshot'), create=False)
                        if matching != item['writing_run_id']:
                            item.setdefault('prior_writing_run_ids', []).append(item.pop('writing_run_id'))
                    if not item.get('writing_run_id'):
                        created = enqueue_writing(store, scope, job, tailor_resume=False, include_cover_letter=campaign['cover_letter'],
                                                  company_report=company, parent_run_id=discovery['id'], campaign_id=campaign['id'],
                                                  source_snapshot=campaign.get('materials_snapshot'))
                        item['writing_run_id'] = created['id'] if isinstance(created, dict) else created
                    writing = _run(store, scope, item['writing_run_id'])
                    item['status'] = {'completed': 'draft_ready', 'queued': 'queued', 'running': 'drafting'}.get(writing['status'], 'needs_attention')
                    report = writing.get('writing_report') or {}
                    item['draft_ready'] = (writing['status'] == 'completed' and report.get('status') == 'draft_ready'
                        and bool(report.get('resume_text', '').strip()) and report.get('review_required') is True
                        and (not campaign['cover_letter'] or bool(report.get('cover_letter_text', '').strip())))
                    if writing['status'] == 'completed' and not item['draft_ready']:
                        item.update(status='needs_attention', reason='Writer completed without the requested reviewable artifacts')
                    if item['draft_ready'] and item['research_warnings']:
                        item['status'] = 'needs_attention'
                    if item.get('reason') != 'Writer completed without the requested reviewable artifacts':
                        item['reason'] = writing.get('summary')
                except ValueError as exc:
                    item.update(status="needs_attention", reason=str(exc))
            if not campaign['jobs']:
                campaign.update(status='partial', stop_reason='No fit or stretch jobs' if campaign.get('assessed_ids')
                                else discovery.get('stop_reason') or discovery['status'])
            elif all(j['status'] in ('draft_ready', 'needs_attention') for j in campaign['jobs']):
                complete = len(campaign['jobs']) >= campaign['max_results'] and all(j['status'] == 'draft_ready' for j in campaign['jobs'])
                campaign.update(status='completed' if complete else 'partial',
                                stop_reason=None if complete else discovery.get('stop_reason') or 'Some drafts need attention')
        campaign['updated_at'] = now()
        store.put(scope, 'campaign', campaign['id'], campaign)


def resume_campaign(store, scope, campaign_id):
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute("SELECT payload FROM records WHERE scope=? AND kind='campaign' AND id=?", (scope, campaign_id)).fetchone()
        if not row:
            raise ValueError('Campaign not found')
        campaign = {'id': campaign_id, **json.loads(row['payload'])}
        if campaign['status'] in ('queued', 'discovering', 'preparing', 'completed'):
            # Resume never overwrites a worker's newer active checkpoint.
            return campaign_view(store, scope, campaign)
        run_ids = {campaign['discovery_run_id']}
        for item in campaign['jobs']:
            run_ids.update(item[k] for k in ('writing_run_id', 'company_run_id', 'recruiter_run_id') if item.get(k))
        for rid in run_ids:
            if db.execute('SELECT 1 FROM charges WHERE run_id=? AND actual IS NULL', (rid,)).fetchone():
                raise ValueError('Resolve uncertain charges before resuming this campaign')
        for rid in run_ids:
            row = db.execute('SELECT status,payload FROM runs WHERE scope=? AND id=?', (scope, rid)).fetchone()
            if row and row['status'] in ('interrupted', 'partial', 'failed'):
                payload = json.loads(row['payload'])
                if payload.get('resume_attempts', 0) >= 2:
                    raise ValueError('Resume limit reached; inspect the trace before starting new work')
                payload['resume_attempts'] = payload.get('resume_attempts', 0) + 1
                db.execute("UPDATE runs SET status='queued',payload=? WHERE id=?", (json.dumps(payload), rid))
        campaign.update(status='preparing', updated_at=now())
        db.execute("UPDATE records SET payload=? WHERE scope=? AND kind='campaign' AND id=?", (json.dumps(campaign), scope, campaign_id))
    return campaign_view(store, scope, campaign)
