from playwright.sync_api import Error as PlaywrightError

from .deck_browser import code_inputs
from .deck_intake import private_apply_path
from .receipts import write_receipt
from .store import ident


def reviewed_field(index, field):
    value = field['value']
    label = field['label']
    if field['type'] in ('radio', 'checkbox') and 'checked' in field:
        value = 'Yes' if field['checked'] else 'No'
        if field.get('option_label'):
            label += ' · ' + field['option_label']
    return dict(id=str(index), label=label, approved_value=value, readback_value=field.get('raw_value', value),
                readback_status='verified', source='approved form', needs_review=field.get('needs_review', False),
                sha256=field.get('sha256'))


def save_review_receipt(store, scope, draft, approval, page, status, reason, dispatched_at, cover):
    attempt = ident()
    job = {**draft['job'], 'employer_url': draft['page_url']}
    fields = [reviewed_field(i, field) for i, field in enumerate(draft['fields'])]
    attachments = [dict(role=f['label'], filename=f['approved_value'], sha256=f['sha256'], readback=True)
                   for f in fields if f['sha256']]
    if not draft.get('ats_packet'):
        attachments.append(dict(role='resume', filename=draft['resume_name'], sha256=draft['resume_sha256']))
        if cover:
            attachments.append(dict(role='cover letter', filename=cover['filename'], sha256=cover['sha256']))
    app = store.get(scope, 'application', draft['id'])
    evidence = next((e['evidence'] for e in app.get('events', []) if e.get('run_id') == draft['run_id']
                     and e['status'] == 'submitted'), None)
    result = dict(reason=reason, final_url=page.url, evidence=evidence, dispatched_at=dispatched_at,
                  submit_clicked=dispatched_at is not None, attachment_mode='original')
    shot = None
    try:
        shot = private_apply_path(store, 'submission-receipts', attempt + '.png')
        shot.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(shot), full_page=True, timeout=5000,
                        mask=[code_inputs(page), page.locator('input[type=password],input[autocomplete=one-time-code]')])
        result['screenshot'] = True
    except (ValueError, OSError, PlaywrightError):
        pass
    with store.db() as db:
        write_receipt(db, scope, attempt, draft['id'], job, approval['approved_at'], 'live', fields, attachments,
                      result, status, shot)
