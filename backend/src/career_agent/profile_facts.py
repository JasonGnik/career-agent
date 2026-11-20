"""Scoped, append-only observations. Corrections change status and retain original quotes."""
import hashlib
import json
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

from .applications import ApplicationProfile, _write
from .profile_projection import (CandidateProfile, application_evidence, country_name, flatten_application, project_application,
                                 project_candidate, usable)
from .store import ident, now


def _rows(db, scope):
    rows = db.execute('SELECT * FROM profile_facts WHERE scope=? ORDER BY created_at, rowid', (scope,))
    return [{**dict(row), 'value': json.loads(row['value'])} for row in rows]


def profile_facts(store, scope):
    with store.db() as db:
        return _rows(db, scope)


def candidate_profile(store, scope) -> CandidateProfile:
    return project_candidate(profile_facts(store, scope))


def _insert(db, scope, fact, stamp):
    row = {'id': ident(), 'scope': scope, 'status': 'active', **fact,
           'created_at': stamp, 'updated_at': stamp}
    db.execute('''INSERT INTO profile_facts
        (id, scope, category, key, value, source_kind, source_ref, quote, confidence,
         status, created_at, updated_at) VALUES
        (:id,:scope,:category,:key,:value,:source_kind,:source_ref,:quote,:confidence,
         :status,:created_at,:updated_at)''', {**row, 'value': json.dumps(row['value'])})
    return row


def _replace(db, scope, fact, stamp):
    db.execute("""UPDATE profile_facts SET status='superseded', updated_at=?
                  WHERE scope=? AND key=? AND status!='superseded'""", (stamp, scope, fact['key']))
    return _insert(db, scope, fact, stamp)


def _manual_fact(key, value):
    return {'key': key, 'category': key.split('.')[0], 'value': value,
            'source_kind': 'user_edit', 'source_ref': 'application_profile/current',
            'quote': value if isinstance(value, str) else json.dumps(value, ensure_ascii=False),
            'status': 'active' if value is not None else 'declined', 'confidence': 1.0}


def _legacy_extractions(db, scope, saved):
    """PR2 logged which contact fields came from a resume, but users could later edit them."""
    from .profile_import import parse_document

    rows = db.execute("""SELECT e.payload extraction, d.id, d.payload document FROM records e
        JOIN records d ON d.scope=e.scope AND d.kind='document' AND d.id=e.id
        WHERE e.scope=? AND e.kind='profile_extraction'""", (scope,))
    found = {}
    for row in rows:
        document = json.loads(row['document'])
        fields = json.loads(row['extraction']).get('fields', [])
        try:
            _, facts = parse_document(document['text'].encode(), 'legacy.txt', 'resume', row['id'])
        except (ValueError, KeyError):
            continue
        for fact in facts:
            field = fact['key'].removeprefix('identity.')
            if field not in fields or saved.get(fact['key']) != fact['value']:
                continue
            # PR2 keeps its original extracted text. Anchor the citation to that representation.
            if fact['quote'] not in document['text']:
                pattern = r'\s+'.join(re.escape(word) for word in fact['quote'].split())
                match = re.search(pattern, document['text'])
                if not match:
                    continue
                fact = {**fact, 'quote': match.group()}
            found[fact['key']] = fact
    return found


def _legal_scope(key):
    field, _, country = key.removeprefix('application.').partition('.')
    if field in ('work_authorization', 'visa_sponsorship') and country:
        return field, country_name(country).casefold()
    return None


def _flag_country_aliases(db, scope, stamp):
    groups = {}
    for fact in _rows(db, scope):
        region = _legal_scope(fact['key'])
        if region and fact['status'] in ('active', 'conflict') and fact['value'] is not None:
            groups.setdefault(region, []).append(fact)
    for group in groups.values():
        if len({f['value'] for f in group}) > 1:
            db.executemany("UPDATE profile_facts SET status='conflict', updated_at=? WHERE id=?",
                           [(stamp, f['id']) for f in group])


