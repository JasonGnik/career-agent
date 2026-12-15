"""Candidate-scoped backlog, guarded against concurrent writers by SQLite."""
import json
import time
from dataclasses import asdict
from collections import Counter, defaultdict
from datetime import datetime, timezone

import httpx

from ..job_identity import canonical_posting
from ..store import now
from .levels import posting_level
from .criteria import decide, record, source_rejection, NOTE_LIMIT, age_days, display_location, within_window
from .employer_url import demo_board, destination
from .job_key import company_slug, job_key
from .ranking import record_feedback, review_score, review_sort_key, signals
from .model import Scores, verdict_band
from .profile import profile_summary, ranking_profile

SEEN = 'already considered in this run'
LISTED = 'already in your list'
COMPANY_LISTED = 'already have a role at this company in your list'
APPLIED = 'already applied to this posting'
COMPANY_APPLIED = 'already applied at this company'
SKIPPED = 'previously skipped this posting'


def skip_label(reason):
    # Old events did not distinguish an exact posting match from a submitted-company match.
    return {'posting already seen in this run': SEEN, 'company already in backlog': COMPANY_LISTED,
            'posting already recorded': 'previously recorded this posting', 'already applied to company': COMPANY_APPLIED,
            'already applied to posting or company': COMPANY_APPLIED,
            'concurrent backlog insert or application': 'already considered'}.get(reason, reason)



def company_key(name):
    return company_slug(name)


def rejected_ids(db, scope):
    """A prior user rejection covers alternate listings of the same requisition."""
    return {row[0] for row in db.execute("""
        SELECT f.id FROM finder_jobs rejected JOIN finder_jobs f
          ON f.scope=rejected.scope AND (f.id=rejected.id OR
             f.canonical_url=rejected.employer_key OR f.employer_key=rejected.canonical_url OR
             f.employer_key=nullif(rejected.employer_key,''))
        WHERE rejected.scope=? AND rejected.status='skipped' AND rejected.feedback='no'""", (scope,))}



def visible_job_ids(db, scope, *, include_history=False):
    """Keep one reviewable row per resolved requisition without deleting feedback or tracker history."""
    seen, ids = set(), set()
    rows = db.execute("""SELECT id,status,employer_key,json_extract(posting,'$.company') AS company,
        json_extract(posting,'$.company_token') AS token,
        coalesce(json_extract(posting,'$.employer_url'),json_extract(posting,'$.url')) AS url
        FROM finder_jobs f WHERE scope=? AND (status!='skipped' OR ?)
        ORDER BY status='applied' DESC, status='skipped', EXISTS(SELECT 1 FROM records r WHERE r.scope=f.scope
        AND r.kind='apply_card' AND r.id='finder-'||f.id) DESC, status='saved' DESC, id""", (scope, include_history))
    for row in rows:
        key = row['employer_key']
        if (key and key in seen) or demo_board(row['company'],row['token'],row['url']):
            continue
        seen.add(key)
        if include_history or row['status'] != 'applied':
            ids.add(row['id'])
    return ids if include_history else ids - rejected_ids(db, scope)


def review_decision(posting, criteria, today, profile):
    job = record(posting)
    decision = decide(job, criteria, today, profile)
    excluded = source_rejection(job, criteria, today) or ((criteria.target_roles or criteria.rule_profile) and decision.cut)
    return decision, bool(excluded)


