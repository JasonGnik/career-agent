"""Address review materials by their content. Only a user-selected version can supply ATS files."""
import hashlib
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from .applications import _original, _write
from .interview_gaps import explicit_must_clauses
from .profile_facts import profile_facts
from .store import now
from .writing_store import list_materials


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def packet_inputs(store, scope, job_id):
    """A correction during generation or after review must invalidate the earlier evidence."""
    inputs = [store.get(scope, 'job', job_id), profile_facts(store, scope), store.get(scope, 'job_answers', job_id)]
    revisions = sorted(m['revision_id'] for m in list_materials(store, scope)
                       if m['kind'] == 'cover_letter_base' and m.get('origin') == 'user')
    if revisions:
        inputs.append(revisions)
    return digest(inputs)


def latest_version(store, scope, job_id):
    row = store.get(scope, 'review_packet_head', job_id)
    return row['draft_version'] if row else None


def read_packet(store, scope, job_id, version=None):
    version = version or latest_version(store, scope, job_id)
    if version is None:
        return None
    row = store.get(scope, 'review_packet', version)
    if not row or row['content'].get('job_id') != job_id or digest(row['content']) != version:
        raise ValueError('Review packet failed its content check')
    return {**row['content'], 'content_hash': version, 'draft_version': version}


def interview_postings(store, scope):
    """Reuse required clauses from the current saved posting or its matching review packet."""
    postings = []
    heads = {head['id']: head['draft_version'] for head in store.all(scope, 'review_packet_head')}
    for job in store.all(scope, 'job'):
        if job.get('review_status') == 'blocked':
            continue
        description = job.get('posting_text') or job.get('description') or ''
        raw = job.get('requirements') or []
        must = []
        for row in raw.splitlines() if isinstance(raw, str) else raw:
            if isinstance(row, str):
                must.append(dict(name=row, quote=row))
            elif isinstance(row, dict) and row.get('quote') and row.get('priority', 'required') == 'required':
                must.append(dict(row))
        if job['id'] in heads:
            packet = read_packet(store, scope, job['id'], heads[job['id']])
            if (packet['job'].get('description') == description and
                    (packet['job'].get('requirements') or []) == (job.get('requirements') or [])):
                resume = packet['resume']
                frozen = (resume.get('gate') or {}).get('criteria') or {}
                mapped = (resume.get('requirement_map') or {}).get('requirements', [])
                required = {r['quote']: r for r in mapped if r['priority'] == 'required'}
                must = frozen.get('must') or [dict(name=q, quote=q) for q in required] or must
                for clause in must:
                    row = required.get(clause['quote'], {})
                    if row.get('state') in ('evidenced', 'undersold'):
                        clause['supporting_fact_ids'] = row['fact_ids']
        if not must:
            must = explicit_must_clauses(description)
        if must:
            postings.append(dict(identity=job.get('identity') or job['id'], title=job.get('title', ''),
                                 company=job.get('company', ''), must=must))
    return postings


def _artifact_path(store, scope, version, filename):
    folder = store.app_path.parent.resolve() / 'packets' / digest(scope) / version
    if folder.resolve() != folder or filename not in ('resume.pdf', 'resume.docx', 'cover-letter.pdf', 'cover-letter.docx'):
        raise ValueError('Invalid packet artifact location')
    return folder / filename


def verified_file(store, scope, packet, filename):
    path = _artifact_path(store, scope, packet['draft_version'], filename)
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 5_000_000:
        raise ValueError('Tailored attachment changed or is missing')
    expected = packet['file_hashes'][filename]
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError('Tailored attachment changed or is missing')
    return {'path': str(path), 'filename': filename, 'sha256': expected}


def editable_applications(db, scope, job_id):
    rows = db.execute("""SELECT a.id, json_extract(a.payload, '$.status') status, attempt.id attempted
        FROM records a LEFT JOIN records attempt ON attempt.scope=a.scope
            AND attempt.kind='submission_attempt' AND attempt.id=a.id
        WHERE a.scope=? AND a.kind='application' AND json_extract(a.payload, '$.job_id')=?""", (scope, job_id))
    result = []
    for row in rows:
        if row['attempted'] or row['status'] not in ('prepared', 'needs_input'):
            raise ValueError('This application is closed or has a submission attempt.')
        result.append(row['id'])
    return result


