"""Reconcile user-supplied settings, keeping unchanged inputs behind later corrections."""
import hashlib
import json
import re

from .applications import ApplicationProfile, _write
from .finder.options import DEFAULT_CITIES, WORKPLACE, Selections, migrate
from .profile_facts import (_flag_country_aliases, _manual_fact, _merge_observation, _replace,
                            _resolve_import_conflicts, _rows)
from .profile_import import location_parts
from .profile_projection import fact_key, flatten_application
from .store import now

LOCAL_SCOPE = 'local-candidate'
PRIVATE_KEYS = {
    'work_authorized_us': 'application.work_authorization.United States',
    'needs_sponsorship': 'application.visa_sponsorship.United States',
    'salary_floor': 'criteria.salary_floor',
    'start_date_offset_days': 'criteria.start_date_offset_days',
}


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def _checkpoint(db, scope, source):
    row = db.execute("SELECT payload FROM records WHERE scope=? AND kind='memory_source' AND id=?",
                     (scope, source)).fetchone()
    return json.loads(row[0]) if row else {}


def _reconcile(db, scope, source, values, digest, *, edited=(), uncertain=(), quotes=None):
    previous = _checkpoint(db, scope, source).get('fields', {})
    current = {key: fingerprint(value) for key, value in values.items()}
    changes = {k for k in previous.keys() | current.keys() if previous.get(k) != current.get(k)}
    stamp = now()
    for key in sorted(changes | set(edited)):
        if key in edited and key not in changes:
            row = db.execute("""SELECT value FROM profile_facts WHERE scope=? AND key=? AND source_kind=?
                                AND status IN ('active','declined')""", (scope, key, source)).fetchone()
            if row and json.loads(row[0]) == values.get(key):
                continue
        db.execute("""UPDATE profile_facts SET status='superseded', updated_at=?
                      WHERE scope=? AND key=? AND source_kind=? AND status!='superseded'""",
                   (stamp, scope, key, source))
        if key not in values and key not in edited:
            continue
        fact = _manual_fact(key, values.get(key))
        if quotes and key in quotes:
            fact['quote'] = quotes[key]
        fact.update(source_kind=source, source_ref=digest, confidence=.85 if key in uncertain else 1.)
        if key in edited:
            _replace(db, scope, fact, stamp)
        else:
            _merge_observation(db, scope, fact, stamp)
    if source == 'apply_profile' and changes:
        _resolve_import_conflicts(db, scope, {k for k in changes if k.startswith('identity.')}, stamp)
        _flag_country_aliases(db, scope, stamp)
    _write(db, scope, 'memory_source', source, {'digest': digest, 'fields': current}, stamp)


def reconcile_private_profile(db, scope, supplied, digest, *, edit=None):
    # Only explicitly supplied personal assertions enter the ledger. Rules, paths,
    # employer-specific responses and disclosure policy stay with the configuration.
    base = {k: v for k, v in supplied.items() if v is not None and k in ApplicationProfile.model_fields
            and k not in ('location', 'eeo', 'answers')}
    location = supplied.get('location')
    if isinstance(location, str):
        parts = location_parts(location)
        if not parts:
            base['location'] = location
    else:
        parts = location or {}
    values = flatten_application(ApplicationProfile.model_validate({**base, **parts}).model_dump(exclude_unset=True))
    for key, dest in PRIVATE_KEYS.items():
        if (value := supplied.get(key)) is not None:
            if key == 'salary_floor':
                if value <= 0:
                    continue
                value = {'amount': value, 'currency': 'USD'}
            values[dest] = value
    quotes = {}
    for rule in supplied.get('standard_answers', []):
        if not any('travel' in pattern.lower() and re.search(pattern, 'what percentage of travel are you available for?', re.I)
                   for pattern in rule['match']):
            continue
        answer = rule.get('answer') or ''
        limit = re.fullmatch(r'(?:up to|at most|maximum of) (\d{1,3})\s*%', answer.strip(), re.I)
        if limit and int(limit[1]) <= 100 and not rule.get('flag'):
            values['criteria.travel_limit'] = int(limit[1])
            quotes['criteria.travel_limit'] = answer
        break
    edited = set()
    if edit == 'location':
        edited = {'identity.' + part for part in parts} or {'identity.location'}
    elif edit == 'rule:travel_amount' and 'criteria.travel_limit' in values:
        edited.add('criteria.travel_limit')
    elif edit and not edit.startswith(('rule:', 'bank:', 'salary_estimate_')):
        edited.add(PRIVATE_KEYS.get(edit, fact_key(edit.removeprefix('location.'))))
    _reconcile(db, scope, 'apply_profile', values, digest, edited=edited, quotes=quotes)


