"""Resolve the exact job-scoped writer artifact; never let the model pick a path."""
import hashlib
from pathlib import Path


def cover_letter_artifact(store, scope, job_id, writing_run_id, resume_id):
    run=next((r for r in store.runs(scope) if r['id']==writing_run_id),None)
    if not run or run.get('status')!='completed' or run.get('agent')!='writing':
        raise ValueError('Completed writing run required')
    report=run.get('writing_report') or {}
    manifest=report.get('artifacts') or {}
    if manifest.get('job_id')!=job_id or (run.get('job') or {}).get('id')!=job_id:
        raise ValueError('Cover letter belongs to another job')
    if manifest.get('source_resume')!='document:'+resume_id or not report.get('no_resume_changes'):
        raise ValueError('Cover letter was not prepared against the current original resume')
    item=(manifest.get('documents') or {}).get('cover_letter') or {}
    path=Path(item.get('path',''))
    root=(store.app_path.parent/'materials').resolve()
    if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(root):
        raise ValueError('Cover letter artifact path is invalid')
    raw=path.read_bytes()
    if len(raw)>5_000_000 or not raw.startswith(b'%PDF-') or hashlib.sha256(raw).hexdigest()!=item.get('sha256'):
        raise ValueError('Cover letter PDF failed integrity verification')
    return {'path':str(path),'filename':path.name,'sha256':item['sha256'],'size':len(raw),'writing_run_id':writing_run_id}
