"""Candidate-scoped backlog, guarded against concurrent writers by SQLite."""
import json
import time
from dataclasses import asdict
from collections import defaultdict
from datetime import datetime, timezone

import httpx

from ..job_identity import canonical_posting
from ..store import now
from .fit import evidence, grade, refresh_fit
from .pool import active_ids
from .searches import DEFAULT_SEARCH, DEFAULT_SEARCH_NAME, SEARCH_KIND, setting_key
from .seen import finder_keys
from .levels import posting_level
from .criteria import decide, record, source_rejection, NOTE_LIMIT, age_days, display_location, within_window
from .employer_url import demo_board, destination
from .job_key import board_employer, company_slug, job_key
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


def rejected_ids(db, scope, search_id=DEFAULT_SEARCH):
    """A prior user rejection covers alternate listings of the same requisition."""
    return {row[0] for row in db.execute("""
        SELECT f.id FROM finder_jobs rejected JOIN finder_jobs f
          ON f.scope=rejected.scope AND f.search_id=rejected.search_id AND (f.id=rejected.id OR
             f.canonical_url=rejected.employer_key OR f.employer_key=rejected.canonical_url OR
             f.employer_key=nullif(rejected.employer_key,''))
        WHERE rejected.scope=? AND rejected.search_id=? AND rejected.status='skipped' AND rejected.feedback='no'""",
        (scope, search_id))}



def visible_job_ids(db, scope, *, search_id=DEFAULT_SEARCH, include_history=False, inventory=False):
    """Keep one reviewable row per resolved requisition without deleting feedback or tracker history."""
    seen, ids = set(), set()
    rows = db.execute("""SELECT id,status,employer_key,json_extract(posting,'$.company') AS company,
        json_extract(posting,'$.company_token') AS token, json_extract(posting,'$.description') AS description,
        coalesce(json_extract(posting,'$.employer_url'),json_extract(posting,'$.url')) AS url
        FROM finder_jobs f WHERE scope=? AND search_id=? AND (status!='skipped' OR ?)
        ORDER BY status='applied' DESC, status='skipped', EXISTS(SELECT 1 FROM records r WHERE r.scope=f.scope
        AND r.kind='apply_card' AND r.id='finder-'||f.id) DESC, status='saved' DESC, id""", (scope, search_id, include_history))
    for row in rows:
        key = row['employer_key']
        if (key and key in seen) or demo_board(row['company'],row['token'],row['url']):
            continue
        if row['status'] in ('new', 'saved') and board_employer(row['company'], row['description']):
            continue
        seen.add(key)
        if include_history or row['status'] != 'applied':
            ids.add(row['id'])
    if not inventory and (pool := active_ids(db, scope, search_id)) is not None:
        if include_history:
            pool.update(r[0] for r in db.execute(
                "SELECT id FROM finder_jobs WHERE scope=? AND search_id=? AND status IN ('applied','skipped')",
                (scope, search_id)))
        ids.intersection_update(pool)
    return ids if include_history else ids - rejected_ids(db, scope, search_id)


def saved_elsewhere(db, scope, search_id, rows):
    names = {DEFAULT_SEARCH: DEFAULT_SEARCH_NAME}
    names.update(db.execute("SELECT id,json_extract(payload,'$.name') FROM records WHERE scope=? AND kind=?",
                            (scope, SEARCH_KIND)))
    by_posting = defaultdict(set)
    for saved in db.execute("""SELECT id,posting,canonical_url,employer_key,search_id FROM finder_jobs
            WHERE scope=? AND search_id!=? AND status IN ('saved','applied') AND feedback='yes'""",
                            (scope, search_id)):
        for key in finder_keys(saved):
            if key[0] not in ('role', 'finder'):
                by_posting[key].add(saved['search_id'])
    if not by_posting:
        return {}
    recognized = {}
    for row in rows:
        search_ids = {owner for key in finder_keys(row) for owner in by_posting.get(key, ())}
        if search_ids:
            recognized[row['id']] = sorted((names[owner] for owner in search_ids),
                                            key=lambda name: (name.casefold(), name))
    return recognized


def review_decision(posting, criteria, today, profile):
    job = record(posting)
    decision = decide(job, criteria, today, profile)
    excluded = source_rejection(job, criteria, today) or ((criteria.target_roles or criteria.rule_profile) and decision.cut)
    return decision, bool(excluded)


