"""Join independent judgments to evidence, then compare rounds on the same frozen postings."""
import argparse
from collections import Counter
import csv
import json
from pathlib import Path
import re
import subprocess


BUCKETS = ('verified', 'dead', 'security', 'unsupported', 'fact', 'product')
COLUMNS = 'id verdict correctness reason detail challenge bucket'.split()


def read(path):
    return json.loads(path.read_text()) if path.exists() else {}


def load(root):
    manifest = read(root / 'manifest.json')
    with (root / 'grades.csv').open(newline='') as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != COLUMNS:
            raise ValueError(f"Expected grades columns {','.join(COLUMNS)}")
        grades = list(reader)
    by_id = {g['id']: g for g in grades}
    rows = manifest['rows']
    if (not rows or len(rows) != len(by_id) or len(grades) != len(by_id)
            or set(by_id) != {r['id'] for r in rows}):
        raise ValueError('Need exactly one independent grade per posting')
    for row in rows:
        key = row['id']
        grade = by_id[key]
        if (grade['verdict'] not in ('pass', 'fail') or not grade['reason']
                or grade['reason'].lower() == 'approval_missing' or grade['bucket'] not in BUCKETS
                or grade['correctness'] not in ('correct', 'wrong', 'unverified')
                or grade['challenge'] not in ('yes', 'no', 'unknown')
                or (grade['verdict'] == 'pass') != (grade['bucket'] == 'verified')
                or (grade['reason'] == 'missing_answer' and grade['bucket'] != 'product')):
            raise ValueError(f'Invalid grade for {key}')
        case = root / key / 'complete'
        if (case / 'budget-denied').exists():
            raise ValueError(f'Incomplete measurement for {key}, shared provider reservation denied')
        result = read(case / 'outcome.json')
        if not result or result.get('submit_clicked'):
            raise ValueError(f'Missing outcome or unsafe action for {key}')
        log = case / 'events.jsonl'
        events = [json.loads(line).get('event') for line in log.read_text().splitlines()] if log.exists() else []
        if grade['verdict'] == 'pass':
            pipeline = read(case / 'pipeline.json')
            if (pipeline.get('prep') not in ('ready', 'needs_you')
                    or not isinstance(pipeline.get('draft'), dict) or pipeline.get('apply') != 'accepted'
                    or not read(case / 'inputs.json') or not read(case / 'dom.json').get('fields')
                    or not (case / 'validated.png').is_file() or not (case / 'validated.png').stat().st_size
                    or result.get('submit_clicked') is not False):
                raise ValueError(f'Pass lacks pipeline or final-page evidence for {key}')
        row.update(grade, handoff='needs_captcha' in events)
    return manifest


def rate(n, total):
    return f'{n}/{total} ({n/total:.2%})' if total else 'n/a'


def owner(row):
    bucket, reason = row['bucket'], row['reason'].lower()
    if bucket == 'security':
        return 'captcha'
    if bucket == 'unsupported':
        return 'adapters'
    if bucket == 'fact' or re.search('clearance|eligib|visa|citizen|licen[cs]e|sponsor', reason):
        return 'inbox/eligibility'
    if re.search('missing_answer|draft|answer|salary', reason):
        return 'answers'
    if row['ats'] == 'workday':
        return 'workday'
    if re.search('email|verification|code', reason):
        return 'inbox/eligibility'
    if re.search('timeout|harness|capture|worker|evidence|budget', reason):
        return 'eval'
    return 'adapters'


def print_rates(group, rows):
    live = [r for r in rows if r['bucket'] != 'dead']
    n = len(live)
    passes = [r for r in live if r['verdict'] == 'pass']
    print(f'| {group} | {len(rows)-n} | {rate(len(passes), n)} | '
          f"{rate(sum(r['correctness'] == 'correct' for r in passes), n)} | "
          f"{rate(sum(r['challenge'] == 'yes' for r in live), n)} | "
          f"{rate(sum(r['handoff'] for r in live), n)} | "
          f"{rate(sum(r['challenge'] == 'unknown' for r in live), n)} |")


def header(label):
    print(f'| {label} | Dead | Verified | Verified and correct | Visible CAPTCHA | Handoff | Visibility unknown |')
    print('|---|---:|---:|---:|---:|---:|---:|')


