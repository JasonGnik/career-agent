"""Transactional observation log and derived indexes in application.db."""
import json
import sqlite3
from typing import Literal

from pydantic import BaseModel

from .question_families import QuestionSpec, digest
from .store import ident, now

SCHEMA = """
CREATE TABLE IF NOT EXISTS family_proposals (
    scope TEXT NOT NULL, wording_hash TEXT NOT NULL, family TEXT NOT NULL, PRIMARY KEY(scope,wording_hash));
CREATE TABLE IF NOT EXISTS memory_state (
    scope TEXT PRIMARY KEY, revision INTEGER NOT NULL DEFAULT 0, schema_version INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS answer_observations (
    seq INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE, scope TEXT NOT NULL,
    event_key TEXT NOT NULL, kind TEXT NOT NULL, family TEXT NOT NULL,
    scope_key TEXT NOT NULL, question_key TEXT NOT NULL, question_json TEXT NOT NULL CHECK(json_valid(question_json)),
    value_json TEXT CHECK(json_valid(value_json)), authority TEXT NOT NULL, permission TEXT NOT NULL,
    source_kind TEXT NOT NULL, source_ref TEXT NOT NULL, created_at TEXT NOT NULL, UNIQUE(scope,event_key));
CREATE INDEX IF NOT EXISTS answer_lookup ON answer_observations(scope,family,scope_key,seq DESC);
CREATE INDEX IF NOT EXISTS answer_source_lookup ON answer_observations(scope,source_kind,source_ref);
CREATE TABLE IF NOT EXISTS memory_items (
    id TEXT PRIMARY KEY, scope TEXT NOT NULL, kind TEXT NOT NULL, family TEXT NOT NULL, scope_key TEXT NOT NULL,
    item_key TEXT NOT NULL, revision INTEGER NOT NULL, status TEXT NOT NULL,
    payload TEXT NOT NULL CHECK(json_valid(payload)), search_text TEXT NOT NULL, fingerprint TEXT NOT NULL,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL, UNIQUE(scope,kind,fingerprint));
CREATE UNIQUE INDEX IF NOT EXISTS memory_current ON memory_items(scope,kind,item_key) WHERE status='active';
CREATE INDEX IF NOT EXISTS memory_resolution ON memory_items(scope,kind,family,scope_key,status);
CREATE TABLE IF NOT EXISTS memory_links (
    scope TEXT NOT NULL, owner_id TEXT NOT NULL, relation TEXT NOT NULL, target_id TEXT NOT NULL,
    PRIMARY KEY(scope,owner_id,relation,target_id));
CREATE TABLE IF NOT EXISTS memory_pending (
    scope TEXT NOT NULL, kind TEXT NOT NULL, ref TEXT NOT NULL, PRIMARY KEY(scope,kind,ref));
"""
FTS = """CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(
    scope UNINDEXED, item_id UNINDEXED, family, question, concepts, evidence,
    tokenize='unicode61 remove_diacritics 2')"""


class Observation(BaseModel):
    kind: Literal['question', 'approval', 'answer', 'decline', 'import', 'correction']
    family: str
    scope_key: str
    question_key: str
    question: dict
    value: object = None
    authority: Literal['user_confirmed', 'user_configured', 'document_supported', 'external_untrusted',
                       'model_generated', 'user_authored']
    permission: Literal['none', 'job', 'fact', 'family'] = 'none'


