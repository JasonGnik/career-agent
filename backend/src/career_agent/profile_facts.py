"""Scoped, append-only observations. Corrections change status and retain original quotes."""
import hashlib
import json
import os
import re
from collections import Counter, defaultdict
from pathlib import Path
from tempfile import NamedTemporaryFile

from .applications import ApplicationProfile, _write
from .memory_maintenance import answer_groups, conflicts, maintenance_status
from .profile_import import BULLET_MARKER, document_skills
from .profile_projection import (CandidateProfile, application_evidence, country_name, flatten_application, project_application,
                                 project_candidate, usable)
from .store import ident, now


def _rows(db, scope):
    rows = db.execute('SELECT * FROM profile_facts WHERE scope=? ORDER BY created_at, rowid', (scope,))
    return [{**dict(row), 'value': json.loads(row['value'])} for row in rows]


def profile_facts(store, scope, *, db=None):
    if db is not None:
        return _rows(db, scope)
    with store.db() as db:
        return _rows(db, scope)


def resume_fact_snapshot(store, scope, resume_id=None):
    """Read the selected extraction and its fact ledger at the same revision."""
    with store.db() as db:
        db.execute('BEGIN')
        rows = _rows(db, scope)
        if resume_id is None:
            resume_id = next((f['source_ref'] for f in rows if f['source_kind'] == 'resume'), None)
        if resume_id is None:
            return rows, [f for f in rows if usable(f)]
        # Only the importer withdraws IDs. User edits and disputed observations
        # remain part of the selected base so the diff can explain what was withheld.
        withdrawn = {r[0] for r in db.execute("""
            SELECT w.value FROM records d, json_each(d.payload, '$.withdrawn_fact_ids') w
            WHERE d.scope=? AND d.kind='document' AND d.id=?""", (scope, resume_id))}
        source = [f for f in rows if f['source_kind'] == 'resume' and f['source_ref'] == resume_id
                  and not (f['status'] == 'superseded' and f['id'] in withdrawn)]
        return rows, source


def candidate_profile(store, scope) -> CandidateProfile:
    facts = profile_facts(store, scope)
    profile = project_candidate(facts)
    for group in answer_groups(facts).values():
        if conflicts(group):
            profile['conflicts'][group[0][1]['key']] = [row['id'] for _, row in group]
    profile['memory_flags'] = maintenance_status(store, scope, facts=facts)['flags']
    return profile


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


def comparable_value(key, value):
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
    incoming = comparable_value(key, fact['value'])
    different = [p for p in peers if comparable_value(key, json.loads(p['value'])) != incoming]
    if different:
        chosen = [p for p in peers if p['source_kind'] in ('user_edit', 'interview')
                  and p['status'] in ('active', 'declined')]
        if chosen:
            if not any(comparable_value(key, json.loads(p['value'])) == incoming for p in chosen):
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


def _quote_identity(fact):
    # First and last names often share a quote. Only match like fields.
    parts = fact['key'].split('.')
    field = parts[2] if parts[0] in ('experience', 'education') else (
        parts[1] if parts[0] in ('identity', 'profile') else parts[0])
    return parts[0], field, ' '.join(fact['quote'].split())


def _bullet_first_line(fact):
    role, bullet, _ = fact['key'].partition('.bullet.')
    if bullet:
        first = ' '.join(fact['quote'].splitlines()[0].split())
        return role, BULLET_MARKER.sub('', first)


def _resolve_import_conflicts(db, scope, keys, stamp):
    by_key = defaultdict(list)
    for row in _rows(db, scope):
        if row['key'] in keys and row['status'] != 'superseded':
            by_key[row['key']].append(row)
    for key, peers in by_key.items():
        observed = [p for p in peers if p['source_kind'] in ('resume', 'linkedin')]
        choices = [p for p in peers if p['source_kind'] in ('user_edit', 'interview')
                   and p['status'] in ('active', 'declined') and
                   (p['confidence'] >= 0.8 or p['status'] == 'declined')]
        values = {comparable_value(key, p['value']) for p in choices or observed}
        for fact in observed:
            agrees = comparable_value(key, fact['value']) in values if choices else len(values) == 1
            status = 'active' if agrees else 'conflict'
            if status != fact['status']:
                db.execute('UPDATE profile_facts SET status=?, updated_at=? WHERE id=?',
                           (status, stamp, fact['id']))


