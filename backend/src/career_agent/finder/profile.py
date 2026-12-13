"""Read the same scoped resume evidence for the profile disclosure and the fit judge."""
import json
import re
from collections import Counter

from ..posting_guard import clean_posting
from ..profile_facts import profile_facts
from ..profile_import import EMAIL, PHONE
from ..profile_projection import usable
from ..relevance import qualifications

NO_PROFILE = 'Upload your resume first. The fit judge needs it.'
OTHER_PHONE = re.compile(r'(?<!\w)(?:\+\d(?:[ ().-]*\d){7,14}|\d{10,11})(?!\w)')


def judge_facts(rows, *, include_interview=False):
    contact_keys = {'identity.email', 'identity.phone', 'identity.linkedin_url', 'identity.github_url'}
    contacts = {f['value'] for f in rows if f['key'] in contact_keys and isinstance(f['value'], str) and f['value']}

    def clean(value):
        if isinstance(value, str):
            for contact in contacts:
                value = value.replace(contact, '[redacted]')
            return OTHER_PHONE.sub('[redacted]', PHONE.sub('[redacted]', EMAIL.sub('[redacted]', value)))
        if isinstance(value, list):
            return [clean(item) for item in value]
        if isinstance(value, dict):
            return {clean(k): clean(v) for k, v in value.items()}
        return value

    facts = []
    for fact in qualifications(rows):
        # Bullet keys include a slug of the original text. The ID already identifies the source.
        key = fact['key'].partition('.bullet.')[0] + '.bullet' if '.bullet.' in fact['key'] else fact['key']
        facts.append({**fact, 'key': clean(key), 'value': clean(fact['value']), 'quote': clean(fact['quote'])})
    if include_interview:
        for row in rows:
            if (usable(row) and row['key'].startswith(('stories.', 'skill_evidence.'))
                    and row['source_kind'] in ('interview', 'user_edit') and row['quote']):
                quote, suspicious = clean_posting(clean(row['quote']))
                if quote and not suspicious:
                    facts.append(dict(id=row['id'], key=clean(row['key']), value=quote,
                                      quote=quote, source_kind=row['source_kind']))
    return facts


def profile_summary(store, scope, *, include_interview=False):
    with store.db() as db:
        db.execute('BEGIN')
        rows = profile_facts(store, scope, db=db)
        selection = db.execute("""SELECT payload
            FROM records WHERE scope=? AND kind='settings' AND id='finder_resume'""", (scope,)).fetchone()
    if selection:
        document = json.loads(selection['payload'])
    else:
        # Older uploads have a document fact but no selection record.
        last = next((f for f in reversed(rows) if f['key'].startswith('document.resume.') and usable(f)), {})
        document = {'document_id': last.get('source_ref'), 'name': last.get('value'), 'imported_at': last.get('created_at')}
    if doc_id := document['document_id']:
        rows = [f for f in rows if f['source_kind'] != 'resume' or f['source_ref'] == doc_id]
    return {
        'resume_name': document['name'],
        'imported_at': document['imported_at'],
        'updated_at': max((f['updated_at'] for f in rows), default=None),
        'counts': dict(Counter(f['category'] for f in rows if usable(f))),
        'facts': judge_facts(rows, include_interview=include_interview),
    }