def company_tags(db, scope, enabled):
    batches = Counter()
    history = defaultdict(lambda: defaultdict(dict))
    jobs = {}
    for row in db.execute("""SELECT id, run_id, normalized_company, status, feedback,
            coalesce(feedback_at,created_at),json_extract(posting,'$.company')
            FROM finder_jobs WHERE scope=?""", (scope,)):
        job_id, batch, key, status, feedback, stamp, name = row
        key = key or company_key(name)
        jobs[job_id] = (batch, key, name)
        batches[batch, key] += 1
        action = 'declined' if feedback == 'no' else status if status in ('saved', 'applied') else 'seen'
        if key and action + '_before' in enabled:
            visits = history[key][action]
            ref = batch if action == 'seen' else job_id
            visits[ref] = max(stamp, visits.get(ref, ''))
    for row in db.execute("SELECT payload FROM records WHERE scope=? AND kind='application'", (scope,)):
        app = json.loads(row[0])
        key = company_key((app.get('job') or {}).get('company', ''))
        stamp = app.get('submitted_at')
        if not stamp and app.get('status') in ('submitted', 'applied', 'interview', 'offer', 'accepted', 'rejected'):
            stamp = app.get('updated_at') or app.get('created_at')
        if key and stamp and 'applied_before' in enabled:
            visits = history[key]['applied']
            ref = app.get('finder_id') or app.get('id')
            visits[ref] = max(stamp, visits.get(ref, ''))
    tags = {}
    for job_id, (batch, key, name) in jobs.items():
        labels = []
        for action, visits in history[key].items():
            current = batch if action == 'seen' else job_id
            stamp = max((day for ref, day in visits.items() if ref != current), default=None)
            if not stamp:
                continue
            verb = 'Applied to' if action == 'applied' else action.title()
            try:
                day = datetime.fromisoformat(stamp).strftime(' %b %-d')
            except ValueError:
                day = ''
            labels.append(f'{verb} {name}{day}')
        n = batches[batch, key] - 1
        if key and n and 'other_roles_in_batch' in enabled:
            labels.append(f"{n} other {name} role{'s' if n > 1 else ''} in this batch")
        tags[job_id] = labels
    return tags


