"""Candidate-scoped backlog, guarded against concurrent writers by SQLite."""
import json
from dataclasses import asdict

from ..job_identity import canonical_posting
from ..research import company_tokens
from ..store import now
from .criteria import age_days


def company_key(name):
    return ''.join(company_tokens(name)).replace('_', '')


class Backlog:
    def __init__(self, store, scope):
        self.store, self.scope = store, scope
        with store.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS finder_jobs (
                    id INTEGER PRIMARY KEY, scope TEXT NOT NULL, run_id TEXT NOT NULL,
                    canonical_url TEXT NOT NULL, company_key TEXT NOT NULL, route TEXT NOT NULL,
                    posting TEXT NOT NULL, tier TEXT NOT NULL CHECK(tier IN ('fit','stretch')),
                    score INTEGER NOT NULL, reason TEXT NOT NULL, created_at TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'new' CHECK(status IN ('new','saved','skipped','applied')),
                    feedback TEXT CHECK(feedback IN ('yes','no')), note TEXT NOT NULL DEFAULT '',
                    UNIQUE(scope, canonical_url));
                CREATE UNIQUE INDEX IF NOT EXISTS finder_active_company ON finder_jobs(scope, company_key)
                    WHERE status IN ('new','saved','applied');
            """)

            db.execute('BEGIN IMMEDIATE')
            if 'assessment' not in {row['name'] for row in db.execute('PRAGMA table_info(finder_jobs)')}:
                db.execute('ALTER TABLE finder_jobs ADD COLUMN assessment TEXT')

    def known(self, db, key, company):
        row = db.execute("""SELECT canonical_url, status FROM finder_jobs WHERE scope=? AND (canonical_url=?
                            OR (company_key=? AND status IN ('new','saved','applied'))) LIMIT 1""",
                         (self.scope, key, company)).fetchone()
        if row:
            if row['canonical_url'] == key:
                return 'posting already recorded'
            return 'already applied to company' if row['status'] == 'applied' else 'company already in backlog'
        # The existing manual tracker keeps employer and URL in the frozen job snapshot.
        applied = db.execute("""SELECT json_extract(payload,'$.job.company'), json_extract(payload,'$.url')
            FROM records WHERE scope=? AND kind='application' AND
            (json_extract(payload,'$.submitted_at') IS NOT NULL OR
             json_extract(payload,'$.status') IN ('submitted','interview','offer','accepted','rejected'))""",
                             (self.scope,))
        if any(company_key(name or '') == company or canonical_posting(url) == key for name, url in applied):
            return 'already applied to posting or company'
        return None

    def contains(self, key, company):
        return self.duplicate_reason(key, company) is not None

    def duplicate_reason(self, key, company):
        with self.store.db() as db:
            return self.known(db, key, company)

    def save(self, run_id, job, judgment, key, company, rules=()):
        with self.store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            if self.known(db, key, company):
                return None
            cursor = db.execute("""INSERT INTO finder_jobs
                (scope,run_id,canonical_url,company_key,route,posting,tier,score,reason,created_at,assessment)
                VALUES (?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING RETURNING id""",
                                (self.scope, run_id, key, company, job.route, json.dumps(asdict(job)),
                                 judgment.tier, judgment.score, judgment.reason, now(), json.dumps(judgment.assessment(job, rules))))
            row = cursor.fetchone()
            return row[0] if row else None

    def save_position(self, run_id, job_id):
        # Committed integer IDs preserve insertion order even if another branch logs its event first.
        with self.store.db() as db:
            return db.execute('SELECT count(*) FROM finder_jobs WHERE scope=? AND run_id=? AND id<=?',
                              (self.scope, run_id, job_id)).fetchone()[0]

    def rank(self, criteria, today, *, trim=True):
        with self.store.db() as db:
            if trim:
                db.execute('BEGIN IMMEDIATE')
            rows = []
            for stored in db.execute("SELECT * FROM finder_jobs WHERE scope=? AND status IN ('new','saved')",
                                     (self.scope,)):
                row = dict(stored)
                row.update(json.loads(row.pop('posting')))
                assessment = row.pop('assessment')
                row.update(json.loads(assessment) if assessment else {
                    'summary': row['reason'], 'criteria_checks': [], 'mismatch_flag': None,
                    'employment_type': row.get('employment_type'), 'salary': row.get('salary')})
                age = age_days(row['posted_at'], today)
                freshness = max(0, 1 - age / 30) if age is not None and age >= 0 else 0
                row['rank_score'] = round(row['score'] + criteria.recency_bonus * freshness, 4)
                rows.append(row)
            rows.sort(key=lambda r: (-r['rank_score'], -r['score'], r['canonical_url']))
            overflow = [(r['id'],) for r in rows[criteria.backlog_cap:]]
            if trim:
                db.executemany("UPDATE finder_jobs SET status='skipped' WHERE id=?", overflow)
        return rows[:criteria.backlog_cap], [row[0] for row in overflow]

    def mark(self, job_id, feedback, note, status=None, *, backlog_only=False):
        with self.store.db() as db:
            row = db.execute("""UPDATE finder_jobs SET feedback=?,note=COALESCE(?,note),status=COALESCE(?,status)
                                WHERE scope=? AND id=? AND (?=0 OR status='new' OR status=?)""",
                             (feedback, note, status, self.scope, job_id, backlog_only, status))
            if not row.rowcount:
                raise ValueError('Unknown Finder job ID in this candidate scope')

    def agreement(self):
        with self.store.db() as db:
            total, agree = db.execute("""SELECT count(*), count(*) FILTER (WHERE feedback='yes')
                FROM finder_jobs WHERE scope=? AND feedback IS NOT NULL""", (self.scope,)).fetchone()
        return {'labels': total, 'agree': agree, 'agreement_pct': round(100 * agree / total, 1) if total else None}
