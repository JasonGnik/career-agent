"""Offline agreement and replay. Pass the external evaluation directory or FINDER_EVAL_DIR."""
import argparse
import json
import os
import sqlite3
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

from career_agent.finder.criteria import JobRecord, record
from career_agent.finder.facts import extract
from career_agent.finder.rule_profile import Profile
from career_agent.finder.rules import evaluate


def posting(row):
    return JobRecord(company=row['company'], title=row['title'], location=row['location'],
                     url=row['url'], posted_at=row['posted_at'], description=row['posting_text'],
                     route='offline', board='', site_seniority=row['site_level_tag'],
                     employment_type=row['employment_type'], salary=row['pay_as_stated'])


def agreement(directory, profiles):
    reports = defaultdict(Counter)
    seen = set()
    for path in sorted(directory.glob('batch-*.jsonl')):
        with path.open(encoding='utf-8') as batch:
            for row in map(json.loads, batch):
                key, label = row['profile'], row['label']
                if row['id'] in seen or label not in {'yes', 'no', 'maybe'}:
                    raise ValueError(f"Duplicate or unlabeled row {row['id']}")
                seen.add(row['id'])
                version, profile = profiles[key]
                if version != row['profile_version']:
                    raise ValueError(f"Profile version mismatch for {row['id']}")
                old = row['finder_current_decision']
                before = {'kept': True, 'cut': False}[old['decision'].split()[0].lower()]
                today = date.fromisoformat(old['checked'][:10])
                decision = evaluate(extract(posting(row), today), profile)
                counts = reports[key]
                if label == 'maybe':
                    counts['maybe'] += 1
                    counts['kept_before'] += before
                    counts['kept_after'] += decision.keep
                else:
                    counts['clear'] += 1
                    counts['before'] += before == (label == 'yes')
                    counts['after'] += decision.keep == (label == 'yes')
                if decision.keep != (label != 'no'):
                    cuts = [r.rule for r in decision.reasons if r.action == 'cut']
                    print(row['id'], label, 'cut by ' + ', '.join(cuts) if cuts else 'kept')
    if not seen:
        raise ValueError('No labeled batches found')
    for key, counts in [*reports.items(), ('total', sum(reports.values(), Counter()))]:
        print(key, f"clear {counts['before']} -> {counts['after']} / {counts['clear']},",
              f"maybe kept {counts['kept_before']} -> {counts['kept_after']} / {counts['maybe']}")


def replay(db, scope, profile):
    run_id, stamp = db.execute("""SELECT id,created_at FROM runs WHERE scope=?
        AND json_extract(payload,'$.agent')='finder' AND coalesce(json_extract(payload,'$.dry_run'),0)=0
        ORDER BY created_at DESC,id DESC LIMIT 1""", (scope,)).fetchone()
    today = date.fromisoformat(stamp[:10])
    def count(group, job):
        decision = evaluate(extract(job, today), profile)
        totals = counts[group]
        totals['input'] += 1
        passed = True
        for reason in decision.reasons:
            if reason.action != 'rank':
                passed &= reason.action != 'cut'
                totals[reason.rule] += passed
        totals['kept'] += decision.keep

    counts = defaultdict(Counter)
    saved = {}
    for job_id, origin, raw in db.execute('SELECT id,run_id,posting FROM finder_jobs WHERE scope=? ORDER BY id', (scope,)):
        job = record(json.loads(raw))
        count('all saved', job)
        if origin == run_id:
            saved[job_id] = job
            count('latest saved', job)

    # Older workers recorded identity and location only on rejected rows. Keep those
    # estimates separate so a missing requirement cannot look like a verified pass.
    old = Counter()
    events = db.execute("""SELECT kind,payload FROM events WHERE scope=? AND run_id=?
        AND kind IN ('finder_filter_reject','finder_save','finder_dedupe_skip','finder_found') ORDER BY id""",
        (scope, run_id))
    for kind, payload in events:
        row = json.loads(payload)
        if kind == 'finder_found':
            old['found'] += 1
        elif kind == 'finder_dedupe_skip':
            old['duplicates'] += 1
        elif kind == 'finder_save':
            old['saved'] += 1
            count('recorded candidates', saved[row['job_id']])
        else:
            reason = row['reason']
            if reason.startswith(('No verified auto-apply', 'job board or aggregator', 'talent pool',
                                  'invalid source identity', 'posting closed', 'demo or test', 'posting link')):
                old['source exclusions'] += 1
                continue
            old['incomplete'] += 1
            count('recorded candidates', record(dict(row, title=row['job_title'])))
    print(today, 'historical events', dict(old))
    for group, totals in counts.items():
        print(group, dict(totals))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', nargs='?', type=Path, default=os.environ.get('FINDER_EVAL_DIR'))
    parser.add_argument('--replay-copy', type=Path, help='Copy of application.db, opened read-only')
    parser.add_argument('--profile')
    parser.add_argument('--scope', default='local-candidate')
    args = parser.parse_args()
    if not args.directory or (args.replay_copy and not args.profile):
        parser.error('Supply the evaluation directory and a --profile for replay')
    profiles = {}
    for path in (args.directory / 'profiles').glob('*.json'):
        data = json.loads(path.read_text(encoding='utf-8'))
        profiles[data['profile']] = data['profile_version'], Profile.model_validate(data['criteria'])
    agreement(args.directory, profiles)
    if args.replay_copy:
        with sqlite3.connect(args.replay_copy.resolve().as_uri() + '?mode=ro', uri=True) as db:
            replay(db, args.scope, profiles[args.profile][1])
