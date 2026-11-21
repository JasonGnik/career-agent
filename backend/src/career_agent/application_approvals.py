"""Review the exact prepared packet and reserve one submission attempt."""
import hashlib
import json

from pydantic import Field

from .application_judgment import answers_for_job
from .application_materials import cover_letter_artifact, writing_attachments
from .applications import _original, _write, get_application_profile
from .models import StrictModel
from .packet_materials import latest_version, packet_attachments, read_packet, selected_version
from .store import now


class ApproveApplicationRequest(StrictModel):
    job_id: str = Field(min_length=1, max_length=200)
    draft_version: str = Field(min_length=1, max_length=200)


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def current_draft(store, scope, job_id, application_id):
    app = store.get(scope, 'application', application_id)
    draft = store.get(scope, 'application_review', application_id)
    if not app or app.get('job_id') != job_id or app['status'] != 'prepared':
        return None
    if not draft or draft.get('invalidated_at') or draft['job_id'] != job_id or draft['application_version'] != app['version']:
        return None
    run = store.get_run(scope, draft['run_id'])
    if (not run or run['status'] != 'completed' or run.get('report', {}).get('status') != 'ready_for_review'
            or run.get('snapshot', {}).get('application_id') != application_id):
        return None
    job = store.get(scope, 'job', job_id)
    if (not job or job.get('review_status') == 'blocked' or job.get('availability') in ('closed','unavailable')
            or any(job.get(k) != app['job'].get(k) for k in ('url','title','company'))):
        return None
    resume = app['base_resume']
    document = store.get(scope, 'document', resume['source_id']) or {}
    original = _original(store, document)
    if not original or original['sha256'] != draft['resume_sha256']:
        return None
    packet = draft.get('ats_packet')
    # Even a review of the original files predates a packet built later for this job.
    version_seen = draft.get('review_packet_version')
    if latest_version(store, scope, job_id) != version_seen:
        return None
    if (packet or {}).get('packet_version') != selected_version(store, scope, job_id):
        return None
    tailored = None
    materials = None
    cover = None
    if packet and packet.get('packet_version'):
        if packet['packet_version'] != version_seen:
            return None
        try:
            materials = read_packet(store, scope, job_id, version_seen)
            files = packet_attachments(store, scope, materials, document)
            tailored, cover = files['resume'], files.get('cover_letter')
        except ValueError:
            return None
    elif draft.get('writing_run_id'):
        try:
            if packet:
                files = writing_attachments(store, scope, job_id, draft['writing_run_id'], document['id'])
                tailored, cover = files.get('resume'), files.get('cover_letter')
            else:
                cover = cover_letter_artifact(store, scope, job_id, draft['writing_run_id'], document['id'])
        except ValueError:
            return None
    cover_sha256 = cover['sha256'] if cover else None
    if packet and packet['resume_sha256'] != (tailored or original)['sha256']:
        return None
    if cover_sha256 != draft['cover_letter_sha256']:
        return None
    profile = get_application_profile(store, scope)
    answers = answers_for_job(store, scope, job_id)
    # Preserve prior packets when new optional profile keys are still unset.
    profile = {k:v for k,v in profile.items() if k in app['profile'] or v not in (None, '', {})}
    if _hash([profile, answers]) != draft['input_hash']:
        return None
    version = _hash([application_id, job_id, app['version'], original['sha256'],
                     cover_sha256, draft['answers'], draft['fields'], draft['input_hash'],
                     draft['page_url'], draft['attachments'], draft.get('model_assessments', []),
                     draft['run_id'], draft['browser_pid']] + ([packet] if packet else [])
                    + ([version_seen] if version_seen else []))
    resume_text = resume['text']
    if materials:
        from .tailoring_render import resume_paragraphs
        resume_text = '\n'.join(text for text, _ in resume_paragraphs(materials['resume']))
    elif tailored:
        resume_text = store.get_run(scope, draft['writing_run_id'])['writing_report']['resume_text']
    return {**draft, 'job':app['job'], 'draft_version': version,
            **({'packet_letter_text': materials['cover_letter']['text']} if materials else {}),
            'resume_name': tailored['filename'] if tailored else resume['name'], 'resume_text': resume_text}