def _reconcile(db, scope, doc_id, kind, facts, saved, stamp, *, truncated, category=None):
    history = [f for f in _rows(db, scope) if f['source_kind'] == kind and f['source_ref'] == doc_id
               and f['category'] != 'document' and (category is None or f['category'] == category)]
    withdrawn = set(saved.get('withdrawn_fact_ids', []))
    by_value, by_quote, by_first_line = defaultdict(list), defaultdict(list), defaultdict(list)
    for old in history:
        by_value[old['key'], ' '.join(old['value'].split())].append(old)
        by_quote[_quote_identity(old)].append(old)
        if first := _bullet_first_line(old):
            by_first_line[first].append(old)

    # Reserve key/value matches before matching changed slugs by citation.
    matched, used = {}, set()
    for i, fact in enumerate(facts):
        matches = by_value[fact['key'], ' '.join(fact['value'].split())]
        old = max((f for f in matches if f['id'] not in used),
                  key=lambda f: (f['status'] != 'superseded', f['quote'] == fact['quote']), default=None)
        if old:
            matched[i] = old
            used.add(old['id'])
    incoming_quotes = Counter(_quote_identity(f) for f in facts)
    incoming_bullets = Counter(_bullet_first_line(f) for f in facts)
    for i, fact in enumerate(facts):
        if i not in matched:
            evidence = _quote_identity(fact)
            candidates = [old for old in by_quote[evidence] if old['id'] not in used]
            same_key = [old for old in candidates if old['key'] == fact['key']]
            # A shared list quote cannot identify a renamed individual skill.
            unique_quote = (fact['category'] != 'skills' and len(by_quote[evidence]) == 1
                            and incoming_quotes[evidence] == 1)
            if same_key or (unique_quote and candidates):
                matched[i] = (same_key or candidates)[0]
                used.add(matched[i]['id'])

    # The offline parser can store just the first line of a wrapped bullet. An
    # extension of that same source line must also honor an earlier edit/removal.
    for i, fact in enumerate(facts):
        first = _bullet_first_line(fact)
        if i in matched or not first or incoming_bullets[first] != 1 or len(by_first_line[first]) != 1:
            continue
        old, = by_first_line[first]
        if old['id'] not in used and ('\n' in old['quote']) != ('\n' in fact['quote']):
            matched[i] = old
            used.add(old['id'])

    for old in history:
        if not truncated and old['id'] not in used and old['status'] != 'superseded':
            db.execute("UPDATE profile_facts SET status='superseded', updated_at=? WHERE id=?", (stamp, old['id']))
            withdrawn.add(old['id'])
    for i, fact in enumerate(facts):
        old = matched.get(i)
        if old is None:
            _merge_observation(db, scope, {**fact, 'source_ref': doc_id, 'source_kind': kind,
                                          'confidence': 0.95}, stamp)
            continue
        # Only restore a superseded row if the extractor itself withdrew it.
        status = 'active' if old['id'] in withdrawn else old['status']
        withdrawn.discard(old['id'])
        if status == 'superseded' and (old['key'] != fact['key']
                                       or old['value'].split() != fact['value'].split()):
            continue  # Preserve the original observation cited by the user's correction.
        if status != old['status'] or any(old[k] != fact[k] for k in ('key', 'value', 'quote')):
            db.execute('UPDATE profile_facts SET key=?, value=?, quote=?, status=?, updated_at=? WHERE id=?',
                       (fact['key'], json.dumps(fact['value']), fact['quote'], status, stamp, old['id']))
    _resolve_import_conflicts(db, scope, {f['key'] for f in facts + history}, stamp)
    return sorted(withdrawn)


def recover_printed_skills(db, scope, doc_id, text):
    """Backfill a saved resume inside the caller's transaction using only its explicit inventory."""
    facts = document_skills(text, 'resume')
    if not facts:
        return
    record = db.execute("SELECT payload FROM records WHERE scope=? AND kind='document' AND id=?",
                        (scope, doc_id)).fetchone()
    saved = json.loads(record[0])
    withdrawn = _reconcile(db, scope, doc_id, 'resume', facts, saved, now(), truncated=True, category='skills')
    if withdrawn != sorted(saved.get('withdrawn_fact_ids', [])):
        db.execute("""UPDATE records SET payload=json_set(payload,'$.withdrawn_fact_ids',json(?))
                      WHERE scope=? AND kind='document' AND id=?""", (json.dumps(withdrawn), scope, doc_id))