def migrate_application_profiles(db):
    """Carry existing PR2 profile values forward with the saved record as their source."""
    db.execute('BEGIN IMMEDIATE')
    rows = db.execute("""SELECT * FROM records r WHERE kind='application_profile' AND id='current'
        AND NOT EXISTS (SELECT 1 FROM profile_facts f WHERE f.scope=r.scope)""").fetchall()
    for row in rows:
        saved = flatten_application(json.loads(row['payload']))
        from_resume = _legacy_extractions(db, row['scope'], saved)
        for key, value in saved.items():
            _insert(db, row['scope'], from_resume.get(key) or _manual_fact(key, value), row['created_at'])
        _flag_country_aliases(db, row['scope'], row['created_at'])


def save_compatibility_profile(store, scope, profile, *, supplied_only=False):
    """A form round trip must not relabel untouched imported facts as user edits."""
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        saved = db.execute("SELECT payload FROM records WHERE scope=? AND kind='application_profile' "
                           "AND id='current'", (scope,)).fetchone()
        prior = json.loads(saved['payload']) if saved else {}
        facts = _rows(db, scope)
        projected = project_application(facts)
        before = flatten_application(projected)
        if supplied_only:
            # A journey can echo stale contact fields while updating its answers dictionary.
            changes = {k: v for k, v in profile.items()
                       if k in ApplicationProfile.model_fields and v != prior.get(k)}
            after = flatten_application(ApplicationProfile.model_validate({**projected, **changes}).model_dump())
        else:
            after = flatten_application(profile)
        stamp = now()
        changes = {key: _manual_fact(key, after.get(key)) for key in before.keys() | after.keys()
                   if before.get(key) != after.get(key)}
        # Process aggregate location first, then separately supplied component corrections.
        if location := changes.pop('identity.location', None):
            _update_location_components(db, scope, facts, location, stamp)
            _replace(db, scope, location, stamp)
        for key, fact in changes.items():
            if not location:
                _update_location_components(db, scope, facts, fact, stamp)
            _replace(db, scope, fact, stamp)
        _flag_country_aliases(db, scope, stamp)
        result = project_application(_rows(db, scope))
        _write(db, scope, 'application_profile', 'current', {**prior, **profile, **result}, stamp)
    return result


def _comparable(key, value):
    """Ignore display-only differences. Never case-fold URL paths or change date precision."""
    if not isinstance(value, str):
        return value
    if key == 'identity.phone':
        return re.sub(r'[^0-9+]', '', value)
    if key.startswith('experience.') and key.endswith(('.start', '.end')):
        match = re.fullmatch(r'([A-Za-z]{3,9})\.? (\d{4})', value)
        if match:
            return match[1][:3].casefold(), match[2]
        if value.casefold() in ('present', 'current'):
            return 'present'
    if key.startswith(('skills.', 'languages.', 'certifications.')) or key.endswith(
            ('.company', '.title', '.city', '.state', '.location', '.country', '.school')):
        return ' '.join(value.casefold().split())
    return value


def _merge_observation(db, scope, fact, stamp):
    # A disagreement between uploads withholds the field. A saved user decision
    # remains available and the new competing observation stays visible for review.
    db.execute("""UPDATE profile_facts SET status='superseded', updated_at=?
                  WHERE scope=? AND key=? AND status='active' AND confidence < 0.8""",
               (stamp, scope, fact['key']))
    peers = db.execute("""SELECT value, source_kind, status FROM profile_facts
        WHERE scope=? AND key=? AND status!='superseded'""", (scope, fact['key'])).fetchall()
    key = fact['key']
    incoming = _comparable(key, fact['value'])
    different = [p for p in peers if _comparable(key, json.loads(p['value'])) != incoming]
    if different:
        chosen = [p for p in peers if p['source_kind'] in ('user_edit', 'interview')
                  and p['status'] in ('active', 'declined')]
        if chosen:
            if not any(_comparable(key, json.loads(p['value'])) == incoming for p in chosen):
                fact = {**fact, 'status': 'conflict'}
        else:
            db.execute("""UPDATE profile_facts SET status='conflict', updated_at=?
                WHERE scope=? AND key=? AND status='active'""", (stamp, scope, fact['key']))
            fact = {**fact, 'status': 'conflict'}
    elif any(p['status'] == 'conflict' for p in peers):
        fact = {**fact, 'status': 'conflict'}
    return _insert(db, scope, fact, stamp)


MEDIA_TYPES = {'.pdf': 'application/pdf', '.txt': 'text/plain', '.md': 'text/markdown',
               '.markdown': 'text/markdown',
               '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'}