def _owner(db):
    row = db.execute("SELECT scope FROM records WHERE kind='memory_source' AND id='apply_profile'").fetchone()
    return row[0] if row else None


def profile_inputs(store, scope, *, db=None, edit=None, writing=False):
    """Read the file and ledger together. A workspace's one private file belongs to one candidate."""
    from .deck_answers import ApplyProfile, private_profile
    from .deck_intake import profile_path

    if db is None:
        with store.db() as conn:
            return profile_inputs(store, scope, db=conn, edit=edit, writing=writing)
    if _owner(db) not in (None, scope):
        if edit or writing:
            raise ValueError('This application profile belongs to a different candidate.')
        return ApplyProfile(), _rows(db, scope)
    path = profile_path(store)
    private = private_profile(path)
    supplied = private.model_dump(exclude_unset=True) if path.is_file() else {}
    previous = _checkpoint(db, scope, 'apply_profile')
    digest = fingerprint([2, supplied])
    if (supplied or previous or edit) and (digest != previous.get('digest') or edit):
        if not db.in_transaction:
            db.execute('BEGIN IMMEDIATE')
            return profile_inputs(store, scope, db=db, edit=edit, writing=writing)
        reconcile_private_profile(db, scope, supplied, digest, edit=edit)
    if not db.in_transaction:
        db.execute('BEGIN')
    return private, _rows(db, scope)


def reconcile_finder_settings(db, scope, settings, *, legacy=False):
    if isinstance(settings, Selections):
        roles = [*settings.role_categories, *settings.custom_roles]
        cities, workplace = settings.cities, settings.workplace
        explicit_workplace = 'workplace' in settings.model_fields_set
    else:
        roles = settings.target_roles or settings.seed_titles
        cities, workplace = settings.locations, migrate(settings).workplace
        explicit_workplace = settings.local_workplace is not None or not settings.remote_ok
    values = {}
    uncertain = set()
    if roles:
        values['criteria.target_roles'] = roles
    if cities:
        values['criteria.locations'] = cities
        if legacy and set(cities) == set(DEFAULT_CITIES):
            uncertain.add('criteria.locations')
    if workplace and explicit_workplace:
        values['criteria.remote'] = [mode.lower().replace('-', '') for mode in workplace]
        if set(workplace) == set(WORKPLACE):
            uncertain.add('criteria.remote')
    if settings.salary_min:
        values['criteria.salary_floor'] = {'amount': settings.salary_min, 'currency': 'USD'}
    previous = _checkpoint(db, scope, 'finder').get('fields', {})
    edited = {k for k, v in values.items() if previous.get(k) != fingerprint(v) and k not in uncertain}
    _reconcile(db, scope, 'finder', values, fingerprint(settings.model_dump()),
               edited=() if legacy else edited, uncertain=uncertain,
               quotes={'criteria.remote': '; '.join(workplace)} if isinstance(settings, Selections) and workplace else None)


def reconcile_startup(store):
    from .finder.queue import parse_settings

    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        for row in db.execute("""SELECT scope, payload FROM records r WHERE kind='settings' AND id='finder_criteria'
                AND NOT EXISTS (SELECT 1 FROM records m WHERE m.scope=r.scope
                    AND m.kind='memory_source' AND m.id='finder')""").fetchall():
            payload = json.loads(row['payload'])
            if payload.get('from_interview'):
                continue
            try:
                settings = parse_settings(payload)
            except (KeyError, ValueError):
                continue
            reconcile_finder_settings(db, row['scope'], settings, legacy=True)
        try:
            profile_inputs(store, _owner(db) or LOCAL_SCOPE, db=db)
        except (ValueError, OSError):
            # Invalid file configuration must not prevent startup or historical review.
            pass