def _save_extraction(db, scope, record_kind, doc_id, saved, text, facts, report, stamp):
    # A truncated pass can omit valid fields outside the coverage denominator (e.g. identity).
    withdrawn = _reconcile(db, scope, doc_id, saved['source_kind'], facts, saved, stamp, truncated=report['truncated'])
    _write(db, scope, record_kind, doc_id, {**saved, 'text': text, **report, 'withdrawn_fact_ids': withdrawn}, stamp)


def save_original(store, original_file, data):
    digest = original_file['sha256']
    folder = store.app_path.parent / 'uploads'
    folder.mkdir(mode=0o700, exist_ok=True)
    storage_key = original_file['storage_key']
    if not storage_key or Path(storage_key).name != storage_key:
        raise ValueError('Invalid upload destination')
    original = folder / storage_key
    if original.is_symlink():
        raise ValueError('Invalid upload destination')
    if original.exists() and hashlib.sha256(original.read_bytes()).hexdigest() != digest:
        raise ValueError('Stored original differs from the uploaded document')
    if not original.exists():
        with NamedTemporaryFile(dir=folder, delete=False) as staged:
            try:
                staged.write(data)
                staged.flush()
                os.fsync(staged.fileno())
                os.replace(staged.name, original)
            finally:
                Path(staged.name).unlink(missing_ok=True)


def import_document(store, scope, data, filename, source_kind):
    """Re-extract each upload. Reconcile against the latest rows under one writer lock."""
    from .profile_import import read_document
    from .profile_model_import import extract, extractor_version

    filename = Path(filename.replace('\\', '/')).name
    suffix = Path(filename).suffix.lower()
    if not filename or len(filename) > 255 or suffix not in MEDIA_TYPES:
        raise ValueError('Unsupported profile document name or type')
    text = read_document(data, filename, source_kind)
    digest = hashlib.sha256(data).hexdigest()
    kind = 'document' if source_kind == 'resume' else 'profile_document'

    def existing(db):
        # Older uploads included the filename in their ID. Preserve existing references.
        return db.execute("""SELECT id, payload FROM records WHERE scope=? AND kind=?
            AND json_extract(payload, '$.original_file.sha256')=?
            ORDER BY (json_extract(payload, '$.name')=?) DESC, created_at, id LIMIT 1""",
                          (scope, kind, digest, filename)).fetchone()

    with store.db() as db:
        prior = existing(db)
    doc_id = prior['id'] if prior else hashlib.sha256(json.dumps([scope, source_kind, digest]).encode()).hexdigest()
    facts, report = extract(store, scope, text, source_kind, doc_id, extractor_version())
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        row = existing(db)
        stamp = now()
        before = project_application(_rows(db, scope))
        if row:
            doc_id, saved = row['id'], json.loads(row['payload'])
        else:
            saved = {'name': filename, 'untrusted': True, 'original_file': {'storage_key': doc_id + suffix,
                     'sha256': digest, 'size': len(data), 'media_type': MEDIA_TYPES[suffix]}}
            # The filename is attachment evidence, distinct from claims in the body.
            _insert(db, scope, dict(category='document', key=f'document.{source_kind}.{doc_id}',
                    value=filename, source_kind=source_kind, source_ref=doc_id, quote=filename, confidence=1.0), stamp)
        saved['source_kind'] = source_kind
        _save_extraction(db, scope, kind, doc_id, saved, text, facts, report, stamp)
        after = project_application(_rows(db, scope))
        if source_kind == 'resume':
            _write(db, scope, 'settings', 'finder_resume', {'document_id': doc_id, 'name': filename, 'imported_at': stamp}, stamp)
        added = [key for key in after if not before[key] and after[key]]
        save_original(store, saved['original_file'], data)
    return {'id': doc_id, 'characters': len(text), 'autofilled_fields': added, **report}


