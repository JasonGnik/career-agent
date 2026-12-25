"""Join independent decisions to the frozen denominator. Never infer a pass from product status."""
from collections import Counter
import csv
import json
from pathlib import Path
import sys


def read(path):
    return json.loads(path.read_text()) if path.exists() else {}


def summarize(root):
    manifest = read(root / 'manifest.json')
    with (root / 'grades.csv').open() as stream:
        grades = list(csv.DictReader(stream))
    by_id = {g['id']: g for g in grades}
    cases = manifest['rows']
    if len(by_id) != len(grades) or set(by_id) != {r['id'] for r in cases}:
        raise ValueError('Need exactly one independent grade per posting')
    counts = Counter()
    for row in cases:
        case = root / row['id'] / 'complete'
        grade = by_id[row['id']]
        dom = read(case / 'dom.json')
        result = read(case / 'outcome.json')
        if (not result or grade['verdict'] not in ('pass', 'fail') or not grade['reason']
                or grade['correctness'] not in ('correct', 'wrong', 'unverified')
                or grade['challenge'] not in ('yes', 'no', 'unknown')
                or not grade['detail'].startswith(('mechanical=pass', 'mechanical=fail'))):
            raise ValueError(f"Incomplete case {row['id']}")
        passed = grade['verdict'] == 'pass'
        if passed and (not grade['detail'].startswith('mechanical=pass') or grade['correctness'] != 'correct' or grade['challenge'] != 'no'
                       or not dom or not (case / 'validated.png').exists()
                       or not read(case / 'review.json').get('accepted_at')
                       or not (case / 'inputs.json').exists() or result.get('submit_clicked') is not False):
            raise ValueError(f"Pass lacks required evidence {row['id']}")
        path = case / 'events.jsonl'
        events = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
        handoff = any(e.get('event') == 'needs_captcha' for e in events)
        if passed and (handoff or result.get('reason') == 'unsupported'):
            raise ValueError(f"Pass conflicts with blocking event {row['id']}")
        counts['handoffs'] += handoff
        mechanical = grade['detail'].startswith('mechanical=pass')
        counts['mechanical passes'] += mechanical
        unsupported = result.get('reason') == 'unsupported'
        counts['unsupported'] += unsupported
        counts['product fills without a verified pass'] += result.get('status') == 'dry_run_filled' and not passed
        counts['product fills without a mechanical pass'] += result.get('status') == 'dry_run_filled' and not mechanical
        counts['widgets'] += bool(dom.get('captchaWidget'))
        counts['DOM captures'] += bool(dom)
        counts['screenshots'] += (case / 'validated.png').exists()
        counts['product fills'] += result.get('status') == 'dry_run_filled'
        counts['timeouts'] += result.get('reason') == 'timeout'
        counts['recorded approvals'] += bool(read(case / 'review.json').get('accepted_at'))
        row.update(grade, handoff=handoff, passed=passed, mechanical=mechanical)
        if unsupported:
            row['reason'] = 'unsupported'
        elif result.get('reason') in ('timeout', 'schema lookup failed', 'schema changed', 'missing or changed attachment'):
            row['reason'] = result.get('error', result['reason'])
    n = len(cases)
    successes = sum(r['passed'] for r in cases)
    print('# Application readiness')
    print(f"\nRevision `{manifest['revision']}`. **{successes}/{n} verified ({successes/n:.2%})**. Target 99%.")
    print(f"One attempt per posting. All {n-successes} failures remain in the denominator.")
    print('\n## Evidence coverage\n')
    print(', '.join(f'{v} {k}' for k,v in counts.items()) + '.')
    for key in ('correctness', 'challenge'):
        print(f"\nJudge {key} counts are " + breakdown(cases, key) + '.')
    print('\nA widget can be passive. Handoffs count product events. Neither proves a CAPTCHA was solved.')
    print('Mechanical counts come from the independent review before applying the approval and correctness gates.')
    print('Failure groups use the observed stop for unsupported adapters, timeouts, attachments and schema checks, then the judge’s reason.')
    print('Submission-time challenges, server acceptance and post-submit codes are unobservable.')
    for key in ('ats', 'domain'):
        print(f"\n## By {'ATS' if key == 'ats' else 'domain'}\n")
        print('| Group | Verified / total | Mechanical | Wrong answers¹ | Visible CAPTCHA | Handoffs | Primary failure counts |')
        print('|---|---:|---:|---:|---:|---:|---|')
        for group in sorted({r[key] for r in cases}):
            rows = [r for r in cases if r[key] == group]
            failures = [r for r in rows if not r['passed']]
            wrong = sum(r['correctness'] == 'wrong' for r in rows)
            visible = sum(r['challenge'] == 'yes' for r in rows)
            mechanical = sum(r['mechanical'] for r in rows)
            handed = sum(r['handoff'] for r in rows)
            print(f'| {group} | {len(rows)-len(failures)} / {len(rows)} | {mechanical} | {wrong} | {visible} | {handed} | '
                  f"{breakdown(failures, 'reason')} |")
    print('\n¹ Counts postings with at least one wrong answer. Unverified answers are separate.')
    print('\n## All primary failures\n')
    print(breakdown([r for r in cases if not r['passed']], 'reason'))


def breakdown(rows, key):
    return ', '.join(f'{k} ({n})' for k,n in Counter(r[key] for r in rows).most_common())


if __name__ == '__main__':
    summarize(Path(sys.argv[1]))
