"""Compact results for a finished search, including searches recorded by older workers."""
from collections import Counter


from .backlog import skip_label


def finished_outcome(db, scope, run_id, overall, *, historical=False):
    # A board discovered by several branches is unreadable only if every read failed.
    feeds, failed = db.execute("""
        SELECT count(*), coalesce(sum(unreadable), 0) FROM (
            SELECT min(coalesce(json_array_length(payload,'$.errors'),0) > 0) AS unreadable
            FROM events WHERE scope=? AND run_id=? AND kind='finder_feed_fetch'
            GROUP BY json_extract(payload,'$.route'), lower(json_extract(payload,'$.board'))
        )""", (scope, run_id)).fetchone()
    found = overall['jobs_found']
    scanned = overall.get('scanned', found)  # Older runs counted every encountered row as found.
    omitted = 'title outside selected roles' if historical else 'incomplete source listings'
    off_title = db.execute("""SELECT coalesce(sum(json_extract(payload,'$.off_title')),0) FROM events
        WHERE scope=? AND run_id=? AND kind='finder_feed_fetch'""", (scope, run_id)).fetchone()[0]
    reasons = Counter({omitted: max(0, scanned - found - off_title)})
    reasons['title outside selected roles'] += off_title
    if 'above_threshold' in overall:  # Older workers discarded unreadable judgments.
        reasons['unreadable judgments'] = overall.get('judge_invalid', 0)
    matched = found
    rows = db.execute("""
        SELECT kind, CASE WHEN kind='finder_judge' THEN json_extract(payload,'$.judgment.tier')
                          ELSE json_extract(payload,'$.reason') END AS detail, count(*)
        FROM events WHERE scope=? AND run_id=? AND kind IN
            ('finder_filter_reject','finder_dedupe_skip','finder_judge','finder_verification_pending')
        GROUP BY kind, detail""", (scope, run_id))
    for kind, detail, count in rows:
        if kind == 'finder_verification_pending':
            reasons[detail or 'verification temporarily unavailable'] += count
        elif kind == 'finder_judge':
            if detail == 'no':
                reasons['fit judge declined'] += count
            elif detail is None and 'judge_invalid' not in overall:
                # Early workers recorded a judge event without a judgment for an unreadable answer.
                reasons['unreadable judgments'] += count
        elif kind == 'finder_dedupe_skip':
            reasons[skip_label(detail) or 'already considered'] += count
        else:
            reasons[detail or 'unspecified filter'] += count
            if 'scanned' not in overall and (detail or '').startswith('title outside'):
                matched -= count
    ordered = {reason: n for reason, n in sorted(reasons.items(), key=lambda item: (-item[1], item[0])) if n}
    return {'scanned': scanned, 'title_matched': max(0, matched), 'judged': overall['judged'], 'saved': overall['good_saved'],
            'cost_usd': overall['cost_usd'], 'feeds': feeds, 'failed_feeds': failed,
            'reason_counts': ordered, 'top_reasons': list(ordered)[:2]}


def feed_warning(outcome):
    if outcome['failed_feeds']:
        noun = 'feed' if outcome['feeds'] == 1 else 'feeds'
        return f"{outcome['failed_feeds']} of {outcome['feeds']} employer {noun} could not be read."
    return ''