def applied_records(db, scope):
    rows = db.execute("""SELECT id,payload FROM records WHERE scope=? AND kind='application' AND
        (nullif(json_extract(payload,'$.submitted_at'),'') IS NOT NULL OR
         json_extract(payload,'$.status') IN ('applied','submitted','interview','offer','accepted','rejected'))""",
                      (scope,))
    for app_id, payload in rows:
        yield app_id, json.loads(payload)


def company_applications(db, scope):
    """Unify Finder marks with their tracker records by application ID."""
    applications = defaultdict(set)
    for job_id, company in db.execute("""SELECT id,json_extract(posting,'$.company')
            FROM finder_jobs WHERE scope=? AND status='applied'""", (scope,)):
        applications[company_key(company)].add(f'finder-{job_id}')
    for app_id, app in applied_records(db, scope):
        key = company_key((app.get('job') or {}).get('company', ''))
        applications[key].add(f"finder-{app['finder_id']}" if app.get('finder_id') else app_id)
    return applications


def company_tags(applications, company, job_id):
    key = company_key(company)
    previous = applications.get(key, ()) if key else ()
    count = len(previous) - (f'finder-{job_id}' in previous)
    if not count:
        return []
    return [f"You’ve applied to this company {count} {'time' if count == 1 else 'times'}"]


def _schema(db):
    return db.execute("""SELECT name,sql FROM sqlite_master
                         WHERE tbl_name='finder_jobs' AND type!='trigger' ORDER BY name""").fetchall()


