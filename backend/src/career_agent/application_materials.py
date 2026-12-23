"""Resolve a job-scoped writer artifact. Never let the model choose an upload path."""
import hashlib
from pathlib import Path


def writing_attachments(store, scope, job_id, writing_run_id, resume_id):
    run = store.get_run(scope, writing_run_id)
    if not run or run.get('status') != 'completed' or run.get('agent') != 'writing':
        raise ValueError('Completed writing run required')
    report = run.get('writing_report') or {}
    manifest = report.get('artifacts') or {}
    if (not manifest and report.get('no_resume_changes') and not report.get('cover_letter_text')
            and (report.get('resume_base') or {}).get('source_id') == 'document:' + resume_id
            and report.get('job_id') == job_id and (run.get('job') or {}).get('id') == job_id):
        return {}
    if (run.get('job') or {}).get('id') != job_id or manifest.get('job_id') != job_id:
        raise ValueError('Writing artifacts belong to another job')
    if manifest.get('source_resume') != 'document:' + resume_id:
        raise ValueError('Writing artifacts belong to another resume')
    files = {}
    root = (store.app_path.parent / 'materials').resolve()
    for role, item in (manifest.get('documents') or {}).items():
        if role not in ('resume', 'cover_letter'):
            continue
        path = Path(item.get('path', ''))
        if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(root) or path.stat().st_size > 5_000_000:
            raise ValueError('Writing artifact path or size is invalid')
        raw = path.read_bytes()
        if not raw.startswith(b'%PDF-') or hashlib.sha256(raw).hexdigest() != item.get('sha256'):
            raise ValueError('Writing PDF failed integrity verification')
        files[role] = {'path': str(path), 'filename': path.name, 'sha256': item['sha256'],
                       'size': len(raw), 'writing_run_id': writing_run_id}
    if not report.get('no_resume_changes') and 'resume' not in files:
        raise ValueError('Tailored resume PDF is missing from the writing run')
    if report.get('cover_letter_text') and 'cover_letter' not in files:
        raise ValueError('Prepared cover letter PDF is missing from the writing run')
    return files


def cover_letter_artifact(store, scope, job_id, writing_run_id, resume_id):
    files = writing_attachments(store, scope, job_id, writing_run_id, resume_id)
    run = store.get_run(scope, writing_run_id)
    if not run['writing_report'].get('no_resume_changes') or 'cover_letter' not in files:
        raise ValueError('Cover letter for the unchanged original resume required')
    return files['cover_letter']


def selected_letter_bytes(store, policy, job):
    from .deck_writing import letter_pdf
    return letter_pdf(policy.render(job)) if policy.mode == 'text' else policy.pdf(store)


def selected_pdf(store, policy, job):
    from .apply_deck import save_pdf
    data = selected_letter_bytes(store, policy, job)
    return {'path': save_pdf(store, data), 'filename': 'cover-letter.pdf',
            'sha256': hashlib.sha256(data).hexdigest(), 'size': len(data)}
