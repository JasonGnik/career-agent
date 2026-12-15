"""Stage the original résumé and its literal, editable observations for one review."""
import hashlib
import json
from pathlib import Path

from . import application_intake
from .applications import _write
from .profile_facts import MEDIA_TYPES, _insert, _merge_observation, save_original
from .profile_import import _slug, offline_facts, read_document
from .profile_model_import import source_span


def _draft(text):
    from .interview_intake import FIELDS, _prefill, _validate

    local = offline_facts(text, 'resume', 'draft')
    answers = _prefill(local, None)
    skills = [f['value'] for f in local if f['category'] == 'skills']
    if skills:
        answers['skills'] = list(dict.fromkeys(skills))[:100]
    valid = {}
    for key, value in answers.items():
        try:
            _validate(key, value, FIELDS.get(key) or application_intake.history_field(key))
            valid[key] = value
        except ValueError:
            continue
    return valid


def import_resume(store, scope, filename, content):
    from .interview_intake import interview

    name = Path(filename.replace('\\', '/')).name
    if len(name) > 255:
        raise ValueError('Use a shorter résumé filename.')
    text = read_document(content, name, 'resume', preserve_layout=True)
    answers = _draft(text)
    digest = hashlib.sha256(content).hexdigest()
    doc_id = hashlib.sha256(json.dumps([scope, 'resume', digest]).encode()).hexdigest()
    suffix = Path(name).suffix.lower()
    original = dict(storage_key=doc_id + suffix, sha256=digest, size=len(content), media_type=MEDIA_TYPES[suffix])
    save_original(store, original, content)
    document = dict(name=name, original_file=original, text=text, source_kind='resume', untrusted=True,
                    extractor_version='text-v1')
    resume = dict(id=doc_id, document=document, values=answers)
    return interview(store, scope, resume=resume)


def reconcile(imported, existing):
    """Protect corrections, including when they invalidate related résumé details."""
    for key in ('city', 'state', 'country', 'location'):
        if key in imported and key in existing and existing[key] and imported[key].casefold() != existing[key].casefold():
            for part in ('location', 'city', 'state', 'country', 'postal_code', 'street_address'):
                imported.pop(part, None)
            break
    for key in existing:
        imported.pop(key, None)


def publish_resume(db, scope, resume, stamp):
    from .interview_intake import APP_KEYS, _answer

    doc_id, document = resume['id'], resume['document']
    name = document['name']
    _write(db, scope, 'settings', 'finder_resume', dict(document_id=doc_id, name=name, imported_at=stamp), stamp)
    if db.execute("SELECT 1 FROM records WHERE scope=? AND kind='document' AND id=?", (scope, doc_id)).fetchone():
        return
    _write(db, scope, 'document', doc_id, document, stamp)
    _insert(db, scope, dict(category='document', key='document.resume.' + doc_id, value=name, quote=name,
                            source_kind='resume', source_ref=doc_id, confidence=1), stamp)
    answers = resume['values']
    evidence = {}
    for key, value in answers.items():
        if key in APP_KEYS or key == 'legal_name' or application_intake.history_field(key):
            for fact in _answer(key, value):
                evidence[fact['key']] = fact['value']
    for skill in answers.get('skills', []):
        evidence['skills.' + _slug(skill)] = skill
    for path, value in evidence.items():
        if isinstance(value, str) and (quote := source_span(document['text'], value.removeprefix('https://'))):
            _merge_observation(db, scope, dict(category=path.split('.')[0], key=path, value=value, quote=quote,
                                               source_kind='resume', source_ref=doc_id, confidence=0.95), stamp)
