"""One candidate snapshot per read. Retrieval never grants permission."""
from collections import defaultdict
from dataclasses import dataclass, replace
import json
import re
import sqlite3
from typing import Literal

from .application_judgment import normalize
from .family_fallback import cache_key
from .memory_store import has_fts, revision
from .profile_projection import usable
from .question_families import canonical_response_key, classify, digest, VERSION


@dataclass(frozen=True)
class Resolution:
    state: Literal['resolved', 'confirm', 'ask', 'conflict', 'declined', 'blocked']
    family: str
    memory_revision: int
    reason: str
    value: str | list[str] | None = None
    confidence: float = 0
    evidence_ids: tuple[str, ...] = ()
    observation_ids: tuple[str, ...] = ()
    retrieved_ids: tuple[str, ...] = ()
    needs_review: bool = True


class MemorySnapshot(dict):
    """Expose legacy keys for the existing guarded ATS renderers."""

    def __init__(self, store, scope, *, db=None):
        super().__init__()
        self.scope = scope
        self.store = store
        self.facts = defaultdict(list)
        self.contact_history = set()
        self.approved = defaultdict(list)
        self.searchable = set()
        if db is None:
            with store.db() as conn:
                conn.execute('BEGIN')
                self._read(conn)
        else:
            self._read(db)

    def _read(self, db):
        self.revision = revision(db, self.scope)
        self.fts = has_fts(db)
        self.hints = dict(db.execute('SELECT wording_hash,family FROM family_proposals WHERE scope=?', (self.scope,)))
        self.contact_history = {r[0].partition('.')[2] for r in db.execute(
            "SELECT DISTINCT key FROM profile_facts WHERE scope=? AND key LIKE 'identity.%'", (self.scope,))}
        rows = db.execute("""SELECT f.*, (SELECT id FROM answer_observations a WHERE a.scope=f.scope
            AND a.source_kind='profile_fact' AND a.source_ref=f.id ORDER BY seq DESC LIMIT 1) observation_id
            FROM profile_facts f WHERE f.scope=? AND f.status!='superseded'
            AND (key LIKE 'identity.%' OR key LIKE 'application.%')""", (self.scope,))
        for row in rows:
            self.facts[row['key'].casefold()].append(dict(row) | {'value': json.loads(row['value'])})
        aliases = defaultdict(list)
        for row in db.execute("""SELECT payload,search_text,family FROM memory_items
                WHERE scope=? AND kind='answer' AND status='active' ORDER BY item_key""", (self.scope,)):
            entry = json.loads(row['payload'])
            if 'fact_id' in entry:
                continue
            self[entry['id']] = entry
            for key in entry['aliases']:
                aliases[key].append(entry)
            spec = entry.get('spec')
            if spec and spec['reusable'] and spec['version'] == VERSION:
                self.approved[spec['question_key']].append(entry)
            if row['search_text']:
                self.searchable.add(row['family'])
        for key, rows in aliases.items():
            if len({normalize(r['answer']) for r in rows}) == 1:
                self.setdefault(key, max(rows, key=lambda r: r['approved_at']))

    def hint(self, field):
        family = self.hints.get(cache_key(field.label)) if self.hints else None
        return family if family and family != 'none' else ''

    def search(self, spec):
        """Rank up to 20 same-scope candidates. Stale indexes cannot supplement this snapshot."""
        if spec.family not in self.searchable:
            return []
        tokens = re.findall('[a-z0-9]+', spec.family)[:8]
        if skill := spec.slots.get('skill'):
            tokens.append(digest(skill))
        match = ' AND '.join(f'"{t}"' for t in tokens)
        with self.store.db() as db:
            db.execute('BEGIN')
            if revision(db, self.scope) != self.revision:
                return []
            args = (self.scope, spec.family, spec.scope_key)
            if self.fts:
                try:
                    rows = db.execute("""SELECT m.payload FROM memory_fts JOIN memory_items m
                        ON m.id=memory_fts.item_id AND m.scope=memory_fts.scope
                        WHERE memory_fts MATCH ? AND m.scope=? AND m.family=? AND m.scope_key=? AND m.status='active'
                        ORDER BY bm25(memory_fts,0,0,4,6,3,1),m.item_key LIMIT 20""", (match, *args)).fetchall()
                    return [json.loads(r[0]) for r in rows]
                except sqlite3.OperationalError:
                    pass
            rows = db.execute("""SELECT payload,search_text FROM memory_items WHERE scope=? AND family=? AND scope_key=?
                AND status='active' ORDER BY item_key LIMIT 100""", args)
            return [json.loads(r[0]) for r in rows if all(t in r[1] for t in tokens)][:20]


