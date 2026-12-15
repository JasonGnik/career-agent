"""Candidate-scoped delivery history and in-memory deduplication for Finder."""
import json
import re
import unicodedata
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

from ..job_identity import canonical_posting
from ..profile_import import STATE_ABBREVIATIONS
from ..store import Store
from .criteria import JobRecord
from .job_key import board_employer

Key = tuple[str, ...]
_UNKNOWN = {'', 'unknown', 'unknown title', 'unknown company', 'unknown location',
            'none', 'null', 'n a', 'na', 'unspecified', 'not specified', 'confidential', 'undisclosed'}
_APPLIED = {'submitted', 'applied', 'interview', 'offer', 'accepted', 'rejected'}
_STATES = {name.casefold(): code.casefold() for name, code in STATE_ABBREVIATIONS.items()}


def _words(value: str) -> str:
    folded = unicodedata.normalize('NFKC', value or '').casefold()
    return ' '.join(re.findall(r'[^\W_]+[+#]*', folded))


def _role(company: str, title: str, location: str) -> Key | None:
    if board_employer(company or ''):
        return None
    brand = re.sub(r'\s+(?:inc|llc|ltd|limited|corp|corporation|gmbh|plc)$', '', _words(company))
    role = re.sub(r'^(?:re ?post(?:ed|ing)? )|(?: re ?post(?:ed|ing)?)$', '', _words(title))
    if _words(location) == 'remote':
        role = re.sub(r' (?:fully )?remote$', '', role)
    role = re.sub(r'\bsr\b', 'senior', re.sub(r'\bjr\b', 'junior', role))
    place = _words(location)
    if ',' in (location or ''):
        city, region = location.rsplit(',', 1)
        state = _words(region)
        if state in _STATES:
            place = f'{_words(city)} {_STATES[state]}'
    if any(part in _UNKNOWN for part in (brand, role, place)):
        return None
    return ('role', brand, role, place)


def _posting(value: str) -> Key | None:
    key = canonical_posting(value.strip()) if value else None
    if not key:
        return None
    if key.startswith(('http:', 'https:')):
        url = urlsplit(key)
        if not url.query and url.path.casefold() in {'', '/jobs', '/careers', '/apply', '/openings'}:
            return None
    return ('posting', key)


def _keys(job: Mapping[str, Any]) -> frozenset[Key]:
    urls = [job.get(field) for field in ('url', 'apply_url', 'application_url', 'employer_url')]
    keys = {key for url in urls if isinstance(url, str) and (key := _posting(url))}
    for alias in job.get('source_aliases') or ():
        if isinstance(alias, dict):
            keys.update(_keys({**alias, 'source_aliases': ()}))
    provider = str(job.get('provider_id') or '').strip()
    if _words(provider) not in _UNKNOWN:
        if ':' in provider:
            source, identifier = provider.split(':', 1)
            if source and _words(identifier) not in _UNKNOWN:
                keys.add(('posting', source.casefold() + ':' + identifier))
        else:
            board = (job.get('board') or job.get('route') or '').strip().casefold()
            if board:
                keys.add(('provider', board, provider))
    role = _role(job.get('company') or '', job.get('title') or '', job.get('location') or '')
    if role:
        keys.add(role)
    return frozenset(keys)


def identity_keys(job: JobRecord) -> frozenset[Key]:
    """Return independent match keys. No evidence yields no keys."""
    return _keys(vars(job))


class SeenJobs:
    def __init__(self) -> None:
        self._seen: set[Key] = set()

    def __bool__(self) -> bool:
        return bool(self._seen)

    def contains(self, job: JobRecord) -> bool:
        return not self._seen.isdisjoint(identity_keys(job))

    def add(self, job: JobRecord) -> None:
        self._seen.update(identity_keys(job))

    def _load(self, posting: Mapping[str, Any], *stored_keys: str | None) -> None:
        self._seen.update(_keys(posting))
        for key in stored_keys:
            if key and re.match(r'^[\w.-]+:(?!//).+', key):
                self._seen.add(('posting', key))
            elif key and (url_key := _posting(key)):
                self._seen.add(url_key)


def seen_jobs(store: Store, scope: str, *, for_delivery: bool = False) -> SeenJobs:
    """Load once per run. Weekly picks include legacy online deck preparations."""
    seen = SeenJobs()
    with store.db() as db:
        for kind, payload in db.execute("""
            SELECT kind,payload FROM records WHERE scope=? AND kind IN ('application','apply_card')
        """, (scope,)):
            record = json.loads(payload)
            if kind == 'apply_card':
                if record.get('offline'):
                    continue
            elif not record.get('submitted_at') and record.get('status') not in _APPLIED:
                continue
            seen._load(record)
            if record.get('job'):
                seen._load(record['job'])

        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='finder_jobs'").fetchone():
            return seen
        rows = db.execute("""
            SELECT posting, canonical_url, employer_key FROM finder_jobs
            WHERE scope=:scope AND (
                feedback='no' OR status='applied' OR (NOT :delivery AND (feedback='yes' OR status='saved'))
                OR (status='skipped' AND note NOT LIKE 'recheck:%')
                OR id IN (SELECT finder_id FROM weekly_picks WHERE scope=:scope)
                OR id IN (
                    SELECT json_extract(payload,'$.finder_id') FROM runs
                    WHERE scope=:scope AND json_extract(payload,'$.agent')='apply_deck'
                      AND json_extract(payload,'$.stage')='prepare'
                      AND coalesce(json_extract(payload,'$.offline'),0)=0
                      AND json_type(payload,'$.finder_id')='integer')
                OR id IN (
                    SELECT id FROM records WHERE scope=:scope AND kind='eval_label'
                      AND json_extract(payload,'$.label')='no')
                OR id IN (
                    SELECT json_extract(payload,'$.finder_id') FROM records
                    WHERE scope=:scope AND kind='apply_card'
                      AND coalesce(json_extract(payload,'$.offline'),0)=0)
            )
        """, {'scope': scope, 'delivery': for_delivery})
        for posting, canonical, employer in rows:
            seen._load(json.loads(posting), canonical, employer)
    return seen