def _refresh_import_whitespace(db, scope, kind, doc_id, source_kind, saved, text):
    from .profile_import import normalize_document_text

    # Reimports reuse their original facts, including IDs referenced by corrections and packets.
    if saved['text'] == text or normalize_document_text(saved['text']) != text:
        return
    stamp = now()
    _write(db, scope, kind, doc_id, {**saved, 'text': text}, stamp)
    rows = db.execute("""SELECT id, value, quote FROM profile_facts
        WHERE scope=? AND source_kind=? AND source_ref=? AND category!='document'""",
        (scope, source_kind, doc_id)).fetchall()
    for row in rows:
        original = json.loads(row['value'])
        value = normalize_document_text(original)
        quote = normalize_document_text(row['quote'])
        if value != original or quote != row['quote']:
            db.execute('UPDATE profile_facts SET value=?, quote=?, updated_at=? WHERE id=?',
                       (json.dumps(value), quote, stamp, row['id']))


def import_document(store, scope, data, filename, source_kind):
    """Commit the local source and all its facts together. An upload retry reuses both."""
    from .profile_import import parse_document

    filename = Path(filename.replace('\\', '/')).name
    suffix = Path(filename).suffix.lower()
    if not filename or len(filename) > 255 or suffix not in MEDIA_TYPES:
        raise ValueError('Unsupported profile document name or type')
    if source_kind not in ('resume', 'linkedin') or (source_kind == 'linkedin' and suffix != '.pdf'):
        raise ValueError('LinkedIn exports must be PDF files')
    if len(data) > 5_000_000:
        raise ValueError('Maximum upload size is 5 MB')
    digest = hashlib.sha256(data).hexdigest()
    binding = json.dumps([scope, source_kind, filename, digest]).encode()
    doc_id = hashlib.sha256(binding).hexdigest()
    text, facts = parse_document(data, filename, source_kind, doc_id)
    if any(not f['quote'] or f['quote'] not in text for f in facts):
        raise ValueError('Extracted fact has no exact quote in the source')
    kind = 'document' if source_kind == 'resume' else 'profile_document'
    folder = store.app_path.parent / 'uploads'
    folder.mkdir(mode=0o700, exist_ok=True)
    original = folder / (doc_id + suffix)
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        exists = db.execute('SELECT payload FROM records WHERE scope=? AND kind=? AND id=?',
                            (scope, kind, doc_id)).fetchone()
        added = []
        if exists:
            _refresh_import_whitespace(db, scope, kind, doc_id, source_kind, json.loads(exists['payload']), text)
        else:
            stamp = now()
            before = project_application(_rows(db, scope))
            _write(db, scope, kind, doc_id, {'name': filename, 'text': text, 'untrusted': True,
                   'source_kind': source_kind, 'original_file': {'storage_key': original.name,
                   'sha256': digest, 'size': len(data), 'media_type': MEDIA_TYPES[suffix]}}, stamp)
            for fact in facts:
                _merge_observation(db, scope, fact, stamp)
            # The original filename is attachment evidence, distinct from claims in the body.
            _insert(db, scope, dict(category='document', key=f'document.{source_kind}.{doc_id}',
                    value=filename, source_kind=source_kind, source_ref=doc_id,
                    quote=filename, confidence=1.0), stamp)
            after = project_application(_rows(db, scope))
            added = [key for key in after if not before[key] and after[key]]
        if original.is_symlink():
            raise ValueError('Invalid upload destination')
        if exists and original.exists() and hashlib.sha256(original.read_bytes()).hexdigest() != digest:
            raise ValueError('Stored original differs from the uploaded document')
        if not exists or not original.exists():
            # Publish complete bytes under the writer lock. If SQLite rolls back, a retry can
            # safely replace the orphan, whose name is bound to this scope, filename and digest.
            with NamedTemporaryFile(dir=folder, delete=False) as staged:
                try:
                    staged.write(data)
                    staged.flush()
                    os.fsync(staged.fileno())
                    os.replace(staged.name, original)
                finally:
                    Path(staged.name).unlink(missing_ok=True)
    return {'id': doc_id, 'characters': len(text), 'autofilled_fields': added}


