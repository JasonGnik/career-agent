"""Two physical SQLite stores. All access carries a server-owned candidate scope.

Cross-store writes use stable IDs and UPSERT so replay is safe. This is a local,
single-worker implementation, not a hosted authentication system.
"""
import json
import math
import re
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from .costs import check_daily_budget
from .models import Preferences
from .tracing import redact


def now():
    return datetime.now(timezone.utc).isoformat()


def ident():
    return uuid.uuid4().hex


def run_cleared(db, scope, run_id):
    return db.execute("""SELECT 1 FROM runs WHERE scope=? AND id=?
                         AND json_extract(payload,'$.cleared_at') IS NOT NULL""", (scope, run_id)).fetchone() is not None


class Store:
    def __init__(self, root: Path):
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.finder_schemas = {}
        self.app_path = root / "application.db"
        self.episode_path = root / "episodic.db"
        with self.db() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS records (
              scope TEXT NOT NULL, kind TEXT NOT NULL, id TEXT NOT NULL,
              payload TEXT NOT NULL, created_at TEXT NOT NULL,
              PRIMARY KEY(scope,kind,id));
            CREATE TABLE IF NOT EXISTS weekly_picks (
              scope TEXT NOT NULL, monday TEXT NOT NULL, finder_id INTEGER NOT NULL,
              PRIMARY KEY(scope, monday, finder_id));
            CREATE TABLE IF NOT EXISTS deck_reviews (
              scope TEXT NOT NULL, finder_id INTEGER NOT NULL, fingerprint TEXT NOT NULL,
              payload TEXT NOT NULL, PRIMARY KEY(scope,finder_id));
            CREATE TRIGGER IF NOT EXISTS discard_review AFTER DELETE ON records
              WHEN OLD.kind='apply_card' BEGIN
              DELETE FROM deck_reviews WHERE scope=OLD.scope AND finder_id=json_extract(OLD.payload,'$.finder_id');
              END;
            CREATE TABLE IF NOT EXISTS discovered_boards (
              scope TEXT NOT NULL, ats TEXT NOT NULL, board TEXT COLLATE NOCASE NOT NULL, eu INTEGER NOT NULL,
              first_seen TEXT NOT NULL, source_posting TEXT NOT NULL,
              PRIMARY KEY(scope,ats,board,eu));
            CREATE TABLE IF NOT EXISTS profile_facts (
              id TEXT PRIMARY KEY, scope TEXT NOT NULL, category TEXT NOT NULL, key TEXT NOT NULL,
              value TEXT NOT NULL, source_kind TEXT NOT NULL, source_ref TEXT NOT NULL,
              quote TEXT NOT NULL, confidence REAL NOT NULL CHECK(confidence BETWEEN 0 AND 1),
              status TEXT NOT NULL CHECK(status IN ('active','superseded','conflict','declined')),
              created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS profile_fact_path ON profile_facts(scope, key, status);
            CREATE TABLE IF NOT EXISTS runs (
              id TEXT PRIMARY KEY, scope TEXT NOT NULL, status TEXT NOT NULL,
              payload TEXT NOT NULL, created_at TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS run_queue ON runs(status,created_at);
            CREATE TABLE IF NOT EXISTS events (
              id INTEGER PRIMARY KEY AUTOINCREMENT, scope TEXT NOT NULL,
              run_id TEXT NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL, created_at TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS run_events ON events(scope,run_id,id);
            CREATE INDEX IF NOT EXISTS usage_period ON events(scope,created_at,run_id)
              WHERE kind IN ('model_request','usage');
            CREATE TABLE IF NOT EXISTS charges (
              id TEXT PRIMARY KEY, scope TEXT NOT NULL, run_id TEXT NOT NULL,
              reserved REAL NOT NULL, actual REAL, created_at TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS daily_charges ON charges(scope,created_at);
            CREATE TABLE IF NOT EXISTS experiment_budget (
              id INTEGER PRIMARY KEY CHECK (id=1), cap_usd REAL NOT NULL,
              baseline_rowid INTEGER NOT NULL, baseline_usd REAL NOT NULL,
              created_at TEXT NOT NULL, paused_reason TEXT);
            ''')
            from .profile_facts import migrate_application_profiles
            migrate_application_profiles(db)
        with self.db(episodes=True) as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS episodes (
              id TEXT NOT NULL, scope TEXT NOT NULL, agent TEXT NOT NULL,
              summary TEXT NOT NULL, details TEXT NOT NULL, created_at TEXT NOT NULL,
              PRIMARY KEY(scope,id));
            ''')

    @contextmanager
    def db(self, episodes=False):
        path = self.episode_path if episodes else self.app_path
        conn = sqlite3.connect(path.absolute(), timeout=15, uri=True)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def put(self, scope, kind, id, payload):
        if kind == 'application_profile' and id == 'current':
            from .profile_facts import save_compatibility_profile
            save_compatibility_profile(self, scope, payload, supplied_only=True)
            return {'id': id, **payload}
        with self.db() as db:
            db.execute("INSERT INTO records VALUES (?,?,?,?,?) ON CONFLICT(scope,kind,id) DO UPDATE SET payload=excluded.payload",
                       (scope, kind, id, json.dumps(payload), now()))
        return {"id": id, **payload}

    def get(self, scope, kind, id):
        with self.db() as db:
            row = db.execute("SELECT * FROM records WHERE scope=? AND kind=? AND id=?", (scope, kind, id)).fetchone()
        return {"id": row["id"], **json.loads(row["payload"]), "created_at": row["created_at"]} if row else None

    def all(self, scope, kind):
        with self.db() as db:
            rows = db.execute("SELECT * FROM records WHERE scope=? AND kind=? ORDER BY created_at DESC", (scope, kind)).fetchall()
        return [{"id": r["id"], **json.loads(r["payload"]), "created_at": r["created_at"]} for r in rows]

    def assert_job_usable(self, scope, job):
        """A later source-quality block also applies to queued/frozen handoffs."""
        current = self.get(scope, 'job', job.get('id', ''))
        if job.get('review_status') == 'blocked' or (current and current.get('review_status') == 'blocked'):
            raise ValueError('Job source is blocked by quality review; inspect its identity evidence before preparing materials or research')

    def remove(self, scope, kind, id):
        with self.db() as db:
            db.execute("DELETE FROM records WHERE scope=? AND kind=? AND id=?", (scope, kind, id))

    def preferences(self, scope):
        saved = self.get(scope, "settings", "preferences") or {}
        return Preferences.model_validate({k: v for k, v in saved.items() if k in Preferences.model_fields}).model_dump()

    def snapshot(self, scope, agent="opportunity"):
        # Immutable per-run inputs; never let a subsequent profile edit rewrite a trace.
        return {"preferences": self.preferences(scope), "facts": self.all(scope, "fact"),
                "documents": self.all(scope, "document")[:1],
                "agent_facts": [f for f in self.all(scope, "agent_fact") if f.get("agent") == agent][:10], "procedures": self.active_procedures(scope, agent)[:10]}

    def discovery_snapshot(self, scope):
        # Discovery has no need to copy biography or resume text into a run.
        from .learning import feedback_memories, active_feedback
        feedback = feedback_memories(self, scope)
        return {"preferences": self.preferences(scope), **({'feedback_memories': feedback, 'feedback_records': active_feedback(self, scope)} if feedback else {})}

    def episode(self, scope, id, summary, details, agent="opportunity"):
        with self.db(episodes=True) as db:
            changed = db.execute("INSERT INTO episodes VALUES (?,?,?,?,?,?) ON CONFLICT(scope,id) DO UPDATE SET summary=excluded.summary,details=excluded.details WHERE episodes.agent=excluded.agent",
                       (id, scope, agent, summary, json.dumps(details), now()))
            if changed.rowcount != 1:
                raise ValueError("Episode ID already belongs to another agent in this scope")

    def episodes(self, scope, agent="opportunity"):
        with self.db(episodes=True) as db:
            rows = db.execute("SELECT * FROM episodes WHERE scope=? AND agent=? ORDER BY created_at DESC LIMIT 50", (scope, agent)).fetchall()
        return [{**dict(r), "details": json.loads(r["details"])} for r in rows]

    def active_procedures(self, scope, agent):
        # Missing status is legacy/unreviewed, never an implicit release.
        return [p for p in self.all(scope, "procedure")
                if p.get("agent") == agent and p.get("status") == "active"]

    def search_episodes(self, scope, agent="opportunity", query="", limit=5, *, predicate=None):
        """Match the full scoped archive before limiting, including details.

        Caller eligibility filters also run before the result limit.
        """
        if not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ValueError("Episode search limit must be 1–100")
        words = set(re.findall(r"\w+", query.casefold()))
        if not words:
            return []
        with self.db(episodes=True) as db:
            db.create_function("memory_match", 1, lambda value: bool(words.intersection(re.findall(r"\w+", value.casefold()))))
            rows = db.execute("""SELECT * FROM episodes WHERE scope=? AND agent=?
                AND memory_match(summary || ' ' || details) ORDER BY created_at DESC,id DESC""", (scope, agent))
            result = []
            for r in rows:
                item = {**dict(r), "details": json.loads(r["details"])}
                if predicate is None or predicate(item):
                    result.append(item)
                if len(result) == limit:
                    break
        return result

    def enqueue(self, scope, request):
        id = ident()
        payload = {**request, "snapshot": self.discovery_snapshot(scope), "result_type": "discovery", "agent": "opportunity", "harness_version": "opportunity-v0.13",
                   "summary": "Waiting for the local worker", "assessments": []}
        with self.db() as db:
            # Prevent repeated clicks / concurrent requests from duplicating work.
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT id FROM runs WHERE scope=? AND status IN ('queued','running') AND COALESCE(json_extract(payload,'$.agent'),'opportunity')='opportunity'", (scope,)).fetchone()
            if existing:
                return existing["id"]
            db.execute("INSERT INTO runs VALUES (?,?,?,?,?)", (id, scope, "queued", json.dumps(payload), now()))
        return id

    def enqueue_research(self, scope, job, agents, *, refresh=False, parent_run_id=None, create=True):
        """Queue one selected job's specialists atomically; repeated clicks reuse work."""
        self.assert_job_usable(scope, job)
        if not agents or any(a not in ('company', 'recruiter') for a in agents):
            raise ValueError('Choose company or recruiter research')
        workflow_id = ident()
        ids = {}
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            for agent in ('company', 'recruiter'):
                if agent not in agents:
                    continue
                existing = db.execute("""SELECT id,status,payload,created_at FROM runs WHERE scope=?
                    AND json_extract(payload,'$.agent')=? AND json_extract(payload,'$.job.id')=?
                    AND status IN ('queued','running','completed') ORDER BY created_at DESC""",
                    (scope, agent, job['id'])).fetchall()
                def same_job(prior):
                    fields = ('id', 'title', 'company', 'company_url', 'url', 'description', 'availability')
                    return all(prior.get(k) == job.get(k) for k in fields)
                reuse = next((r for r in existing if r['status'] in ('queued', 'running')
                              and same_job(json.loads(r['payload']).get('job', {}))), None)
                def fresh_report(row):
                    try:
                        payload = json.loads(row['payload'])
                        stamp = (payload.get('report') or {}).get('checked_at') or row['created_at']
                        age = (datetime.now(timezone.utc) - datetime.fromisoformat(stamp)).total_seconds()
                        return 0 <= age < 7 * 86400
                    except (ValueError, TypeError):
                        return False
                if not reuse and not refresh:
                    reuse = next((r for r in existing if r['status'] == 'completed'
                                  and same_job(json.loads(r['payload']).get('job', {}))
                                  and fresh_report(r)), None)
                if reuse:
                    ids[agent] = reuse['id']
                    continue
                if not create:
                    return None
                company_dependency = ids.get('company') if agent == 'recruiter' else None
                if agent == 'recruiter' and not company_dependency:
                    # A recruiter-only request can reuse an earlier company run,
                    # but only for this exact immutable job snapshot.
                    company_runs = db.execute("""SELECT id,payload FROM runs WHERE scope=?
                        AND json_extract(payload,'$.agent')='company'
                        AND json_extract(payload,'$.job.id')=?
                        AND status IN ('queued','running','completed','partial') ORDER BY created_at DESC""",
                        (scope, job['id'])).fetchall()
                    company_dependency = next((r['id'] for r in company_runs
                                               if json.loads(r['payload']).get('job') == job), None)
                rid = ident()
                payload = {'mode': 'anthropic', 'source': 'web', 'agent': agent,
                    'harness_version': f'{agent}-v0.1', 'result_type': 'research',
                    'job': job, 'snapshot': {'job': job}, 'jobs': [], 'assessments': [],
                    'workflow_id': workflow_id, 'parent_run_id': parent_run_id,
                    'depends_on': company_dependency,
                    'summary': 'Waiting for the shared research worker'}
                db.execute('INSERT INTO runs VALUES (?,?,?,?,?)', (rid, scope, 'queued', json.dumps(payload), now()))
                ids[agent] = rid
        return ids

    def claim(self, *, priority_only=False, skip_fills=False):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            experiment = self._experiment_state(db)
            paused = experiment and (experiment['status'] == 'paused' or experiment['remaining_usd'] <= 0)
            if paused:
                # A Finder submitted just before the pause still needs a terminal UI status.
                db.execute("""UPDATE runs SET status='partial', payload=json_set(payload, '$.summary', ?)
                    WHERE status='queued' AND json_extract(payload,'$.agent')='finder'""",
                    ('The shared spending allowance was paused or exhausted before the search started.',))
            rows = db.execute("""SELECT * FROM runs WHERE status='queued'
                AND coalesce(json_extract(payload,'$.retry_at'),'')<=?
                AND (?=0 OR json_extract(payload,'$.priority')=1)
                ORDER BY coalesce(json_extract(payload,'$.priority'),0) DESC, created_at,id""",
                (now(), priority_only)).fetchall()
            for row in rows:
                payload = json.loads(row['payload'])
                if skip_fills and payload.get('agent') == 'apply_deck' and payload.get('stage') == 'fill':
                    continue
                if paused and payload.get('agent') != 'apply_deck':
                    continue  # Deck browser work is free; metered prep independently enforces the cap.
                # Explicit application workflows own their runs; the daemon must
                # never drain these checkpoints after their bounded runner exits.
                if payload.get('journey_id'):
                    continue
                if payload.get('parent_run_id'):
                    owner = db.execute('SELECT payload FROM runs WHERE scope=? AND id=?',
                                       (row['scope'], payload['parent_run_id'])).fetchone()
                    if owner and json.loads(owner['payload']).get('journey_id'):
                        continue
                dependency = payload.get('depends_on')
                if dependency:
                    parent = db.execute('SELECT status,payload FROM runs WHERE scope=? AND id=?',
                                        (row['scope'], dependency)).fetchone()
                    if parent and parent['status'] in ('queued', 'running'):
                        continue
                    if parent:
                        payload['company_report'] = json.loads(parent['payload']).get('report')
                        payload['company_run_status'] = parent['status']
                db.execute("UPDATE runs SET status='running',payload=? WHERE id=?", (json.dumps(payload), row['id']))
                return {**dict(row), 'payload': payload}
        return None

    def finish(self, scope, id, status, updates):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT payload FROM runs WHERE scope=? AND id=?", (scope, id)).fetchone()
            if not row:
                raise ValueError("Run not found")
            payload = {**json.loads(row["payload"]), **updates}
            db.execute("""UPDATE runs SET status=?,payload=? WHERE scope=? AND id=?
                          AND json_extract(payload,'$.cleared_at') IS NULL""",
                       (status, json.dumps(payload), scope, id))

    def recover(self):
        # Single worker only. Uncertain paid calls are not replayed automatically.
        with self.db() as db:
            # Journey checkpoints belong to their explicit runner, including its
            # writing children. Startup recovery must never mutate those runs.
            db.execute("""UPDATE runs SET status='interrupted' WHERE status='running'
                AND json_extract(payload,'$.journey_id') IS NULL
                AND NOT EXISTS (
                    SELECT 1 FROM runs AS parent
                    WHERE parent.id=json_extract(runs.payload,'$.parent_run_id')
                    AND parent.scope=runs.scope
                    AND json_extract(parent.payload,'$.journey_id') IS NOT NULL
                )""")

            # A crashed browser may already have dispatched. Never replay an accepted card.
            from .apply_deck import _card, transition
            from .receipts import save_receipt
            from .deck_intake import private_apply_path
            from .autonomy import ACTIVE_FILL
            for row in db.execute("""SELECT * FROM runs WHERE status='interrupted'
                    AND json_extract(payload,'$.cleared_at') IS NULL
                    AND json_extract(payload,'$.agent')='apply_deck'"""):
                task = json.loads(row['payload'])
                card = _card(db, row['scope'], task['finder_id'])
                if row['id'] in (card.get('prep_run_id'), card.get('apply_run_id')) and card['status'] in (
                        'preparing', *ACTIVE_FILL):
                    status = 'needs_manual'
                    reason = 'Worker interrupted. Review the employer state.'
                    if task['stage'] == 'fill':
                        if card.get('authorized_submit'):
                            status = 'submission_unconfirmed'
                            reason = 'Worker interrupted during a live attempt. Check for an employer receipt before taking further action.'
                        try:
                            shot = private_apply_path(self, 'submission-receipts', row['id'] + '.png')
                        except ValueError:
                            shot = None
                        save_receipt(db, row['scope'], card, dict(reason=reason, screenshot=bool(shot)), status, shot)
                    transition(db, row['scope'], card, status, reason=reason)

    def get_run(self, scope, run_id):
        with self.db() as db:
            row = db.execute("SELECT * FROM runs WHERE scope=? AND id=?", (scope, run_id)).fetchone()
        if row:
            return {**json.loads(row["payload"]), "id":row["id"], "status":row["status"], "created_at":row["created_at"]}

    def runs(self, scope):
        with self.db() as db:
            rows = db.execute("SELECT * FROM runs WHERE scope=? ORDER BY created_at DESC", (scope,)).fetchall()
        return [{"id": r["id"], "status": r["status"], "created_at": r["created_at"], **json.loads(r["payload"])} for r in rows]

    def event(self, scope, run_id, kind, payload):
        with self.db() as db:
            db.execute("INSERT INTO events(scope,run_id,kind,payload,created_at) VALUES (?,?,?,?,?)", (scope, run_id, kind, json.dumps(redact(payload)), now()))

    def events(self, scope, run_id):
        with self.db() as db:
            rows = db.execute("SELECT * FROM events WHERE scope=? AND run_id=? ORDER BY id", (scope, run_id)).fetchall()
        return [{**dict(r), "payload": json.loads(r["payload"])} for r in rows]

    def usage(self, scope):
        with self.db() as db:
            r = db.execute("SELECT COALESCE(SUM(actual),0) actual, COALESCE(SUM(CASE WHEN actual IS NULL THEN reserved ELSE 0 END),0) held FROM charges WHERE scope=?", (scope,)).fetchone()
        return dict(r)

    def run_cost(self, scope, run_id):
        with self.db() as db:
            rows = db.execute("SELECT id,reserved,actual,created_at FROM charges WHERE scope=? AND run_id=? ORDER BY created_at,id", (scope, run_id)).fetchall()
            stages = db.execute("""SELECT json_extract(payload,'$.charge_id'),
                                 COALESCE(json_extract(payload,'$.application_stage'),json_extract(payload,'$.tool')),
                                 json_extract(payload,'$.stage') FROM events
                                 WHERE scope=? AND run_id=? AND kind='request_started'""", (scope, run_id)).fetchall()
        names = {charge: tool or stage for charge, tool, stage in stages}
        breakdown = {}
        charges = [dict(r) for r in rows]
        for charge in charges:
            stage = names.get(charge['id'], 'other')
            row = breakdown.setdefault(stage, dict(usd=0., held_usd=0.))
            if charge['actual'] is None:
                row['held_usd'] += charge['reserved']
            else:
                row['usd'] += charge['actual']
        return {"stages": breakdown, "estimated_usd": sum(r['actual'] or 0 for r in charges),
                "reserved_usd": sum(r['reserved'] for r in charges if r['actual'] is None),
                "unsettled_calls": sum(r['actual'] is None for r in charges), "charges": charges}

    @staticmethod
    def _positive_money(value):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            raise ValueError("Spending amounts and caps must be finite positive numbers")
        return float(value)

    @staticmethod
    def _experiment_state(db):
        budget = db.execute("SELECT * FROM experiment_budget WHERE id=1").fetchone()
        if not budget:
            return None
        usage = db.execute("""SELECT COALESCE(SUM(actual),0) actual,
            COALESCE(SUM(CASE WHEN actual IS NULL THEN reserved ELSE 0 END),0) held,
            SUM(CASE WHEN actual IS NULL THEN 1 ELSE 0 END) uncertain
            FROM charges WHERE rowid>?""", (budget['baseline_rowid'],)).fetchone()
        committed = usage['actual'] + usage['held']
        return {'cap_usd': budget['cap_usd'], 'baseline_usd': budget['baseline_usd'],
                'created_at': budget['created_at'], 'actual_usd': usage['actual'],
                'reserved_usd': usage['held'], 'committed_usd': committed,
                'remaining_usd': max(0, budget['cap_usd'] - committed),
                'unsettled_calls': usage['uncertain'] or 0,
                'status': 'paused' if budget['paused_reason'] else 'active',
                'paused_reason': budget['paused_reason']}

    def start_experiment_budget(self, amount=1):
        """Explicit one-time allowance. Repeating it resumes the same ledger,
        never resets spend or increases the cap. No automatic renewal endpoint.
        """
        amount = self._positive_money(amount)
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            current = self._experiment_state(db)
            if current:
                if not math.isclose(current['cap_usd'], amount, rel_tol=0, abs_tol=1e-12):
                    raise ValueError("Experiment allowance already exists; cannot reset or change its cap")
                return current
            if db.execute("SELECT 1 FROM charges WHERE actual IS NULL LIMIT 1").fetchone():
                raise ValueError("Resolve prior unsettled charges before starting an experiment allowance")
            baseline = db.execute("SELECT COALESCE(MAX(rowid),0), COALESCE(SUM(actual),0) FROM charges").fetchone()
            db.execute("INSERT INTO experiment_budget VALUES (1,?,?,?,?,NULL)",
                       (amount, baseline[0], baseline[1], now()))
            return self._experiment_state(db)

    def experiment_budget(self):
        with self.db() as db:
            state = self._experiment_state(db)
            authorization = db.execute("SELECT payload FROM records WHERE scope='__installation__' AND kind='budget_authorization' ORDER BY created_at DESC LIMIT 1").fetchone()
            if state and authorization:
                latest = json.loads(authorization['payload'])
                actual = max(0, state['actual_usd'] - latest['baseline_actual_usd'])
                state['current_milestone'] = {'authorization_id': latest['authorization_id'],
                    'authorized_usd': latest['additional_usd'], 'actual_usd': actual,
                    'remaining_usd': max(0, latest['additional_usd'] - actual - state['reserved_usd'])}
            return state

    def authorize_milestone(self, authorization_id, additional_usd, reason):
        """Explicit operator authorization, idempotent and audited. Never resets history.

        New cap is settled experiment spend plus the new allowance; old unused funds
        are not silently added. Existing uncertain charges remain reserved against the new allowance.
        This deliberately has no public HTTP endpoint.
        """
        additional_usd = self._positive_money(additional_usd)
        if not authorization_id or not reason.strip():
            raise ValueError('An authorization ID and reason are required')
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            old = db.execute("SELECT payload FROM records WHERE scope='__installation__' AND kind='budget_authorization' AND id=?", (authorization_id,)).fetchone()
            if old:
                saved = json.loads(old['payload'])
                if saved['additional_usd'] != additional_usd:
                    raise ValueError('Authorization cannot be changed')
                return saved
            state = self._experiment_state(db)
            if not state:
                raise ValueError('Initialize the spending ledger before authorization')
            if state.get('paused_reason') == 'Reported charge exceeded reservation; pricing review required':
                raise ValueError('Review pricing before authorizing more spending')
            if db.execute("SELECT 1 FROM runs WHERE status='running' LIMIT 1").fetchone():
                raise ValueError('Wait for active work before changing milestone allowance')
            cap = state['actual_usd'] + additional_usd
            payload = {'authorization_id': authorization_id, 'additional_usd': additional_usd,
                       'baseline_actual_usd': state['actual_usd'], 'previous_cap_usd': state['cap_usd'],
                       'cap_usd': cap, 'reason': reason, 'authorized_at': now()}
            db.execute('UPDATE experiment_budget SET cap_usd=?, paused_reason=NULL WHERE id=1', (cap,))
            db.execute('INSERT INTO records VALUES (?,?,?,?,?)',
                       ('__installation__', 'budget_authorization', authorization_id, json.dumps(payload), now()))
            return payload

    def pause_experiment_budget(self, reason):
        """Pause the allowance without releasing uncertain charges or renewing it."""
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("A budget pause needs a reason")
        with self.db() as db:
            db.execute("UPDATE experiment_budget SET paused_reason=COALESCE(paused_reason,?) WHERE id=1",
                       (reason[:300],))

    def check_daily_cap(self, scope):
        with self.db() as db:
            check_daily_budget(db, scope, now())

    def reserve(self, scope, run_id, amount, total_cap, run_cap):
        amount, total_cap, run_cap = map(self._positive_money, (amount, total_cap, run_cap))
        id = ident()
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if run_cleared(db, scope, run_id):
                raise ValueError("Run cleared. No paid request sent.")
            stamp = now()
            check_daily_budget(db, scope, stamp, amount)
            # Every provider and every candidate shares this installation ledger.
            total = db.execute("SELECT COALESCE(SUM(COALESCE(actual,reserved)),0) FROM charges").fetchone()[0]
            run = db.execute("SELECT COALESCE(SUM(COALESCE(actual,reserved)),0) FROM charges WHERE run_id=?", (run_id,)).fetchone()[0]
            experiment = self._experiment_state(db)
            if experiment:
                if experiment['status'] == 'paused':
                    raise ValueError("Experiment budget paused; no paid request sent")
                if experiment['committed_usd'] + amount > experiment['cap_usd']:
                    raise ValueError("Shared experiment spending cap reached; no paid request sent")
            if total + amount > total_cap or run + amount > run_cap:
                raise ValueError("Spending cap reached; no paid request sent")
            db.execute("INSERT INTO charges VALUES (?,?,?,?,?,?)", (id, scope, run_id, amount, None, stamp))
        return id

    def settle(self, scope, charge_id, actual, *, answer_usage=None):
        if isinstance(actual, bool) or not isinstance(actual, (int, float)) or not math.isfinite(actual) or actual < 0:
            raise ValueError("Actual cost must be a finite nonnegative number; reservation retained")
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            charge = db.execute("SELECT * FROM charges WHERE scope=? AND id=?", (scope, charge_id)).fetchone()
            if not charge:
                raise ValueError("Charge not found in this scope")
            if charge['actual'] is not None:
                if charge['actual'] != actual:
                    raise ValueError("Settled charges cannot be rewritten")
                return
            db.execute("UPDATE charges SET actual=? WHERE scope=? AND id=?", (actual, scope, charge_id))
            if answer_usage is not None:
                payload = dict(answer_usage, charge_id=charge_id)
                db.execute("INSERT INTO events(scope,run_id,kind,payload,created_at) VALUES (?,?,?,?,?)",
                           (scope, charge['run_id'], 'answer_usage', json.dumps(redact(payload)), now()))
            if actual > charge['reserved']:
                db.execute("UPDATE experiment_budget SET paused_reason=COALESCE(paused_reason,?) WHERE id=1",
                           ("Reported charge exceeded reservation; pricing review required",))
