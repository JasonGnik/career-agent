"""Compact results for a finished search, including searches recorded by older workers."""
from collections import Counter


def rejection_group(reason):
    for prefixes, group in (
        (('title outside', 'excluded title term'), 'title'),
        (('location', 'remote'), 'location'),
        (('requires ',), 'required experience'),
        (('missing required keyword',), 'must-have keywords'),
        (('dealbreaker:',), 'dealbreakers'),
        (('missing, future or out-of-window',), 'posting date'),
        (('posting link unavailable',), 'unavailable link'),
        (('missing employer description',), 'missing description'),
    ):
        if reason.startswith(prefixes):
            return group
    return 'posting evidence'


def finished_outcome(db, scope, run_id, overall):
    # A board discovered by several branches is unreadable only if every read failed.
    feeds, failed = db.execute("""
        SELECT count(*), coalesce(sum(unreadable), 0) FROM (
            SELECT min(coalesce(json_array_length(payload,'$.errors'),0) > 0) AS unreadable
            FROM events WHERE scope=? AND run_id=? AND kind='finder_feed_fetch'
            GROUP BY json_extract(payload,'$.route'), lower(json_extract(payload,'$.board'))
        )""", (scope, run_id)).fetchone()
    found = overall['jobs_found']
    scanned = overall.get('scanned', found)  # Older runs counted every encountered row as found.
    reasons = Counter()
    if not overall['good_saved']:
        reasons.update({'title': scanned - found, 'duplicates': overall.get('dedupe_skips', 0),
                        'unreadable fit judgments': overall.get('judge_invalid', 0)})
        rows = db.execute("""
            SELECT kind, CASE kind WHEN 'finder_filter_reject' THEN json_extract(payload,'$.reason')
                ELSE json_extract(payload,'$.judgment.tier') END AS detail, count(*) AS n
            FROM events WHERE scope=? AND run_id=? AND kind IN ('finder_filter_reject','finder_judge')
            GROUP BY kind, detail""", (scope, run_id))
        for kind, detail, count in rows:
            if kind == 'finder_filter_reject':
                reasons[rejection_group(detail or '')] += count
            elif detail == 'no':
                reasons['role fit'] += count
            elif detail is None:  # Earlier workers recorded an invalid reply as a judge with no verdict.
                reasons['unreadable fit judgments'] += count
    return {'scanned': scanned, 'judged': overall['judged'], 'saved': overall['good_saved'],
            'cost_usd': overall['cost_usd'], 'feeds': feeds, 'failed_feeds': failed,
            'top_reasons': [reason for reason, n in reasons.most_common(2) if n > 0]}


def feed_warning(outcome):
    if outcome['failed_feeds']:
        noun = 'feed' if outcome['feeds'] == 1 else 'feeds'
        return f"{outcome['failed_feeds']} of {outcome['feeds']} employer {noun} could not be read."
    return ''
