"""Offline review of confirmed answers. Only the derived index is replaceable."""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import sqlite3

from .confirmed_memory import question_family
from .profile_projection import usable

_QUESTIONS = {
    'identity.github_url': 'GitHub profile URL',
    'identity.portfolio_url': 'Portfolio URL',
    'identity.website': 'Personal website',
    'identity.postal_code': 'Postal code',
    'identity.city': 'City of residence',
    'identity.state': 'State of residence',
    'identity.country': 'Country of residence',
    'identity.linkedin_url': 'LinkedIn profile URL',
    'application.notice_period': 'Notice period',
}
_PREFIX = 'application.answers.'
_RECHECK = timedelta(days=1)
_REVIEW_AGE = timedelta(days=180)


def _sources(store, scope, facts=None):
    if facts is None:
        from .profile_facts import profile_facts
        facts = profile_facts(store, scope)
    return [f for f in facts if f['scope'] == scope and f['status'] != 'superseded'
            and (f['key'] in _QUESTIONS or f['key'].startswith(_PREFIX))]


def _revision(rows):
    # Invalidate on new competing evidence as well as edits and removals.
    return hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()


def _confirmed(row):
    return (row['source_kind'] in ('user_edit', 'interview') and usable(row)
            and isinstance(row['value'], str) and bool(row['value'].strip()))


def answer_groups(rows):
    groups = defaultdict(list)
    for row in rows:
        if row['status'] == 'superseded' or not (row['key'] in _QUESTIONS or row['key'].startswith(_PREFIX)):
            continue
        question = _QUESTIONS.get(row['key'], row['key'].removeprefix(_PREFIX))
        if identity := question_family(question):
            groups[identity].append((question, row))

    return groups


def conflicts(group):
    return (any(row['status'] == 'conflict' for _, row in group)
            or len({row['value'].strip() for _, row in group if _confirmed(row)}) > 1)


def maintain_memory(store, scope, *, at=None):
    """Group equivalent answers, preserve citations and propose review without editing facts."""
    at = at or datetime.now(timezone.utc)
    rows = _sources(store, scope)
    groups = answer_groups(rows)
    families, flags, aliases = [], [], {}
    for group in groups.values():
        question = group[0][0]
        ids = [row['id'] for _, row in group]
        confirmed = [row for _, row in group if _confirmed(row)]
        if conflicts(group):
            flags.append(dict(kind='conflict', question=question, fact_ids=ids))
            continue
        if not confirmed:
            continue
        sources = [r['id'] for r in confirmed]
        families.append(dict(question=question, fact_ids=sources))
        if all(datetime.fromisoformat(r['updated_at']) <= at - _REVIEW_AGE for r in confirmed):
            flags.append(dict(kind='stale', question=question, fact_ids=sources))
            continue
        # Existing answers already transfer by identity. Never shadow a saved
        # answer or reintroduce a question the candidate explicitly removed.
        if len(confirmed) == len(group) and all(r['key'] in _QUESTIONS for r in confirmed):
            aliases[question] = sources

    index = dict(checked_at=at.isoformat(), revision=_revision(rows), families=families,
                 flags=flags, aliases=aliases)
    store.put(scope, 'memory_maintenance', 'current', index)
    return index


def maintenance_status(store, scope, *, facts=None):
    """Hide obsolete proposals immediately, including before the next idle pass."""
    index = store.get(scope, 'memory_maintenance', 'current')
    if index and index.get('revision') == _revision(_sources(store, scope, facts)):
        return {k: v for k, v in index.items() if k not in ('created_at', 'id')}
    return dict(checked_at=None, families=[], flags=[], aliases={})


def maintained_evidence(store, scope, *, facts=None):
    rows = _sources(store, scope, facts)
    index = maintenance_status(store, scope, facts=rows)
    active = {r['id']: r for r in rows if _confirmed(r)}
    evidence = {}
    for question, ids in index['aliases'].items():
        if ids and all(i in active and _QUESTIONS.get(active[i]['key']) == question for i in ids):
            evidence['profile.answers.' + question] = [active[i] for i in ids]
    return evidence


def maintained_answers(store, scope, *, facts=None):
    return {path.removeprefix('profile.answers.'): rows[0]['value']
            for path, rows in maintained_evidence(store, scope, facts=facts).items()}


def maintain_due(store, *, at=None):
    """Run once daily per candidate, even across worker restarts."""
    at = at or datetime.now(timezone.utc)
    try:
        with store.db() as db:
            scopes = db.execute('SELECT DISTINCT scope FROM profile_facts').fetchall()
    except sqlite3.Error as exc:
        logging.warning('Memory schedule unavailable (%s)', type(exc).__name__)
        return
    for scope, in scopes:
        try:
            saved = store.get(scope, 'memory_maintenance', 'current')
            if not saved or at - datetime.fromisoformat(saved['checked_at']) >= _RECHECK:
                maintain_memory(store, scope, at=at)
        except Exception as exc:
            logging.warning('Memory maintenance skipped (%s)', type(exc).__name__)
