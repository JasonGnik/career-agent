import hashlib
import json
from pathlib import Path

from .store import now

KIND = 'submission_receipt'


def receipt_fields(card, result):
    observed = {row['id']: row for row in result.get('readback', [])}
    form = card.get('form') or {}
    fields = {f['id']: f for f in form.get('fields', []) if f['type'] != 'hidden'}
    for key in dict.fromkeys([*fields, *observed]):
        field = fields.get(key, {})
        answer = card.get('answers', {}).get(key, {})
        row = observed.get(key, {})
        yield dict(id=key, label=row.get('label') or field.get('label') or field.get('name') or key,
                   step=row.get('step'), approved_value=row.get('approved_value', answer.get('value')),
                   source=row.get('source', answer.get('source')), needs_review=row.get('needs_review', answer.get('needs_review')),
                   readback_value=row.get('value'), readback_status=row.get('status'),
                   sha256=row.get('sha256'), approved_sha256=row.get('approved_sha256'))


def save_receipt(db, scope, card, result, status, shot):
    job = card['job']
    attempt = card['apply_run_id']
    fields = list(receipt_fields(card, result))
    attachments = [dict(role=role, filename=Path(path).name, sha256=card['hashes'][role])
                   for role, path in card.get('files', {}).items()]
    for field in fields:
        if field['sha256']:
            value = field['readback_value']
            attachments.append(dict(role=field['label'], filename=value[0] if isinstance(value, list) and value else value,
                                    sha256=field['sha256'], readback=True))
    write_receipt(db, scope, attempt, f"finder-{card['finder_id']}", job, card.get('accepted_at'),
                  'live' if card.get('authorized_submit') else 'dry_run', fields, attachments, result, status, shot)


def write_receipt(db, scope, attempt, application_id, job, approved_at, mode, fields, attachments, result, status, shot):
    evidence = result.get('evidence') or {}
    finished = now()
    screenshot = None
    if result.get('screenshot') and shot:
        try:
            with shot.open('rb') as file:
                screenshot = dict(sha256=hashlib.file_digest(file, 'sha256').hexdigest())
        except OSError:
            result['screenshot'] = None
    receipt = dict(application_id=application_id, company=job['company'], role=job['title'],
                   mode=mode,
                   posting_url=job.get('url') or job.get('employer_url'), apply_url=job.get('employer_url'),
                   final_url=result.get('final_url') or evidence.get('url'),
                   approved_at=approved_at, dispatched_at=result.get('dispatched_at'),
                   finished_at=finished, final_status=status, reason=result.get('reason'),
                   submit_clicked=result.get('submit_clicked'), evidence=evidence, fields=fields,
                   attachments=attachments, attachment_mode=result.get('attachment_mode'),
                   screenshot=screenshot, flags=[])
    db.execute('INSERT INTO records VALUES (?,?,?,?,?)', (scope, KIND, attempt, json.dumps(receipt), finished))


def receipt_summaries(store, scope):
    with store.db() as db:
        rows = db.execute("""SELECT id, created_at AS finished_at,
            json_extract(payload,'$.application_id') AS application_id,
            json_extract(payload,'$.company') AS company, json_extract(payload,'$.role') AS role,
            json_extract(payload,'$.mode') AS mode, json_extract(payload,'$.final_status') AS final_status,
            json_array_length(payload,'$.flags') AS flag_count
            FROM records WHERE scope=? AND kind=? ORDER BY created_at DESC""", (scope, KIND))
        return [dict(row) for row in rows]