class Backlog:
    def __init__(self, store, scope, *, skip=('seen', 'declined', 'applied')):
        self.store, self.scope = store, scope
        self.skip = set(skip)
        with store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            columns = {row['name']: row for row in db.execute('PRAGMA table_info(finder_jobs)')}
            migrate = 'tier' in columns and columns['tier']['notnull']
            if migrate:
                db.execute('ALTER TABLE finder_jobs RENAME TO finder_jobs_legacy')
            db.execute("""CREATE TABLE IF NOT EXISTS finder_jobs (
                id INTEGER PRIMARY KEY, scope TEXT NOT NULL, run_id TEXT NOT NULL,
                canonical_url TEXT NOT NULL, company_key TEXT NOT NULL, route TEXT NOT NULL,
                posting TEXT NOT NULL, tier TEXT, score INTEGER, reason TEXT, created_at TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'new' CHECK(status IN ('new','saved','skipped','applied')),
                feedback TEXT CHECK(feedback IN ('yes','no')), note TEXT NOT NULL DEFAULT '',
                assessment TEXT, job_key TEXT, normalized_company TEXT,
                technical INTEGER, experience INTEGER, behavioral INTEGER, career INTEGER,
                overall REAL, strengths TEXT, gaps TEXT, UNIQUE(scope, canonical_url))""")
            if migrate:
                names = ','.join(columns)
                db.execute(f'INSERT INTO finder_jobs ({names}) SELECT {names} FROM finder_jobs_legacy')
                db.execute('DROP TABLE finder_jobs_legacy')
            elif columns:
                for name in ('assessment', 'job_key', 'normalized_company'):
                    if name not in columns:
                        db.execute(f'ALTER TABLE finder_jobs ADD COLUMN {name} TEXT')
            db.execute('CREATE INDEX IF NOT EXISTS finder_job_key ON finder_jobs(scope,job_key)')
            db.execute('CREATE INDEX IF NOT EXISTS finder_normalized_company ON finder_jobs(scope,normalized_company)')
            if 'employer_key' not in columns or migrate:
                db.execute('ALTER TABLE finder_jobs ADD COLUMN employer_key TEXT')
                for row in db.execute('SELECT id, posting FROM finder_jobs'):
                    job = json.loads(row['posting'])
                    key = canonical_posting(job.get('employer_url') or job['url'])
                    db.execute('UPDATE finder_jobs SET employer_key=? WHERE id=?', (key,row['id']))
            db.execute('CREATE INDEX IF NOT EXISTS finder_employer_key ON finder_jobs(scope,employer_key)')
            if 'feedback_at' not in columns:
                db.execute('ALTER TABLE finder_jobs ADD COLUMN feedback_at TEXT')
            if migrate or 'feedback_at' not in columns or 'job_key' not in columns or 'normalized_company' not in columns:
                for row in db.execute('SELECT id, posting FROM finder_jobs'):
                    job = json.loads(row['posting'])
                    identity = job_key(job['company'], job['title'], job['url'], job.get('provider_id', ''))
                    db.execute('UPDATE finder_jobs SET job_key=?,normalized_company=? WHERE id=?',
                               (identity, company_key(job['company']), row['id']))

            if db.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name='finder_active_company'").fetchone():
                db.execute('DROP INDEX finder_active_company')
                self.restore_trimmed(db, datetime.now(timezone.utc))

    def restore_trimmed(self, db, today):
        """Only undo score-based overflow documented by the old worker, in the same migration transaction."""
        from ..ats_schema import parse_deck_posting
        from .criteria import rejection
        from .preferences import eligibility, load_preferences
        from .queue import engine_criteria, saved_settings

        rows = db.execute("""SELECT DISTINCT f.scope,f.id,f.posting FROM events e, json_each(e.payload,'$.trimmed') t
            JOIN finder_jobs f ON f.scope=e.scope AND f.id=t.value
            WHERE e.kind='finder_rank' AND f.status='skipped' AND f.feedback IS NULL AND f.note=''
            AND NOT EXISTS (SELECT 1 FROM records r WHERE r.scope=f.scope AND r.kind='eval_label'
                AND r.id=cast(f.id AS TEXT) AND json_extract(r.payload,'$.label')='no')""").fetchall()
        settings = {}
        for scope, job_id, raw in rows:
            posting = json.loads(raw)
            if not within_window(posting.get('posted_at'), 30, today):
                continue
            if scope not in settings:
                settings[scope] = engine_criteria(saved_settings(self.store, scope)), load_preferences(self.store, scope)
            criteria, preferences = settings[scope]
            job = record(posting)
            if (criteria.target_roles and rejection(job, criteria, today)) or eligibility(job, preferences, criteria.rule_profile)[0]:
                continue
            if criteria.auto_apply_only and not parse_deck_posting(posting.get('employer_url') or job.url):
                continue
            db.execute("UPDATE finder_jobs SET status='new' WHERE id=?", (job_id,))

    def archive_expired(self, criteria, today):
        days = criteria.posted_within_days
        if days is None:
            return
        with self.store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            rows = db.execute("""SELECT id,json_extract(posting,'$.posted_at') FROM finder_jobs f
                WHERE scope=? AND status='new' AND feedback IS NULL AND NOT EXISTS (
                SELECT 1 FROM records r WHERE r.scope=f.scope AND r.kind='apply_card' AND r.id='finder-'||f.id)""",
                              (self.scope,))
            expired = [(job_id,) for job_id, posted in rows if (age_days(posted, today) or 0) > days]
            db.executemany("UPDATE finder_jobs SET status='skipped',note='recheck: expired posting window' WHERE id=?",
                           expired)

    def known(self, db, key, company, identity=None):
        matches = db.execute("""SELECT status, canonical_url, employer_key FROM finder_jobs
            WHERE scope=? AND (canonical_url=? OR employer_key=? OR job_key=?)
            ORDER BY status='applied' DESC, (status='skipped' AND feedback IS 'no') DESC, status='skipped'
            """, (self.scope, key, key, identity))
        prior = None
        for status, canonical, employer in matches:
            state = {'new': 'seen', 'skipped': 'declined', 'applied': 'applied', 'saved': 'saved'}[status]
            if key in (canonical, employer) or state in self.skip or 'seen' in self.skip:
                if status == 'applied':
                    return APPLIED
                prior = prior or (SKIPPED if status == 'skipped' else LISTED)
        if 'applied' not in self.skip:
            return prior
        # A prepared application or an approval is not evidence of submission.
        applied = db.execute("""SELECT payload FROM records WHERE scope=? AND kind='application' AND
            (nullif(json_extract(payload,'$.submitted_at'),'') IS NOT NULL OR
             json_extract(payload,'$.status') IN ('applied','submitted','interview','offer','accepted','rejected'))""",
                             (self.scope,))
        for row in applied:
            record = json.loads(row['payload'])
            job = record.get('job') or {}
            urls = (record.get('url'), job.get('url'), job.get('application_url'), job.get('employer_url'))
            if any(canonical_posting(url) == key for url in urls if url):
                return APPLIED
            if company_key(job.get('company') or '') == company:
                if identity and job.get('title') and job_key(job['company'], job['title'], job.get('url')) == identity:
                    return APPLIED
        return prior

    def contains(self, key, company):
        return self.duplicate_reason(key, company) is not None

    def duplicate_reason(self, key, company, identity=None):
        with self.store.db() as db:
            return self.known(db, key, company, identity)

    def save(self, run_id, job, key, company, rules=(), *, eligibility_unverified=True, employer=None,
             identity=None):
        identity = identity or job_key(job.company, job.title, job.url, job.provider_id)
        employer_key = canonical_posting((employer or {}).get('employer_url') or job.url)
        with self.store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            if self.known(db, key, company, identity) or (employer_key and employer_key != key and
                    self.known(db, employer_key, company, identity)):
                return None
            assessment = dict(criteria_checks=[check.model_dump() for check in rules],
                              eligibility_unverified=eligibility_unverified)
            row = db.execute("""INSERT INTO finder_jobs
                (scope,run_id,canonical_url,company_key,normalized_company,job_key,route,posting,created_at,assessment,
                 employer_key) VALUES (?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING RETURNING id""",
                (self.scope, run_id, key, company, company, identity, job.route,
                 json.dumps({**asdict(job), **(employer or {})}), now(), json.dumps(assessment), employer_key)).fetchone()
            return row[0] if row else None

    def resolve(self, job_id, *, transport=None):
        with self.store.db() as db:
            row = db.execute('SELECT posting FROM finder_jobs WHERE scope=? AND id=?',
                             (self.scope, job_id)).fetchone()
        if not row:
            raise ValueError('Unknown Finder job')
        job = json.loads(row[0])
        if job.get('ats') or job.get('resolve_after', 0) > time.time():
            return job
        try:
            update = destination(job['url'], job.get('apply_url'), transport=transport, direct_apply=job.get('direct_apply'))
        except (httpx.HTTPError, ValueError):
            update = {'resolve_after': time.time() + 60}
        with self.store.db() as db:
            db.execute('UPDATE finder_jobs SET posting=json_patch(posting,?),employer_key=coalesce(?,employer_key) WHERE scope=? AND id=?',
                       (json.dumps(update), canonical_posting(update.get('employer_url')), self.scope, job_id))
        return {**job, **update}

    def save_position(self, run_id, job_id):
        # Committed integer IDs preserve insertion order even if another branch logs its event first.
        with self.store.db() as db:
            return db.execute('SELECT count(*) FROM finder_jobs WHERE scope=? AND run_id=? AND id<=?',
                              (self.scope, run_id, job_id)).fetchone()[0]

    def rank(self, criteria, today, *, trim=True, profile=None):
        if profile is None:
            profile = ranking_profile(criteria.profile, profile_summary(self.store, self.scope)['facts'])
        with self.store.db() as db:
            rows = []
            visible = visible_job_ids(db, self.scope)
            tags = company_tags(db, self.scope, profile.company_history_tags)
            history = signals(db, self.scope, today)
            for stored in db.execute("SELECT * FROM finder_jobs WHERE scope=? AND status IN ('new','saved')",
                                     (self.scope,)):
                if stored['id'] not in visible:
                    continue
                row = dict(stored)
                posting = json.loads(row.pop('posting'))
                decision, excluded = review_decision(posting, criteria, today, profile)
                if row['status'] == 'new' and excluded:
                    continue
                row.update(posting, posting_level=asdict(posting_level(posting)))
                assessment = row.pop('assessment')
                row.update(json.loads(assessment) if assessment else {
                    'summary': row['reason'], 'criteria_checks': [], 'mismatch_flag': None,
                    'employment_type': row.get('employment_type'), 'salary': row.get('salary')})
                row.update(review_score(row, row['id'], history))
                row.update(rule_rank=decision.rank, rule_reasons=[r.model_dump() for r in decision.reasons],
                           company_history_tags=tags[row['id']])
                row['location'] = display_location(row['location'])
                row['scores'] = {k: row[k] for k in Scores.model_fields} if row['overall'] is not None else None
                row['band'] = verdict_band(row['overall']) if row['scores'] else None
                for field in ('strengths', 'gaps'):
                    row[field] = json.loads(row[field]) if row[field] else []
                rows.append(row)
        rows.sort(key=lambda row: review_sort_key(row, row['id']))
        return rows, []

    def recheck(self, criteria, today, *, apply=False):
        """Re-run today's hard rules on unreviewed rows. With apply, rows that now fail move from new to skipped."""
        from ..ats_schema import parse_deck_posting
        from .criteria import rejection
        results = []
        with self.store.db() as db:
            if apply:
                db.execute('BEGIN IMMEDIATE')
            for row in db.execute("SELECT id,status,posting,overall FROM finder_jobs WHERE scope=? AND status IN ('new','saved')",
                                  (self.scope,)).fetchall():
                posting = json.loads(row['posting'])
                job = record(posting)
                reason = rejection(job, criteria, today)
                if not reason and criteria.auto_apply_only and not parse_deck_posting(
                        posting.get('employer_url') or job.url):
                    reason = 'No verified auto-apply destination'
                results.append({'id': row['id'], 'status': row['status'], 'company': job.company, 'title': job.title,
                                'overall': row['overall'], 'reason': reason})
                if apply and reason and row['status'] == 'new':
                    db.execute("UPDATE finder_jobs SET status='skipped', note=? WHERE id=?",
                               (f'recheck: {reason}'[:NOTE_LIMIT], row['id']))
        return results

    def mark(self, job_id, feedback, note, status=None, *, backlog_only=False):
        if feedback == 'no' and status is None:
            status = 'skipped'
        with self.store.db() as db:
            row = db.execute("""UPDATE finder_jobs SET feedback_at=CASE WHEN feedback IS ? THEN feedback_at ELSE ? END,
                                feedback=?,note=COALESCE(?,note),status=COALESCE(?,status)
                                WHERE scope=? AND id=? AND (?=0 OR status='new' OR status=?)
                                  AND (status!='skipped' OR feedback IS NOT 'no' OR ?)""",
                             (feedback, now(), feedback, note, status, self.scope, job_id, backlog_only, status,
                              status == 'skipped' and feedback == 'no'))
            if not row.rowcount:
                raise ValueError('Unknown Finder job ID in this candidate scope')
            if status == 'skipped' and feedback == 'no':
                record_feedback(db, self.scope, job_id, 'finder_skip')
            elif feedback == 'yes':
                record_feedback(db, self.scope, job_id, 'finder_save')

    def agreement(self):
        with self.store.db() as db:
            total, agree = db.execute("""SELECT count(*), count(*) FILTER (WHERE feedback='yes')
                FROM finder_jobs WHERE scope=? AND feedback IS NOT NULL""", (self.scope,)).fetchone()
        return {'labels': total, 'agree': agree, 'agreement_pct': round(100 * agree / total, 1) if total else None}