def refresh_imports(store, scope):
    """Upgrade stored import text on API startup. Each document commits independently."""
    from .profile_import import normalize_document_text
    from .profile_model_import import extract, extractor_version, OFFLINE_VERSION
    from .providers import BudgetStop

    version = extractor_version()
    for record_kind, source_kind in [('document', 'resume'), ('profile_document', 'linkedin')]:
        for doc in store.all(scope, record_kind):
            previous = doc.get('extractor_version')
            if previous == 'voice-v1':
                continue  # Reviewed in the call. Never resend it to a different provider on startup.
            if previous == version or (version == OFFLINE_VERSION and doc.get('model')):
                if source_kind == 'resume' and doc.get('text'):
                    with store.db() as db:
                        db.execute('BEGIN IMMEDIATE')
                        recover_printed_skills(db, scope, doc['id'], doc['text'])
                continue
            text = normalize_document_text(doc['text'])
            doc_id = doc['id']
            try:
                facts, report = extract(store, scope, text, source_kind, doc_id, version)
                with store.db() as db:
                    db.execute('BEGIN IMMEDIATE')
                    current = db.execute('SELECT payload FROM records WHERE scope=? AND kind=? AND id=?',
                                         (scope, record_kind, doc_id)).fetchone()
                    if not current:
                        continue
                    saved = json.loads(current['payload'])
                    if saved.get('extractor_version') != previous or saved['text'] != doc['text']:
                        continue
                    saved['source_kind'] = source_kind
                    _save_extraction(db, scope, record_kind, doc_id, saved, text, facts, report, now())
                    project_application(_rows(db, scope))
            except (ValueError, RuntimeError) as exc:
                store.event(scope, 'profile-import-startup', 'profile_import_failed',
                            {'document_id': doc_id, 'error_type': type(exc).__name__, 'extractor_version': version})
                if isinstance(exc, (BudgetStop, RuntimeError)):
                    return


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


def _save_correction(db, scope, facts, replacement, stamp):
    from .onboarding import update_finder

    key = replacement['key']
    if region := _legal_scope(key):
        for f in facts:
            if _legal_scope(f['key']) == region and f['key'] != key and f['status'] != 'superseded':
                db.execute("UPDATE profile_facts SET status='superseded', updated_at=? WHERE id=?", (stamp, f['id']))
    _update_location_components(db, scope, facts, replacement, stamp)
    update_finder(db, scope, facts, replacement, stamp)
    return _replace(db, scope, replacement, stamp)


def response_origin(fact, by_id):
    while fact['source_kind'] == 'user_edit' and fact['source_ref'] in by_id:
        fact = by_id[fact['source_ref']]
    card_id, separator, _ = fact['source_ref'].partition('/')
    if separator and card_id.startswith('finder-') and card_id[7:].isdigit():
        return card_id


def record_onboarding_answer(store, scope, question_id, text):
    from .onboarding import answer

    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        facts = _rows(db, scope)
        stamp = now()
        rows = [_save_correction(db, scope, facts, fact, stamp) for fact in answer(facts, question_id, text)]
        project_application(_rows(db, scope))
        return rows


def edit_fact(store, scope, fact_id, answer=None):
    from .answer_facts import FACT_PREFIX, company_context
    from .career_interview import parsed_edit
    from .onboarding import FACT_KEYS, parse_answer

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
            if key.startswith(FACT_PREFIX):
                card_id = response_origin(original, {f['id']: f for f in facts if f['key'] == key})
                company = db.execute("""SELECT json_extract(payload, '$.job.company') FROM records
                                         WHERE scope=? AND kind='apply_card' AND id=?""", (scope, card_id)).fetchone()
                if company_context(answer, company[0] if company else '', answer=True):
                    raise ValueError('Save company-specific answers on the application card.')
            replacement = (parse_answer(facts, key, answer) if key in FACT_KEYS
                           else parsed_edit(facts, key, answer))
            if replacement is None:
                replacement = {**_manual_fact(key, answer.strip()), 'quote': answer}
        replacement.update(source_kind='user_edit', source_ref=fact_id)
        if key.startswith('application.answers.'):
            # One explicit correction replaces prior confirmations of this same fact.
            for group in answer_groups(facts).values():
                if any(row['id'] == fact_id for _, row in group):
                    for _, row in group:
                        if row['key'] != key and row['key'].startswith('application.answers.'):
                            db.execute("UPDATE profile_facts SET status='superseded', updated_at=? "
                                       "WHERE scope=? AND id=?", (now(), scope, row['id']))
        stamp = now()
        row = _save_correction(db, scope, facts, replacement, stamp)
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