def print_round(label, rows):
    print(f'\n## {label}\n')
    counts = Counter(r['bucket'] for r in rows)
    print(', '.join(f'{b} {counts[b]}' for b in BUCKETS) + '.')
    audit = Counter(r['correctness'] for r in rows)
    print(f"\nDraft audit by posting. {audit['correct']} correct, {audit['wrong']} with errors "
          f"and {audit['unverified']} unverified.")
    for axis, title in [('ats', 'ATS'), ('domain', 'Domain')]:
        print(f'\n### By {title.lower() if axis == "domain" else title}\n')
        header(title)
        groups = sorted({r[axis] for r in rows})
        for group in groups:
            print_rates(group, [r for r in rows if r[axis] == group])
        print(f'\n| {title} | Primary failures on live postings |')
        print('|---|---|')
        for group in groups:
            reasons = Counter(r['reason'] for r in rows if r[axis] == group and r['bucket'] not in ('verified', 'dead'))
            print(f"| {group} | {', '.join(f'{reason} ({n})' for reason, n in reasons.most_common()) or 'None'} |")
    print('\n### Failure ownership\n')
    print('| Bucket | Reason | Count | Session |')
    print('|---|---|---:|---|')
    failures = Counter((r['bucket'], r['reason'], owner(r)) for r in rows if r['bucket'] not in ('verified', 'dead'))
    for (bucket, reason, session), count in failures.most_common():
        print(f'| {bucket} | {reason} | {count} | {session} |')


def revisions(old, new):
    if not all(re.fullmatch('[a-f0-9]{7,40}', rev) for rev in (old, new)):
        return 'unavailable'
    log = subprocess.run(['git', 'log', '--first-parent', '--format=%s', f'{old}..{new}'],
                         cwd=Path(__file__).parent, text=True, capture_output=True, timeout=10)
    return ', '.join(re.findall(r'\((#\d+)\)$', log.stdout, re.MULTILINE)) or 'none identified'


def compare(before, after, root):
    old = {r['id']: r for r in before['rows']}
    new = {r['id']: r for r in after['rows']}
    paired = [key for key in old if 'dead' not in (old[key]['bucket'], new[key]['bucket'])]
    lost = [k for k in paired if old[k]['verdict'] == 'pass' and new[k]['verdict'] == 'fail']
    gained = [k for k in paired if old[k]['verdict'] == 'fail' and new[k]['verdict'] == 'pass']
    changed = [k for k in paired if old[k]['correctness'] == 'correct' and new[k]['correctness'] == 'wrong']
    a, b = before['revision'], after['revision']
    print(f'\n### Changes from {a[:7]} to {b[:7]}\n')
    print(f'PRs in range ({revisions(a, b)}). Causality requires separate evidence.')
    print(f'\nVerified readiness on postings live in both runs went from '
          f"{rate(sum(old[k]['verdict'] == 'pass' for k in paired), len(paired))} to "
          f"{rate(sum(new[k]['verdict'] == 'pass' for k in paired), len(paired))}. "
          f'Gains {len(gained)}. Regressions {len(lost)}. Draft audits newly wrong {len(changed)}.')
    if gained:
        print('\nNew passes include ' + ', '.join(gained) + '.')
    attribution = {}
    if (root / 'attribution.csv').exists():
        with (root / 'attribution.csv').open(newline='') as stream:
            for row in csv.DictReader(stream):
                if row['evidence'].strip() and re.fullmatch(r'#\d+', row['pr']):
                    attribution[row['id']] = f"{row['pr']} ({row['evidence']})"
    if lost or changed:
        print('\n| Posting | ATS | Regression | Session | Confirmed PR and evidence |')
        print('|---|---|---|---|')
        for keys, mechanical in ((lost, True), (changed, False)):
            for key in keys:
                row = new[key]
                reason, session = (row['reason'], owner(row)) if mechanical else ('wrong answer', 'answers')
                print(f"| {key} | {row['ats']} | {reason} | {session} | {attribution.get(key, 'Unattributed')} |")


def summarize(*roots):
    runs = [load(root) for root in roots]
    panels = [{(r['id'], r['ats'], r['domain'], r['url']) for r in run['rows']} for run in runs]
    if any(p != panels[0] for p in panels) or len({r.get('database') for r in runs}) != 1:
        raise ValueError('Compare the same postings and candidate snapshot')
    print('# Verified after one press of Apply\n')
    print('Target 99%. Apply approves the drafts, including flagged answers. Only dead postings leave the denominator. '
          'The correctness audit is independent of mechanical verification. Rates count postings.')
    print('\nHandoffs require a product CAPTCHA event. A widget alone does not count. '
          'Submit-time challenges, server acceptance and post-submit verification remain unobserved.\n')
    labels = [f"Round {i+1} • {run['revision'][:7]}" for i, run in enumerate(runs)]
    header('Round')
    for label, run in zip(labels, runs):
        print_rates(label, run['rows'])
    for i, (label, run) in enumerate(zip(labels, runs)):
        print_round(label, run['rows'])
        if i:
            compare(runs[i-1], run, roots[i])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('runs', nargs='+', type=Path)
    summarize(*parser.parse_args().runs)
