"""Each saved search has a verified review pool."""
import json

from ..store import now
from .job_key import board_employer
from .searches import DEFAULT_SEARCH, setting_key


def pace(db, scope, search_id=DEFAULT_SEARCH):
    from ..apply_deck import weekly_target

    target = weekly_target(db, scope, search_id)
    if daily_search(db, scope, search_id):
        return (target['limit'] + 6) // 7
    return target.get('daily_limit', target['limit'])


def daily_search(db, scope, search_id):
    return search_id == DEFAULT_SEARCH and db.execute("""SELECT 1 FROM records
        WHERE scope=? AND kind='settings' AND id='finder_profile'""", (scope,)).fetchone() is not None


def pool_target(db, scope, search_id):
    if daily_search(db, scope, search_id):
        from ..apply_deck import weekly_target

        limit = weekly_target(db, scope, search_id)['limit']
        return (2 * limit + 6) // 7
    return 2 * pace(db, scope, search_id)


def active_ids(db, scope, search_id=DEFAULT_SEARCH):
    row = db.execute("SELECT payload FROM records WHERE scope=? AND kind='settings' AND id=?",
                     (scope, setting_key('finder_pool', search_id))).fetchone()
    if not row:
        return None
    return eligible_ids(db, scope, json.loads(row[0])['ids'], search_id)


def progress_count(pool, status):
    if pool is None:
        return 0 if status in ('queued', 'running') else None
    return len(pool)


def eligible_ids(db, scope, ids, search_id=DEFAULT_SEARCH):
    return {r[0] for r in db.execute("""
        SELECT f.id,json_extract(f.posting,'$.company'),json_extract(f.posting,'$.description')
        FROM json_each(?) p JOIN finder_jobs f ON f.id=p.value
        WHERE f.scope=? AND f.search_id=? AND f.status IN ('new','saved') AND f.feedback IS NOT 'no'
        AND NOT EXISTS (SELECT 1 FROM records c WHERE c.scope=f.scope AND c.kind='apply_card'
            AND c.id='finder-'||f.id AND json_extract(c.payload,'$.status') IN
            ('closed','rejected_by_user','submitted','dry_run_filled'))
        AND NOT EXISTS (SELECT 1 FROM records l WHERE l.scope=f.scope AND l.kind='eval_label'
            AND l.id=cast(f.id AS TEXT) AND json_extract(l.payload,'$.label')='no')
        """, (json.dumps(ids), scope, search_id)) if not board_employer(r[1], r[2])}


def replace_pool(db, scope, ids, run_id, search_id=DEFAULT_SEARCH):
    db.execute("""INSERT INTO records VALUES (?,'settings',?,?,?)
        ON CONFLICT(scope,kind,id) DO UPDATE SET payload=excluded.payload, created_at=excluded.created_at""",
        (scope, setting_key('finder_pool', search_id), json.dumps(dict(ids=list(ids), run_id=run_id)), now()))


def remove_unavailable(store, scope, job_id, run_id, search_id=DEFAULT_SEARCH):
    with store.db() as db:
        db.execute("""UPDATE records SET payload=json_remove(payload, '$.ids[' ||
            (SELECT key FROM json_each(records.payload, '$.ids') WHERE value=?) || ']')
            WHERE scope=? AND kind='settings' AND id=? AND json_extract(payload,'$.run_id')=?
            AND EXISTS (SELECT 1 FROM json_each(records.payload,'$.ids') WHERE value=?)""",
            (job_id, scope, setting_key('finder_pool', search_id), run_id, job_id))
