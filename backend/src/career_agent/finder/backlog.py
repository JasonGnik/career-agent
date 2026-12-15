"""Candidate-scoped backlog, guarded against concurrent writers by SQLite."""
import json
import time
from dataclasses import asdict
from datetime import datetime, timezone

import httpx

from ..job_identity import canonical_posting
from ..store import now
from .levels import posting_level
from .criteria import level_rejection, CLOSED_NOTICE, TALENT_POOL, NOTE_LIMIT, JobRecord, age_days, display_location, location_match, rejection, within_window
from .employer_url import demo_board, destination
from .job_key import company_slug, job_key
from .ranking import record_feedback, review_score, review_sort_key, signals
from .model import verdict_band
from .decision import decide, from_posting, source_alias
from .preferences import load_preferences
from .seen import seen_jobs
from .profile import profile_summary, skill_names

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


def outside_review(posting, criteria, today):
    if TALENT_POOL.search(posting['title'].strip()) or CLOSED_NOTICE.search(posting.get('description') or ''):
        return True
    posted = posting.get('posted_at')
    if posted and criteria.posted_within_days is not None and not within_window(posted, criteria.posted_within_days, today):
        return True
    if not criteria.target_roles or not {'description', 'board', 'route', 'posted_at'} <= posting.keys():
        return False
    job = JobRecord(**{k: v for k, v in posting.items() if k in JobRecord.__dataclass_fields__})
    if job.source_aliases:
        return bool(rejection(job, criteria, today))
    return not location_match(job, criteria)