def save_packet(store, scope, content, rendered, previous, *, feedback=None):
    version = digest(content)
    job_id = content['job_id']
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        head = latest_version(store, scope, job_id)
        if head not in (previous, version) or packet_inputs(store, scope, job_id) != content['input_hash']:
            raise ValueError('Inputs or packet changed during preparation. Build the packet again.')
        stamp = now()
        if feedback is not None:
            if head != previous:
                raise ValueError('Packet changed. Reload the packet before editing.')
            app_ids = editable_applications(db, scope, job_id)
            _write(db, scope, 'packet_feedback', feedback['id'],
                   {**feedback, 'version': version}, stamp)
            if version == previous:
                return {**content, 'content_hash': version, 'draft_version': version}
            # Rebuilding identical historical materials must never revive their prepared form or approval.
            for app_id in app_ids:
                db.execute("""UPDATE records SET payload=json_set(payload, '$.invalidated_at', ?)
                    WHERE scope=? AND id=? AND kind IN ('application_review','application_approval')""",
                           (stamp, scope, app_id))
            db.execute("DELETE FROM records WHERE scope=? AND kind='packet_selection' AND id=?", (scope, job_id))
        # Publish complete, immutable files before making the new version visible in SQLite.
        for name, raw in rendered.items():
            path = _artifact_path(store, scope, version, name)
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if path.exists() or path.is_symlink():
                verified_file(store, scope, {**content, 'draft_version': version}, name)
                continue
            with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
                try:
                    temp.write(raw)
                    temp.flush()
                    os.replace(temp.name, path)
                finally:
                    Path(temp.name).unlink(missing_ok=True)
        _write(db, scope, 'review_packet', version, {'content': content}, stamp)
        _write(db, scope, 'review_packet_head', job_id, {'draft_version': version}, stamp)
    return {**content, 'content_hash': version, 'draft_version': version}


def selected_version(store, scope, job_id):
    selection = store.get(scope, 'packet_selection', job_id)
    version = latest_version(store, scope, job_id)
    if selection and version == selection['draft_version']:
        return version
    return None


def select_packet(db, store, scope, app, packet):
    """Pin the user's material choice within the same SQLite transaction as preparation."""
    job_id = app['job_id']
    if job_id != packet['job_id'] or latest_version(store, scope, job_id) != packet['draft_version']:
        raise ValueError('Packet changed. Review its current version before choosing materials.')
    if app['status'] not in ('prepared', 'needs_input') or store.get(scope, 'submission_attempt', app['id']):
        raise ValueError('Application is closed or already has a submission attempt')
    if not packet['form']:
        raise ValueError('A supported ATS form is required to use packet attachments.')
    if (packet['source_resume_id'] != (app.get('base_resume') or {}).get('source_id')
            or packet['input_hash'] != packet_inputs(store, scope, job_id)):
        raise ValueError('Packet and application inputs differ. Refresh the chosen resume and packet.')
    _write(db, scope, 'packet_selection', job_id, {'draft_version': packet['draft_version']}, now())


def packet_attachments(store, scope, packet, document):
    job_id = packet['job_id']
    if (packet['draft_version'] != selected_version(store, scope, job_id)
            or packet['input_hash'] != packet_inputs(store, scope, job_id)):
        raise ValueError('Selected packet changed. Review the current materials.')
    original = _original(store, document)
    if (not original or document['id'] != packet['source_resume_id']
            or original['sha256'] != packet['source_resume_sha256']):
        raise ValueError('Original resume changed')
    files = {'resume': verified_file(store, scope, packet, 'resume.' + packet['resume_format'])}
    if 'cover-letter.pdf' in packet['file_hashes']:
        files['cover_letter'] = verified_file(store, scope, packet, 'cover-letter.pdf')
    return files