def resolve_question(snapshot, field, job, *, country=''):
    from .deck_answers import remembered_choice, memory_key, requisition_key, response_key

    spec = classify(field, job, country=country, hint=snapshot.hint(field))

    def result(state, reason, **details):
        return Resolution(state, spec.family, snapshot.revision, reason, **details)

    if spec.family == 'sensitive.personal':
        return result('blocked', 'Use the dedicated control.')
    if spec.family.startswith('eligibility.') and country and spec.slots.get('country'):
        from .profile_projection import country_name
        if country_name(country).casefold() != spec.slots['country'].casefold():
            return result('blocked', 'The posting and question countries differ.')

    def render(row, text, confidence, reason):
        value = remembered_choice(field, text)
        if not value:
            return result('blocked', 'Saved answer has a different control or scope.')
        ids = (row['id'],)
        obs = (row['observation_id'],) if row.get('observation_id') else ()
        confirm = confidence < .95
        return result('confirm' if confirm else 'resolved', reason, value=value, confidence=confidence,
                      needs_review=(confirm or row.get('key', '').startswith('application.response.text-')
                                    or spec.family.startswith('behavioral.') or spec.family == 'experience.project'),
                      evidence_ids=ids, observation_ids=obs, retrieved_ids=ids)

    current = canonical_response_key(field, job, country=country, hint=snapshot.hint(field))
    keys = [spec.fact_key, current]
    if current and 'clearance' not in normalize(field.label):
        keys.append(response_key(field, job))
    for key in dict.fromkeys(keys):
        if not key or not (facts := snapshot.facts.get(key.casefold())):
            continue
        if key.startswith('application.response.'):
            facts = [r for r in facts if r['source_kind'] != 'user_edit' or r['status'] != 'declined']
        if any(r['status'] == 'declined' for r in facts):
            return result('declined', 'You skipped this question.')
        active = [r for r in facts if usable(r) and r['source_kind'] in
                  ('interview', 'user_edit', 'apply_profile', 'resume')]
        if any(r['status'] == 'conflict' for r in facts) and not active:
            return result('conflict', 'Your sources disagree.')
        if not active:
            continue
        if len({json.dumps(r['value'], sort_keys=True) for r in active}) > 1:
            return result('conflict', 'Your sources disagree.')
        row = max(active, key=lambda r: r['confidence'])
        value = row['value']
        if isinstance(value, bool):
            value = 'Yes' if value else 'No'
        if isinstance(value, str):
            return render(row, value, row['confidence'], 'From your saved profile.')

    if spec.reusable and (spec.family.startswith('behavioral.') or spec.family == 'experience.project') and not current:
        return result('blocked', 'The posting does not permit reusing this answer.')
    if spec.reusable:
        hits = snapshot.approved.get(spec.question_key, [])
        if hits:
            if len({normalize(r['answer']) for r in hits}) > 1:
                return result('conflict', 'Your approved answers disagree.')
            row = max(hits, key=lambda r: r['approved_at'])
            return render(row, row['answer'], 1., 'From your approved answer to an equivalent question.')
        if spec.family == 'experience.skill' and not field.section and field.type in ('single_select', 'boolean'):
            # A duration can suggest experience, never the reverse. Keep the choice uncommitted.
            duration = replace(spec, family='experience.skill_duration')
            for row in snapshot.search(duration):
                source = row.get('spec') or {}
                if (source.get('version') == VERSION and source.get('reusable')
                        and source.get('slots', {}).get('skill') == spec.slots['skill']
                        and re.fullmatch(r'[1-9][0-9]?', row.get('answer', ''))):
                    return render(row, 'Yes', .85, 'Confirm whether your saved professional experience applies.')
    key = memory_key(field, job.get('company', ''), requisition_key(job), country=country)
    legacy = snapshot.get(key)
    if legacy and (old := legacy.get('spec')) and spec.question_key != old['question_key']:
        return result('blocked', 'Saved answer has a different control or scope.')
    return result('ask', 'No compatible approved answer.')