class Backlog:
    def __init__(self, store, scope):
        self.store, self.scope = store, scope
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
                    identity = job_key(job['company'], job['title'], job['url'], job.get('provider_id', ''), location=job.get('location'))
                    db.execute('UPDATE finder_jobs SET job_key=?,normalized_company=? WHERE id=?',
                               (identity, company_key(job['company']), row['id']))

            if db.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name='finder_active_company'").fetchone():
                db.execute('DROP INDEX finder_active_company')
                self.restore_trimmed(db, datetime.now(timezone.utc))

    def restore_trimmed(self, db, today):
        """Only undo score-based overflow documented by the old worker, in the same migration transaction."""
        from ..ats_schema import parse_deck_posting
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
            job = JobRecord(**{k: v for k, v in posting.items() if k in JobRecord.__dataclass_fields__})
            if (criteria.target_roles and rejection(job, criteria, today)) or eligibility(job, preferences)[0]:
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
        match = db.execute("""SELECT status FROM finder_jobs
            WHERE scope=? AND (canonical_url=? OR employer_key=? OR job_key=?)
            ORDER BY status='applied' DESC, (status='skipped' AND feedback IS 'no') DESC, status='skipped'
            LIMIT 1""", (self.scope, key, key, identity)).fetchone()
        if match and match['status'] == 'applied':
            return APPLIED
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
                if identity and job.get('title') and job_key(job['company'], job['title'], job.get('url'), location=job.get('location')) == identity:
                    return APPLIED
        if match:
            return SKIPPED if match['status'] == 'skipped' else LISTED
        return None

    def contains(self, key, company):
        return self.duplicate_reason(key, company) is not None

    def duplicate_reason(self, key, company, identity=None):
        with self.store.db() as db:
            return self.known(db, key, company, identity)

    def merge_alias(self, key, job, criteria, today, preferences, skills):
        """Enrich an exact URL match without replacing the original or its review state."""
        lookup = """SELECT id,posting FROM finder_jobs
            WHERE scope=? AND canonical_url=? AND feedback IS NOT 'no'
              AND (status IN ('new','saved') OR (status='skipped' AND note LIKE 'recheck:%'))"""
        with self.store.db() as db:
            while row := db.execute(lookup, (self.scope, key)).fetchone():
                posting = json.loads(row['posting'])
                primary = from_posting(posting)
                alias = source_alias(job, primary.description)
                if alias == source_alias(primary, primary.description) or alias in primary.source_aliases:
                    return
                if decide(job, criteria, today, preferences, skills).decision == 'cut':
                    return
                posting['source_aliases'] = [*primary.source_aliases, alias]
                # Retry against the latest aliases if another branch enriched the same URL.
                updated = db.execute("""UPDATE finder_jobs SET posting=? WHERE id=? AND posting=?
                    AND status!='applied' AND feedback IS NOT 'no'""",
                    (json.dumps(posting), row['id'], row['posting']))
                if updated.rowcount:
                    return

    def save(self, run_id, job, key, company, rules=(), *, eligibility_unverified=True, employer=None,
             identity=None, decision=None):
        identity = identity or job_key(job.company, job.title, job.url, job.provider_id, location=job.location)
        employer_key = canonical_posting((employer or {}).get('employer_url') or job.url)
        with self.store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            if self.known(db, key, company, identity) or (employer_key and employer_key != key and
                    self.known(db, employer_key, company, identity)):
                return None
            assessment = dict(criteria_checks=[check.model_dump() for check in rules],
                              eligibility_unverified=eligibility_unverified)
            if decision:
                assessment.update(decision.card())
            row = db.execute("""INSERT INTO finder_jobs
                (scope,run_id,canonical_url,company_key,normalized_company,job_key,route,posting,created_at,assessment,
                 employer_key) VALUES (?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING RETURNING id""",
                (self.scope, run_id, key, company, company, identity, job.route,
                 json.dumps({**asdict(job), **(employer or {})}), now(), json.dumps(assessment), employer_key)).fetchone()
            if decision and row:
                db.execute("UPDATE finder_jobs SET overall=?, score=?, tier=?, reason=? WHERE scope=? AND id=?",
                           (decision.score, decision.score, verdict_band(decision.score), decision.reason, self.scope, row[0]))
            return row[0] if row else None

    def score(self, job_id, job, judgment):
        from .criteria import CriterionCheck

        with self.store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT assessment FROM finder_jobs WHERE scope=? AND id=?', (self.scope, job_id)).fetchone()
            assessment = json.loads(row['assessment'])
            rules = [CriterionCheck(**check) for check in assessment['criteria_checks']]
            assessment.update(judgment.assessment(job, rules))
            scores = judgment.scores
            db.execute("""UPDATE finder_jobs SET assessment=?, technical=?, experience=?, behavioral=?, career=?,
                overall=?, strengths=?, gaps=?, score=?, tier=? WHERE scope=? AND id=?""",
                (json.dumps(assessment), scores.technical, scores.experience, scores.behavioral, scores.career,
                 scores.overall, json.dumps(judgment.strengths), json.dumps(judgment.gaps), round(scores.overall),
                 verdict_band(scores.overall), self.scope, job_id))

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

    def rank(self, criteria, today, *, trim=True, skills=None):
        if skills is None:
            skills = skill_names(profile_summary(self.store, self.scope)["facts"])
        prefs = load_preferences(self.store, self.scope)
        with self.store.db() as db:
            self._recover(db, criteria, today, prefs, skills)
        seen = seen_jobs(self.store, self.scope)
        with self.store.db() as db:
            rows = []
            history = signals(db, self.scope, today)
            visible = visible_job_ids(db, self.scope)
            for stored in db.execute("SELECT * FROM finder_jobs WHERE scope=? AND status IN ('new','saved')",
                                     (self.scope,)):
                if stored['id'] not in visible:
                    continue
                row = dict(stored)
                posting = json.loads(row.pop('posting'))
                job = from_posting(posting)
                if seen.contains(job):
                    continue
                result = decide(job, criteria, today, prefs, skills)
                if result.decision == 'cut':
                    continue
                row.update(posting)
                assessment = row.pop('assessment')
                row.update(json.loads(assessment) if assessment else {
                    'summary': row['reason'], 'criteria_checks': [], 'mismatch_flag': None,
                    'employment_type': row.get('employment_type'), 'salary': row.get('salary')})
                row.update(result.card())
                row['posting_level'] = asdict(posting_level(row))
                row.update(review_score(row, row["id"], history))
                row['location'] = display_location(row['location'])
                row.update(scores=None, band=verdict_band(result.score), strengths=[], gaps=[])
                row['startup'] = (row['company_type'] == 'startup' if row.get('company_type')
                                  else bool(row.get('startup_evidence')))
                rows.append(row)
        def priority(row):
            tie = (not criteria.prefers(row['company']), not (criteria.prefer_startups and row['startup']), row['id'])
            return review_sort_key(row, tie)

        rows.sort(key=priority)
        return rows, []

    def _recover(self, db, criteria, today, prefs, skills):
        from ..ats_schema import parse_deck_posting

        eligible = []
        rows = db.execute("""SELECT id,posting FROM finder_jobs WHERE scope=? AND status='skipped'
            AND feedback IS NULL AND note LIKE 'recheck:%'""", (self.scope,))
        for job_id, raw in rows:
            posting = json.loads(raw)
            job = from_posting(posting)
            if criteria.auto_apply_only and not parse_deck_posting(posting.get('employer_url') or job.url):
                continue
            if decide(job, criteria, today, prefs, skills).decision != 'cut':
                eligible.append((job_id, raw, job))

        if not eligible:
            return
        # Check history under the write lock and only restore the version we graded.
        if not db.in_transaction:
            db.execute('BEGIN IMMEDIATE')
        seen = seen_jobs(self.store, self.scope)
        db.executemany("""UPDATE finder_jobs SET status='new',note='' WHERE id=? AND posting=?
            AND status='skipped' AND feedback IS NULL AND note LIKE 'recheck:%'""",
            ((job_id, raw) for job_id, raw, job in eligible if not seen.contains(job)))

    def recheck(self, criteria, today, *, apply=False):
        """Apply can restore automatic skips and skip newly ineligible unread rows."""
        from ..ats_schema import parse_deck_posting
        results = []
        with self.store.db() as db:
            if apply:
                db.execute('BEGIN IMMEDIATE')
                self._recover(db, criteria, today, load_preferences(self.store, self.scope), ())
            for row in db.execute("SELECT id,status,posting,overall FROM finder_jobs WHERE scope=? AND status IN ('new','saved')",
                                  (self.scope,)).fetchall():
                posting = json.loads(row['posting'])
                job = from_posting(posting)
                reason = rejection(job, criteria, today)
                if not reason and criteria.auto_apply_only and not parse_deck_posting(
                        posting.get('employer_url') or job.url):
                    reason = 'No verified auto-apply destination'
                results.append({'id': row['id'], 'status': row['status'], 'company': job.company, 'title': job.title,
                                'overall': row['overall'], 'reason': reason})
                if apply and reason and row['status'] == 'new':
                    db.execute("""UPDATE finder_jobs SET status='skipped', note=? WHERE id=?
                                AND feedback IS NULL AND note=''""",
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
