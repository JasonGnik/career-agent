"""Offline Finder replay. Run from backend with uv run python scripts/finder_replay.py DATA_DIR YYYY-MM-DD."""
import argparse
import json
import sqlite3
from collections import Counter
from datetime import date
from pathlib import Path
from statistics import mean, median
from tempfile import TemporaryDirectory

from career_agent.finder.backlog import Backlog, company_key
from career_agent.finder.job_key import job_key
from career_agent.finder.queue import engine_criteria, saved_settings
from career_agent.store import Store


def scores(rows):
    return {r['id']: r.get('rank_score', r['overall']) for r in rows if r['overall'] is not None}


def distribution(values):
    if not values:
        return dict(n=0)
    return dict(n=len(values), mean=round(mean(values), 2), median=median(values),
                under40=sum(v < 40 for v in values), at60=sum(v >= 60 for v in values),
                at80=sum(v >= 80 for v in values))


def replay(store, scope, today):
    backlog = Backlog(store, scope)
    criteria = engine_criteria(saved_settings(store, scope))
    rows, _ = backlog.rank(criteria, today, trim=False)
    unread = [r for r in rows if r['status'] == 'new']
    ids = {r['id'] for r in unread}
    failures = Counter(r['reason'] for r in backlog.recheck(criteria, today) if r['id'] in ids and r['reason'])
    with store.db() as db:
        jobs = {r['id']: dict(r) for r in db.execute('SELECT * FROM finder_jobs WHERE scope=?', (scope,))}
    labels = {r['id']: r['feedback'] for r in jobs.values() if r['feedback']}
    for card in store.all(scope, 'apply_card'):
        if card['status'] == 'submitted':
            labels[card['finder_id']] = 'yes'
    for r in jobs.values():
        if r['status'] == 'applied':
            labels[r['id']] = 'yes'
    evaluation = {v['job_id']: v['label'] for v in store.all(scope, 'eval_label')}
    report = dict(stored=distribution([j['overall'] for j in jobs.values() if j['overall'] is not None]),
                  duplicate_excess=len(jobs)-len({j['employer_key'] or j['canonical_url'] for j in jobs.values()}),
                  unread=len(ids), failures=failures, unread_scores=distribution(list(scores(unread).values())))

    # Hold supply fixed for scoring. Replay only human decisions, never automatic skips.
    unrestricted = criteria.model_copy(update=dict(posted_within_days=None, backlog_cap=len(jobs)))
    with store.db() as db:
        db.execute('DROP INDEX finder_active_company')
        db.execute("UPDATE finder_jobs SET status='saved',feedback=NULL WHERE scope=?", (scope,))

    def ranked():
        return scores(backlog.rank(unrestricted, today, trim=False)[0])

    base = ranked()
    for name, decisions in [('decisions', labels), ('evaluation', evaluation)]:
        values = {'yes': [], 'no': []}
        for i, label in decisions.items():
            if i not in base:
                continue
            if name == 'decisions':
                with store.db() as db:
                    db.executemany("UPDATE finder_jobs SET feedback=? WHERE id=? AND scope=?",
                                   [(v if j != i else None, j, scope) for j, v in labels.items()])
                score = ranked()[i]
            else:
                score = base[i]
            values[label].append(score)
        pairs = [(a > b) + .5 * (a == b) for a in values['yes'] for b in values['no']]
        report[name] = dict(auc=round(mean(pairs), 4) if pairs else None,
                            **{k: distribution(v) for k, v in values.items() if v})

    with store.db() as db:
        db.execute('UPDATE finder_jobs SET feedback=NULL WHERE scope=?', (scope,))
    before = ranked()
    presses = [i for i in before if labels.get(i) == 'no']
    for i in presses:
        backlog.mark(i, 'no', '', 'skipped')
    after = ranked()
    common = [i for i in before if i in after]
    report['no_replay'] = dict(presses=len(presses), lowered=sum(after[i] < before[i] for i in common),
                               moved=sum(i != j for i, j in zip(common, after, strict=True)))
    escaped = total = 0
    for i in presses:
        job = json.loads(jobs[i]['posting'])
        for suffix in (' (Reposted)', ' - Repost'):
            url = 'https://example.org/new-listing'
            key = job_key(job['company'], job['title']+suffix, url)
            escaped += backlog.duplicate_reason(url, company_key(job['company']), key) is None
            total += 1
    report['reposts'] = dict(escaped=escaped, probes=total)
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('today', type=date.fromisoformat)
    parser.add_argument('--scope', default='local-candidate')
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        with sqlite3.connect((args.directory/'application.db').resolve().as_uri()+'?mode=ro', uri=True) as src:
            with sqlite3.connect(Path(tmp)/'application.db') as dst:
                src.backup(dst)
        print(json.dumps(replay(Store(Path(tmp)), args.scope, args.today), indent=2))