class Backlog:
    def __init__(self, store, scope, search_id=DEFAULT_SEARCH):
        self.store, self.scope, self.search_id = store, scope, search_id
        with store.db() as db:
            if store.finder_schemas.get(scope) == _schema(db):
                return
            db.execute('BEGIN IMMEDIATE')
            columns = {row['name']: row for row in db.execute('PRAGMA table_info(finder_jobs)')}
            # Run history and stale review tabs can still refer to a cleared job's ID.
            schema = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='finder_jobs'").fetchone()
            migrate = schema and ('search_id' not in columns or columns['tier']['notnull']
                                  or 'AUTOINCREMENT' not in schema[0].upper())
            active_company = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='index' AND name='finder_active_company'").fetchone()
            triggers = []
            if migrate:
                triggers = [row[0] for row in db.execute(
                    "SELECT sql FROM sqlite_master WHERE type='trigger' AND tbl_name='finder_jobs'")]
                db.execute('ALTER TABLE finder_jobs RENAME TO finder_jobs_legacy')
            db.execute("""CREATE TABLE IF NOT EXISTS finder_jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT, scope TEXT NOT NULL, run_id TEXT NOT NULL,
                search_id TEXT NOT NULL DEFAULT 'default',
                canonical_url TEXT NOT NULL, company_key TEXT NOT NULL, route TEXT NOT NULL,
                posting TEXT NOT NULL, tier TEXT, score INTEGER, reason TEXT, created_at TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'new' CHECK(status IN ('new','saved','skipped','applied')),
                feedback TEXT CHECK(feedback IN ('yes','no')), note TEXT NOT NULL DEFAULT '',
                assessment TEXT, job_key TEXT, normalized_company TEXT,
                technical INTEGER, experience INTEGER, behavioral INTEGER, career INTEGER,
                overall REAL, strengths TEXT, gaps TEXT, employer_key TEXT, feedback_at TEXT,
                UNIQUE(scope, search_id, canonical_url))""")
            if migrate:
                names = ','.join(columns)
                db.execute(f'INSERT INTO finder_jobs ({names}) SELECT {names} FROM finder_jobs_legacy')
                db.execute('DROP TABLE finder_jobs_legacy')
                for trigger in triggers:
                    db.execute(trigger)
            elif columns:
                for name in ('assessment', 'job_key', 'normalized_company', 'employer_key', 'feedback_at'):
                    if name not in columns:
                        db.execute(f'ALTER TABLE finder_jobs ADD COLUMN {name} TEXT')
            db.execute('CREATE INDEX IF NOT EXISTS finder_job_key ON finder_jobs(scope,job_key)')
            db.execute('CREATE INDEX IF NOT EXISTS finder_normalized_company ON finder_jobs(scope,normalized_company)')
            if columns and 'employer_key' not in columns:
                for row in db.execute('SELECT id, posting FROM finder_jobs'):
                    job = json.loads(row['posting'])
                    key = canonical_posting(job.get('employer_url') or job['url'])
                    db.execute('UPDATE finder_jobs SET employer_key=? WHERE id=?', (key,row['id']))
            db.execute('CREATE INDEX IF NOT EXISTS finder_employer_key ON finder_jobs(scope,employer_key)')
            if columns and any(name not in columns for name in ('feedback_at', 'job_key', 'normalized_company')):
                for row in db.execute('SELECT id, posting FROM finder_jobs'):
                    job = json.loads(row['posting'])
                    identity = job_key(job['company'], job['title'], job['url'], job.get('provider_id', ''))
                    db.execute('UPDATE finder_jobs SET job_key=?,normalized_company=? WHERE id=?',
                               (identity, company_key(job['company']), row['id']))

            db.execute("""INSERT OR IGNORE INTO records
                SELECT DISTINCT f.scope,'settings','finder_pool','{"ids":[],"run_id":null}',?
                FROM finder_jobs f JOIN runs r ON f.scope=r.scope AND f.run_id=r.id
                WHERE f.scope=? AND f.search_id='default' AND f.status IN ('new','saved')
                AND f.route IN ('freehire_search','ats_board_seed','public_boards','linkedin_guest_search')
                AND json_extract(r.payload,'$.agent')='finder' AND json_extract(r.payload,'$.pool_target') IS NULL
                AND coalesce(json_extract(r.payload,'$.dry_run'),0)=0 AND r.status IN ('completed','partial')""",
                (now(), scope))

            if active_company:
                db.execute('DROP INDEX IF EXISTS finder_active_company')
                self.restore_trimmed(db, datetime.now(timezone.utc))
            version = _schema(db)
        store.finder_schemas[scope] = version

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
                WHERE scope=? AND search_id=? AND status='new' AND feedback IS NULL AND NOT EXISTS (
                SELECT 1 FROM records r WHERE r.scope=f.scope AND r.kind='apply_card' AND r.id='finder-'||f.id)""",
                              (self.scope, self.search_id))
            expired = [(job_id,) for job_id, posted in rows if (age_days(posted, today) or 0) > days]
            db.executemany("UPDATE finder_jobs SET status='skipped',note='recheck: expired posting window' WHERE id=?",
                           expired)

    def known(self, db, key, company, identity=None):
        matches = db.execute("""SELECT status, canonical_url, employer_key, feedback, note FROM finder_jobs
            WHERE scope=? AND (canonical_url=? OR employer_key=? OR (search_id=? AND job_key=?))
            AND (search_id=? OR status='applied')
            ORDER BY status='applied' DESC, (status='skipped' AND feedback IS 'no') DESC, status='skipped'
            """, (self.scope, key, key, self.search_id, identity, self.search_id))
        prior = None
        for status, canonical, employer, feedback, note in matches:
            if status == 'applied':
                return APPLIED
            if status == 'skipped' and (feedback == 'no' or not note.startswith('recheck:')):
                prior = prior or SKIPPED
            elif status != 'skipped' or key in (canonical, employer):
                prior = prior or LISTED
        for _, record in applied_records(db, self.scope):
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
             identity=None, candidate=None):
        score, details = grade(asdict(job), candidate or evidence(self.store, self.scope))
        identity = identity or job_key(job.company, job.title, job.url, job.provider_id)
        employer_key = canonical_posting((employer or {}).get('employer_url') or job.url)
        with self.store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            if self.known(db, key, company, identity) or (employer_key and employer_key != key and
                    self.known(db, employer_key, company, identity)):
                return None
            assessment = dict(criteria_checks=[check.model_dump() for check in rules],
                              eligibility_unverified=eligibility_unverified, **details)
            row = db.execute("""INSERT INTO finder_jobs
                (scope,search_id,run_id,canonical_url,company_key,normalized_company,job_key,route,posting,created_at,assessment,
                 employer_key,score,overall) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING RETURNING id""",
                (self.scope, self.search_id, run_id, key, company, company, identity, job.route,
                 json.dumps({**asdict(job), **(employer or {})}), now(), json.dumps(assessment), employer_key, score, score)).fetchone()
            if row:
                db.execute("""UPDATE records SET payload=json_insert(payload,'$.ids[#]',?)
                    WHERE scope=? AND kind='settings' AND id=?
                    AND (? OR json_extract(payload,'$.run_id')=?)""",
                    (row[0], self.scope, setting_key('finder_pool', self.search_id), job.route == 'job_link', run_id))
                return row[0]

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

    def rank(self, criteria, today, *, trim=True, profile=None, inventory=False, annotate_saved=False):
        if profile is None:
            profile = ranking_profile(criteria.profile, profile_summary(self.store, self.scope)['facts'])
        refresh_fit(self.store, self.scope, self.search_id, evidence(self.store, self.scope, profile))
        with self.store.db() as db:
            rows = []
            visible = visible_job_ids(db, self.scope, search_id=self.search_id, inventory=inventory)
            applications = company_applications(db, self.scope)
            history = signals(db, self.scope, today, self.search_id)
            stored_rows = db.execute("SELECT * FROM finder_jobs WHERE scope=? AND search_id=? AND status IN ('new','saved')",
                                     (self.scope, self.search_id)).fetchall()
            recognized = saved_elsewhere(db, self.scope, self.search_id, stored_rows) if annotate_saved else {}
            for stored in stored_rows:
                if stored['id'] not in visible:
                    continue
                row = dict(stored)
                posting = json.loads(row.pop('posting'))
                decision, excluded = review_decision(posting, criteria, today, profile)
                if (inventory or row['status'] == 'new') and excluded:
                    continue
                row.update(posting, posting_level=asdict(posting_level(posting)), overall=stored['overall'], score=stored['score'])
                assessment = row.pop('assessment')
                row.update({
                    'summary': row['reason'], 'criteria_checks': [], 'mismatch_flag': None,
                    'employment_type': row.get('employment_type'), 'salary': row.get('salary')})
                if assessment:
                    row.update(json.loads(assessment))
                row.update(review_score(row, row['id'], history, today))
                row.update(rule_rank=decision.rank, rule_reasons=[r.model_dump() for r in decision.reasons],
                           company_history_tags=company_tags(applications, row['company'], row['id']))
                if annotate_saved:
                    row['saved_in_other_searches'] = recognized.get(row['id'], [])
                row['location'] = display_location(row['location'])
                row['scores'] = {k: row[k] for k in Scores.model_fields} if row['technical'] is not None else None
                row['band'] = verdict_band(row['overall']) if row['overall'] is not None else None
                for field in ('strengths', 'gaps'):
                    row[field] = json.loads(row[field]) if row[field] else []
                rows.append(row)
        rows.sort(key=lambda row: review_sort_key(row, row['id'], today))
        return rows, []

    def recheck(self, criteria, today, *, apply=False):
        """Re-run today's hard rules on unreviewed rows. With apply, rows that now fail move from new to skipped."""
        from ..ats_schema import parse_deck_posting
        from .criteria import rejection
        results = []
        with self.store.db() as db:
            if apply:
                db.execute('BEGIN IMMEDIATE')
            for row in db.execute("""SELECT id,status,posting,overall FROM finder_jobs
                WHERE scope=? AND search_id=? AND status IN ('new','saved')""", (self.scope, self.search_id)).fetchall():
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
                                WHERE scope=? AND search_id=? AND id=? AND (?=0 OR status='new' OR status=?)
                                  AND (status!='skipped' OR feedback IS NOT 'no' OR ?)
                                RETURNING posting""",
                             (feedback, now(), feedback, note, status, self.scope, self.search_id, job_id, backlog_only, status,
                              status == 'skipped' and feedback == 'no')).fetchone()
            if not row:
                raise ValueError('Unknown Finder job ID in this candidate scope')
            if status == 'skipped' and feedback == 'no':
                record_feedback(db, self.scope, job_id, 'finder_skip')
            elif feedback == 'yes':
                record_feedback(db, self.scope, job_id, 'finder_save')

    def agreement(self):
        with self.store.db() as db:
            total, agree = db.execute("""SELECT count(*), count(*) FILTER (WHERE feedback='yes')
                FROM finder_jobs WHERE scope=? AND search_id=? AND feedback IS NOT NULL""", (self.scope, self.search_id)).fetchone()
        return {'labels': total, 'agree': agree, 'agreement_pct': round(100 * agree / total, 1) if total else None}
