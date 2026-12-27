"""Review slots shared by Finder, the interview and the application queue."""
import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .applications import _write
from .finder.job_key import board_employer
from .finder.pool import active_ids
from .finder.searches import DEFAULT_SEARCH, setting_key
from .store import now

REVIEW = ('ready', 'needs_you', 'unsupported')
PENDING_REVIEW = (*REVIEW, 'needs_manual', 'needs_input', 'preparing')
DEFAULT_WEEKLY_LIMIT = 100
CHICAGO = ZoneInfo('America/Chicago')


def chicago_today():
    return datetime.now(CHICAGO).date()


def weekly_target(db, scope, search_id=DEFAULT_SEARCH):
    row = db.execute("SELECT payload FROM records WHERE scope=? AND kind='settings' AND id=?",
                     (scope, setting_key('weekly_target', search_id))).fetchone()
    target = json.loads(row[0]) if row else {'limit': DEFAULT_WEEKLY_LIMIT}
    result = {'limit': target['limit'], 'revision': target.get('revision', 0)}
    if target.get('period') == 'day':
        result['daily_limit'] = target['limit'] // 7
    return result


def released_picks(db, scope, search_id=DEFAULT_SEARCH):
    """A declined or unavailable job no longer occupies a review slot."""
    active = active_ids(db, scope, search_id)
    return {job_id for job_id, status, company, description in db.execute("""
        SELECT json_extract(r.payload,'$.finder_id'),json_extract(r.payload,'$.status'),
               json_extract(f.posting,'$.company'),json_extract(f.posting,'$.description')
        FROM records r LEFT JOIN finder_jobs f
          ON f.scope=r.scope AND f.id=json_extract(r.payload,'$.finder_id')
        WHERE r.scope=? AND r.kind='apply_card' AND coalesce(f.search_id,'default')=?
        AND coalesce(json_extract(r.payload,'$.accepted_at'),'')=''""", (scope, search_id))
        if status in (*PENDING_REVIEW, 'closed', 'rejected_by_user')
        and (job_id not in active if active is not None else company and board_employer(company, description))}


def daily_capacity_used(db, scope, target, today, search_id=DEFAULT_SEARCH):
    if 'daily_limit' not in target:
        return False
    start = datetime.combine(today, datetime.min.time(), CHICAGO)
    end = start + timedelta(days=1)
    # Only the first preparation counts. Refreshing a card on a later day is free.
    used = db.execute("""WITH first_preparations AS (
        SELECT json_extract(payload,'$.finder_id') AS finder_id, min(unixepoch(created_at)) AS first_prep
        FROM runs WHERE scope=? AND json_extract(payload,'$.agent')='apply_deck'
          AND json_extract(payload,'$.stage')='prepare'
          AND json_extract(payload,'$.cleared_at') IS NULL
          AND coalesce(json_extract(payload,'$.offline'),0)=0
        GROUP BY json_extract(payload,'$.finder_id')
        HAVING first_prep >= ? AND first_prep < ?
        )
        SELECT p.finder_id FROM first_preparations p LEFT JOIN finder_jobs f ON f.scope=? AND f.id=p.finder_id
        WHERE coalesce(f.search_id,'default')=?""", (scope, start.timestamp(), end.timestamp(), scope, search_id))
    return len({row[0] for row in used} - released_picks(db, scope, search_id)) >= target['daily_limit']


def save_weekly_target(store, scope, limit, revision=None, *, search_id=DEFAULT_SEARCH):
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        current = weekly_target(db, scope, search_id)['revision']
        if revision is not None and revision != current:
            return None
        saved = {'limit': limit, 'revision': current + 1}
        _write(db, scope, 'settings', setting_key('weekly_target', search_id), saved, now())
        return saved


def weekly_ids(db, scope, monday, search_id=DEFAULT_SEARCH):
    # Old workspaces have prepare runs but no picks. A refresh in a later week
    # belongs to the original preparation, even if the card has since changed.
    start = datetime.fromisoformat(monday).replace(tzinfo=CHICAGO)
    end = start + timedelta(days=7)
    rows = db.execute("""
        WITH picks AS (
        SELECT finder_id FROM weekly_picks WHERE scope=? AND monday=?
        UNION
        SELECT json_extract(payload,'$.finder_id') AS finder_id FROM runs
        WHERE scope=? AND json_extract(payload,'$.agent')='apply_deck'
          AND json_extract(payload,'$.stage')='prepare'
          AND json_extract(payload,'$.cleared_at') IS NULL
          AND coalesce(json_extract(payload,'$.offline'),0)=0
          AND json_type(payload,'$.finder_id')='integer'
          AND json_extract(payload,'$.finder_id') NOT IN (
              SELECT finder_id FROM weekly_picks WHERE scope=?)
        GROUP BY finder_id
        HAVING min(unixepoch(created_at)) >= ? AND min(unixepoch(created_at)) < ?
        )
        SELECT p.finder_id FROM picks p LEFT JOIN finder_jobs f ON f.scope=? AND f.id=p.finder_id
        WHERE coalesce(f.search_id,'default')=?
        """, (scope, monday, scope, scope, start.timestamp(), end.timestamp(), scope, search_id))
    return {row[0] for row in rows} - released_picks(db, scope, search_id)


def week_start(day):
    return (day - timedelta(days=day.weekday())).isoformat()
