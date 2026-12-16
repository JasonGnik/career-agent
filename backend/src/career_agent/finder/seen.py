"""Independent posting and role identities for weekly Finder delivery."""
import json
import re
import unicodedata
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

from ..job_identity import canonical_posting
from ..profile_import import STATE_ABBREVIATIONS
from .criteria import JobRecord
from .job_key import board_employer
from .searches import DEFAULT_SEARCH

Key = tuple[str, ...]
_UNKNOWN = {'', 'unknown', 'unknown title', 'unknown company', 'unknown location',
            'none', 'null', 'n a', 'na', 'unspecified', 'not specified', 'confidential', 'undisclosed'}
_APPLIED = {'submitted', 'applied', 'interview', 'offer', 'accepted', 'rejected'}
_STATES = {name.casefold(): code.casefold() for name, code in STATE_ABBREVIATIONS.items()}


def _words(value: str) -> str:
    folded = unicodedata.normalize('NFKC', value or '').casefold()
    return ' '.join(re.findall(r'[^\W_]+[+#]*', folded))


def _role(company: str, title: str, location: str) -> Key | None:
    if not all(isinstance(s, str) and s for s in (company, title, location)) or board_employer(company):
        return None
    brand = re.sub(r'\s+(?:inc|llc|ltd|limited|corp|corporation|gmbh|plc)$', '', _words(company))
    role = re.sub(r'^(?:re ?post(?:ed|ing)? )|(?: re ?post(?:ed|ing)?)$', '', _words(title))
    place = _words(location)
    if place == 'remote':
        role = re.sub(r' (?:fully )?remote$', '', role)
    role = re.sub(r'\bsr\b', 'senior', re.sub(r'\bjr\b', 'junior', role))
    if ',' in location:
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
        path = url.path.casefold()
        if not url.query and path in {
            '', '/jobs', '/careers', '/apply', '/openings', '/search',
            '/jobs/search', '/careers/search', '/openings/search',
        }:
            return None
        host = url.hostname or ''
        if host.endswith('.myworkdayjobs.com') and '/job/' in path:
            requisition = re.search(r'_(jr[0-9]+)(?:/apply)?$', path)
            if requisition:
                return ('workday', host, requisition[1])
    return ('posting', key)


def identity_keys(job: Mapping[str, Any] | JobRecord) -> set[Key]:
    if isinstance(job, JobRecord):
        job = vars(job)
    urls = [job.get(field) for field in ('url', 'apply_url', 'application_url', 'employer_url')]
    keys = {key for url in urls if isinstance(url, str) and (key := _posting(url))}
    aliases = job.get('source_aliases')
    for alias in aliases if isinstance(aliases, list) else ():
        if isinstance(alias, dict):
            keys.update(identity_keys({**alias, 'source_aliases': ()}))
    provider = str(job.get('provider_id') or '').strip()
    if _words(provider) not in _UNKNOWN:
        if ':' in provider:
            source, identifier = provider.split(':', 1)
            if source and _words(identifier) not in _UNKNOWN:
                keys.add(('posting', source.casefold() + ':' + identifier))
        else:
            board = str(job.get('board') or job.get('route') or '').strip().casefold()
            if board:
                keys.add(('provider', board, provider))
    role = _role(job.get('company') or '', job.get('title') or '', job.get('location') or '')
    if role:
        keys.add(role)
    return keys


def finder_keys(row) -> set[Key]:
    keys = identity_keys(json.loads(row['posting']))
    keys.add(('finder', str(row['id'])))
    for value in (row['canonical_url'], row['employer_key']):
        if value and re.match(r'^[\w.-]+:(?!//).+', value):
            keys.add(('posting', value))
        elif key := _posting(value):
            keys.add(key)
    return keys


def delivery_history(db, scope, search_id=DEFAULT_SEARCH) -> set[Key]:
    """Include historical snapshots even if the Finder row has changed."""
    seen, linked = set(), set()
    for kind, record_id, payload, owner, feedback in db.execute("""
        SELECT r.kind,r.id,r.payload,coalesce(f.search_id,'default'),f.feedback FROM records r
        LEFT JOIN finder_jobs f ON f.scope=r.scope AND f.id=CAST(substr(r.id,8) AS INTEGER)
          AND r.id GLOB 'finder-[0-9]*'
        WHERE r.scope=? AND r.kind IN ('application','apply_card')
    """, (scope,)):
        record = json.loads(payload)
        if kind == 'apply_card':
            if record.get('offline') or (owner != search_id and (
                    feedback == 'no' or record.get('status') in ('closed', 'rejected_by_user'))):
                continue
        elif not record.get('submitted_at') and record.get('status') not in _APPLIED:
            continue
        keys = identity_keys(record)
        if isinstance(record.get('job'), dict):
            keys.update(identity_keys(record['job']))
        seen.update(key for key in keys if key[0] != 'role' or owner == search_id)
        finder_id = record.get('finder_id')
        if not finder_id and record_id.startswith('finder-'):
            finder_id = record_id.removeprefix('finder-')
        if finder_id:
            linked.add(str(finder_id))

    rows = db.execute("""
        SELECT id,posting,canonical_url,employer_key,search_id FROM finder_jobs
        WHERE scope=:scope AND (
            status='applied'
            OR id IN (SELECT value FROM json_each(:linked))
            OR (search_id=:search AND (
                feedback='no' OR (status='skipped' AND note NOT LIKE 'recheck:%')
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
            ))
        )
    """, {'scope': scope, 'search': search_id, 'linked': json.dumps(sorted(linked))})
    for row in rows:
        seen.update(key for key in finder_keys(row) if key[0] != 'role' or row['search_id'] == search_id)
    return seen


class WeeklyHistory:
    """Reuse one connection across picks. Only other writers change SQLite's data_version."""

    def __init__(self, db, scope, search_id=DEFAULT_SEARCH):
        self.db = db
        self.scope = scope
        self.search_id = search_id
        self.version = None
        self.refresh()

    def refresh(self):
        version = self.db.execute('PRAGMA data_version').fetchone()[0]
        if version != self.version:
            self.keys = delivery_history(self.db, self.scope, self.search_id)
            self.version = version
        return self.keys

    def check(self, row):
        keys = finder_keys(row)
        if row['scope'] != self.scope or row['search_id'] != self.search_id or not self.refresh().isdisjoint(keys):
            raise ValueError('Job already delivered or unavailable.')
        return keys

    def candidates(self, ids):
        rows = self.db.execute("""SELECT id,posting,canonical_url,employer_key FROM finder_jobs
            WHERE scope=? AND id IN (SELECT value FROM json_each(?))""", (self.scope, json.dumps(ids)))
        return {row['id']: keys for row in rows if self.keys.isdisjoint(keys := finder_keys(row))}