def has_fts(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='memory_fts'").fetchone())


def revision(db, scope):
    row = db.execute('SELECT revision FROM memory_state WHERE scope=?', (scope,)).fetchone()
    pending = db.execute('SELECT 1 FROM memory_pending WHERE scope=? LIMIT 1', (scope,)).fetchone()
    return (row[0] if row else 0) + bool(pending)


def migrate_answer_memory(db):
    db.executescript(SCHEMA)
    db.execute('BEGIN IMMEDIATE')
    try:
        db.execute(FTS)
    except sqlite3.OperationalError as exc:
        if 'no such module: fts5' not in str(exc):
            raise
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='memory_profile_facts_insert'").fetchone():
        return
    # Collect mutations from every writer, including SQL corrections and document withdrawal.
    for table in ('profile_facts', 'records'):
        for event in ('insert', 'update', 'delete'):
            row = 'OLD' if event == 'delete' else 'NEW'
            kind = "'profile_fact'" if table == 'profile_facts' else row + '.kind'
            condition = '' if table == 'profile_facts' else f"WHEN {kind} IN ('apply_answer','question_bank')"
            db.execute(f"""CREATE TRIGGER memory_{table}_{event} AFTER {event} ON {table} {condition}
                BEGIN INSERT INTO memory_pending VALUES({row}.scope,{kind},{row}.id) ON CONFLICT DO NOTHING; END""")
    db.execute("INSERT INTO memory_pending SELECT scope,'profile_fact',id FROM profile_facts")
    db.execute("""INSERT INTO memory_pending SELECT scope,kind,id FROM records
                  WHERE kind IN ('apply_answer','question_bank','apply_card','journey_answers')""")


def observe(db, scope, kind, ref, stamp, event):
    fingerprint = digest([scope, kind, ref, event.model_dump()])
    obs_id = ident()
    inserted = db.execute("""INSERT INTO answer_observations VALUES
        (NULL,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(scope,event_key) DO NOTHING""",
        (obs_id, scope, fingerprint, event.kind, event.family, event.scope_key, event.question_key,
         json.dumps(event.question), json.dumps(event.value), event.authority, event.permission, kind, ref, stamp))
    if not inserted.rowcount:
        obs_id = db.execute('SELECT id FROM answer_observations WHERE scope=? AND event_key=?',
                            (scope, fingerprint)).fetchone()[0]
    return obs_id


def retire(db, scope, key, stamp, fts):
    old = db.execute("""UPDATE memory_items SET status='superseded',updated_at=?
        WHERE scope=? AND kind='answer' AND item_key=? AND status='active' RETURNING id""",
        (stamp, scope, key)).fetchone()
    if old and fts:
        db.execute('DELETE FROM memory_fts WHERE scope=? AND item_id=?', (scope, old[0]))


def activate(db, scope, key, stamp, event, obs_id, payload, fts):
    item = ident()
    # Index only registry concepts. Raw labels, answers, contact details and arbitrary ATS text stay out.
    search = event.family.replace('.', ' ') if event.family.startswith(('experience.', 'behavioral.', 'availability.')) else ''
    skill = (payload.get('spec') or {}).get('slots', {}).get('skill')
    if search and skill:
        search += ' ' + digest(skill)
    fingerprint = digest([scope, key, obs_id])
    item = db.execute("""INSERT INTO memory_items VALUES(?,?,'answer',?,?,?,
        (SELECT revision FROM memory_state WHERE scope=?),'active',?,?,?,?,?)
        ON CONFLICT(scope,kind,fingerprint) DO UPDATE SET status='active',updated_at=excluded.updated_at
        RETURNING id""", (item, scope, event.family, event.scope_key, key, scope,
                          json.dumps(payload), search, fingerprint, stamp, stamp)).fetchone()[0]
    db.execute("INSERT OR IGNORE INTO memory_links VALUES(?,?,'supported_by',?)", (scope, item, obs_id))
    if search and fts:
        db.execute("INSERT INTO memory_fts VALUES(?,?,?,'',?,'')", (scope, item, event.family, search))


def compile_fact(db, scope, ref, fts):
    row = db.execute("SELECT * FROM profile_facts WHERE scope=? AND id=?", (scope, ref)).fetchone()
    retire(db, scope, 'fact:' + ref, now(), fts)
    if not row:
        return
    key, status, source = row['key'], row['status'], row['source_kind']
    authority = {'user_edit': 'user_confirmed', 'interview': 'user_confirmed', 'apply_profile': 'user_configured',
                 'finder': 'user_configured', 'resume': 'document_supported'}.get(source, 'external_untrusted')
    context = db.execute("SELECT payload FROM records WHERE scope=? AND kind='response_context' AND id=?",
                         (scope, ref)).fetchone() if key.startswith('application.response.') else None
    spec = QuestionSpec(**json.loads(context[0])) if context else None
    event = Observation(kind='decline' if status == 'declined' else 'answer', family=spec.family if spec else key,
                        scope_key=spec.scope_key if spec else 'candidate',
                        question_key=spec.question_key if spec else digest(key), question=dict(key=key, status=status, source=source),
                        authority=authority, permission='fact' if status == 'active' else 'none')
    obs_id = observe(db, scope, 'profile_fact', ref, row['updated_at'], event)
    if key.startswith('application.response.') and status == 'active':
        activate(db, scope, 'fact:' + ref, row['updated_at'], event, obs_id, {'fact_id': ref}, fts)


def compile_record(db, scope, kind, ref, fts):
    from .deck_answers import approval_keys
    row = db.execute('SELECT payload,created_at FROM records WHERE scope=? AND kind=? AND id=?',
                     (scope, kind, ref)).fetchone()
    if kind == 'apply_answer':
        retire(db, scope, ref, now(), fts)
    if not row:
        return
    payload, stamp = json.loads(row[0]), row[1]
    if kind == 'apply_answer' and payload.get('question') and payload.get('answer'):
        card = db.execute("SELECT payload FROM records WHERE scope=? AND kind='apply_card' AND id=?",
                          (scope, f"finder-{payload.get('finder_id')}")).fetchone()
        aliases = approval_keys(dict(payload, id=ref), json.loads(card[0]) if card else None)
        spec = QuestionSpec(**payload['spec']) if payload.get('spec') else None
        stamp = payload.get('approved_at') or stamp
        event = Observation(kind='approval', family=spec.family if spec else 'legacy',
                            scope_key=spec.scope_key if spec else ref, question_key=spec.question_key if spec else ref,
                            question={k:v for k,v in payload.items() if k != 'answer'}, value=payload['answer'],
                            authority='user_confirmed', permission='family' if aliases is not None else 'none')
        obs_id = observe(db, scope, kind, ref, stamp, event)
        if aliases is not None:
            activate(db, scope, ref, stamp, event, obs_id, dict(payload, id=ref, aliases=aliases, observation_id=obs_id), fts)
    elif kind == 'question_bank':
        observe(db, scope, kind, ref, stamp, Observation(kind='question', family='inventory', scope_key=ref,
                question_key=ref, question=payload, authority='external_untrusted'))
    elif kind == 'apply_card':
        for field in (payload.get('form') or {}).get('fields', []):
            answer = (payload.get('answers') or {}).get(field['id']) or {}
            observe(db, scope, kind, ref, stamp, Observation(kind='import', family='application.contextual',
                    scope_key=ref, question_key=digest(field), question=dict(field=field, source=answer.get('source')),
                    value=answer.get('value'), authority='user_authored' if answer.get('source') == 'job_answer'
                    else 'external_untrusted'))
    elif kind == 'journey_answers' and payload.get('origin') == 'user_confirmation':
        observe(db, scope, kind, ref, stamp, Observation(kind='import', family='journey', scope_key=ref,
                question_key=ref, question=payload, authority='user_confirmed', permission='job'))


def flush_memory(db):
    pending = db.execute('SELECT * FROM memory_pending ORDER BY scope,kind,ref').fetchall()
    if not pending:
        return
    fts = has_fts(db)
    db.execute("""INSERT INTO memory_state(scope,revision) SELECT DISTINCT scope,1 FROM memory_pending WHERE true
                  ON CONFLICT(scope) DO UPDATE SET revision=revision+1""")
    for scope, kind, ref in pending:
        if kind == 'profile_fact':
            compile_fact(db, scope, ref, fts)
        else:
            compile_record(db, scope, kind, ref, fts)
    db.execute('DELETE FROM memory_pending')