def record_answer(store, scope, question_id, answer, *, countries=()):
    from .career_interview import answer_question

    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        facts = _rows(db, scope)
        # A lost HTTP response can be retried without inventing another attestation.
        retry = next((f for f in facts if f['source_kind'] == 'interview' and f['source_ref'] == question_id
                      and f['status'] in ('active', 'declined') and f['quote'] == answer), None)
        if retry:
            return retry
        fact = answer_question(facts, question_id, answer, countries=countries)
        row = _replace(db, scope, fact, now())
        project_application(_rows(db, scope))  # Validate before committing a new answer.
        return row


def _update_location_components(db, scope, facts, replacement, stamp):
    """A city parsed out of an old address must not leak into the next employer draft."""
    from .profile_import import location_parts

    key = replacement['key']
    parts = {'identity.city', 'identity.state', 'identity.country'}
    if key != 'identity.location' and key not in parts:
        return
    related = parts if key == 'identity.location' else {'identity.location'}
    origins = {(f['source_ref'], f['quote']) for f in facts
               if f['key'] == key and f['status'] != 'superseded'}
    for fact in facts:
        if (fact['key'] in related and fact['status'] != 'superseded'
                and (fact['source_ref'], fact['quote']) in origins):
            db.execute("UPDATE profile_facts SET status='superseded', updated_at=? WHERE id=?", (stamp, fact['id']))
    if key == 'identity.location' and isinstance(replacement['value'], str):
        for part, value in location_parts(replacement['value']).items():
            _merge_observation(db, scope, {**replacement, 'key': 'identity.' + part, 'value': value}, stamp)


def edit_fact(store, scope, fact_id, answer=None):
    from .career_interview import parsed_edit

    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        facts = _rows(db, scope)
        original = next((f for f in facts if f['id'] == fact_id), None)
        if not original:
            raise KeyError('Fact not found')
        if original['status'] == 'superseded':
            raise ValueError('This fact has changed. Reload its current version.')
        if original['category'] == 'document':
            raise ValueError('Attachment metadata comes from the uploaded file.')
        key = original['key']
        if answer is None:
            # Removing a fact is not consent to disclose an EEO decline to an employer.
            replacement = {**_manual_fact(key, None), 'quote': 'Removed from profile'}
        else:
            if not answer.strip() or len(answer) > 4000:
                raise ValueError('Enter a correction of 1–4000 characters')
            replacement = parsed_edit(facts, key, answer)
            if replacement is None:
                replacement = {**_manual_fact(key, answer.strip()), 'quote': answer}
        replacement.update(source_kind='user_edit', source_ref=fact_id)
        stamp = now()
        if region := _legal_scope(key):
            for f in facts:
                if _legal_scope(f['key']) == region and f['key'] != key and f['status'] != 'superseded':
                    db.execute("UPDATE profile_facts SET status='superseded', updated_at=? WHERE id=?", (stamp, f['id']))
        _update_location_components(db, scope, facts, replacement, stamp)
        row = _replace(db, scope, replacement, stamp)
        profile = project_application(_rows(db, scope))
        if key.startswith('application.answers.'):
            # PR2's job-specific answer merger also reads the compatibility record.
            old = db.execute("SELECT payload FROM records WHERE scope=? AND kind='application_profile' "
                             "AND id='current'", (scope,)).fetchone()
            legacy = json.loads(old['payload']) if old else {}
            _write(db, scope, 'application_profile', 'current', {**legacy, 'answers': profile['answers']}, now())
        return row


def truthfulness_lookup(store, scope, claim, *, facts=None):
    """Exact active key or whole value, optionally using an already-read scoped snapshot."""
    query = claim.strip()
    facts = (profile_facts(store, scope) if facts is None else
             [f for f in facts if f['scope'] == scope])
    matched = [f for f in facts if usable(f) and
               (f['key'] == query or (isinstance(f['value'], str) and f['value'].strip() == query))]
    if matched:
        return matched
    evidence = application_evidence(facts)
    if query in ('application.current_company', 'application.current_title', 'application.recent_company'):
        return evidence.get(query.removeprefix('application.'))
    if evidence.get('first_name') and evidence.get('last_name'):
        first, last = evidence['first_name'], evidence['last_name']
        if query in ('identity.full_name', first[0]['value'] + ' ' + last[0]['value']):
            return first + last
    return None