def save_review(store, scope, app, *, page_url, fields, answers, source_answers, judgments, cover, steps, run_id, browser_pid, ats_packet=None, writing_run_id=None):
    job_id = app['job_id']
    if (store.get(scope, 'application', app['id']) or {}).get('version') != app['version']:
        raise ValueError('Preparation changed while the employer form was open')
    store.put(scope, 'application_review', app['id'], {
        'job_id': job_id, 'application_version': app['version'], 'page_url': page_url,
        'resume_sha256': app['base_resume']['original_file']['sha256'],
        'cover_letter_sha256': cover['sha256'] if cover else None,
        'writing_run_id': writing_run_id or (cover.get('writing_run_id') if cover else None),
        'review_packet_version': latest_version(store, scope, job_id),
        **({'ats_packet': ats_packet} if ats_packet else {}),
        'fields': fields, 'answers': answers, 'steps': steps, 'run_id': run_id, 'browser_pid': browser_pid,
        'model_assessments': [j for j in judgments.values() if j.get('source_type') == 'model_judgment'],
        'input_hash': _hash([app['profile'], source_answers]),
        'attachments': [step['label'] for step in steps if step['action'] in
                        ('upload_resume', 'reuse_resume', 'upload_cover_letter', 'reuse_cover_letter')],
    })


def approve_application(store, scope, job_id, application_id, draft_version, approved_by):
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        draft = current_draft(store, scope, job_id, application_id)
        if not draft or draft['draft_version'] != draft_version:
            raise ValueError('Draft changed or is not ready for review')
        if store.get(scope, 'submission_attempt', application_id):
            raise ValueError('This application already has a submission attempt')
        if approval_for(store, scope, draft):
            return
        record = {'job_id': job_id, 'application_id': application_id, 'draft_version': draft_version,
                  'approved_at': now(), 'approved_by': approved_by}
        _write(db, scope, 'application_approval', application_id, record, record['approved_at'])


def approval_for(store, scope, draft):
    if not draft:
        return None
    record = store.get(scope, 'application_approval', draft['id'])
    if (record and not record.get('invalidated_at') and record.get('approved_at') and record.get('approved_by')
            and record.get('application_id') == draft['id'] and record.get('job_id') == draft['job_id']
            and record.get('draft_version') == draft['draft_version']):
        return record


def claim_approved_attempt(store, scope, job_id, application_id, draft_version):
    """Reserve the sole dispatch for this draft, atomically with the final approval check."""
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        draft = current_draft(store, scope, job_id, application_id)
        if not draft or draft['draft_version'] != draft_version or not approval_for(store, scope, draft):
            return False
        if store.get(scope, 'submission_attempt', application_id):
            return False
        stamp = now()
        _write(db, scope, 'submission_attempt', application_id, {
            'run_id': draft['run_id'], 'status': 'claimed', 'phase': 'claimed',
            'claimed_at': stamp, 'application_url': draft['page_url'], 'draft_version': draft_version,
        }, stamp)
    return True


def review_queue(store, scope):
    from .relevance import QUEUE_TIERS, queue_rank
    queue = []
    for review in store.all(scope, 'application_review'):
        app_id, job_id = review['id'], review['job_id']
        job = store.get(scope, 'job', job_id) or {}
        if job.get('fit_tier') not in QUEUE_TIERS:
            continue
        draft = current_draft(store, scope, job_id, app_id)
        if not draft or store.get(scope, 'submission_attempt', app_id):
            continue
        writing = store.get_run(scope, draft['writing_run_id']) if draft['writing_run_id'] else {}
        item = {k: draft[k] for k in ('job_id', 'draft_version', 'page_url', 'fields',
                      'resume_name', 'resume_text', 'attachments')} | {
            'application_id': app_id, 'job': draft['job'],
            **({'packet_version': draft['ats_packet']['packet_version']} if draft.get('ats_packet', {}).get('packet_version') else {}),
            'model_assessments': draft.get('model_assessments', []),
            'cover_letter_text': draft.get('packet_letter_text') or writing.get('writing_report', {}).get('cover_letter_text'),
            'approval_pending': bool(approval_for(store, scope, draft)),
        }
        queue.append((queue_rank(job), item))
    return [item for _, item in sorted(queue, key=lambda row: row[0])]
