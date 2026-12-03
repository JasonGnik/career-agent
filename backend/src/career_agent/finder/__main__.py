"""Run with python -m career_agent.finder from the backend environment."""
import argparse
import os
import sqlite3
import sys
from pathlib import Path

from ..config import ROOT
from ..store import Store, ident
from .backlog import Backlog
from .criteria import Criteria
from .runtime import DEMO_SCOPE, demo_store, run_finder


def table(headers, rows):
    data = [headers, *[[str(value) if value is not None else '—' for value in row] for row in rows]]
    widths = [max(map(len, column)) for column in zip(*data)]
    for row in data:
        print('  '.join(value.ljust(width) for value, width in zip(row, widths)).rstrip())


def report(ranked, summary):
    print(f"Run {summary['run_id']}  {summary['stop_reason']}  "
          f"{summary['overall']['good_saved']}/{summary['target_count']} new jobs saved, "
          f"{summary['overall'].get('above_threshold', 0)} at or above the apply threshold")
    if summary.get('warning'):
        print(summary['warning'])
    for route, reason in summary['disabled_routes'].items():
        print(f'{route}: {reason}')
    print('\nRanked backlog')
    columns = ('id', 'company', 'title', 'location', 'posted_at', 'route', 'overall', 'band', 'apply_ready',
               'status', 'feedback', 'note', 'url')
    table(columns, [[row[key] for key in columns] for row in ranked])
    print('\nRoute comparison (USD; overall includes the shared title rewrite)')
    columns = ('scanned', 'jobs_found', 'unique', 'passed_filter', 'judged', 'judge_invalid', 'good_saved', 'above_threshold',
               'llm_usd', 'search_usd', 'held_usd', 'cost_per_good_job')
    rows = []
    for route, stats in [*summary['routes'].items(), ('overall', summary['overall'])]:
        rows.append([route, *[f'{stats[k]:.5f}' if isinstance(stats[k], float) else stats[k] for k in columns]])
    table(['route', *columns], rows)


def main(argv=None):
    parser = argparse.ArgumentParser(description='Finder v1')
    commands = parser.add_subparsers(dest='command', required=True)
    run = commands.add_parser('run')
    run.add_argument('--criteria', type=Path, required=True)
    run.add_argument('--check-links', action='store_true', help='Check each surviving public posting before judging')
    mark = commands.add_parser('mark')
    mark.add_argument('id', type=int)
    mark.add_argument('feedback', choices=['yes', 'no'])
    mark.add_argument('--note', default='')
    mark.add_argument('--status', choices=['new', 'saved', 'skipped', 'applied'])
    evaluate = commands.add_parser('eval', help="Compare Finder scores to yes/no labels from the labeling deck")
    load = commands.add_parser('label-load', help='Load a CSV of Finder job ids into the labeling deck')
    load.add_argument('--csv', type=Path, help='Defaults to $CAREER_DATA_DIR/evals/label-set.csv')
    load.add_argument('--seed', type=int, default=146)
    load.add_argument('--replace', action='store_true', help='Reshuffle the batch and rewrite imported labels')
    recheck = commands.add_parser('recheck', help="Re-apply today's hard rules (vetoes) to new and saved jobs")
    recheck.add_argument('--criteria', type=Path, required=True)
    recheck.add_argument('--apply', action='store_true', help='Move new jobs that now fail a rule to skipped')
    for sub in (run, mark, evaluate, load, recheck):
        sub.add_argument('--dry-run', action='store_true', help='Use the separate synthetic demo database')
    args = parser.parse_args(argv)
    root = Path(os.environ.get('CAREER_DATA_DIR', ROOT / '.data'))
    scope = DEMO_SCOPE if args.dry_run else 'local-candidate'
    store = demo_store(root) if args.dry_run else Store(root)
    if args.command == 'recheck':
        from datetime import datetime, timezone
        criteria = Criteria.load(args.criteria)
        results = Backlog(store, scope).recheck(criteria, datetime.now(timezone.utc), apply=args.apply)
        failing = [r for r in results if r['reason']]
        table(('id', 'status', 'company', 'title', 'overall', 'reason'),
              [[r[k] for k in ('id', 'status', 'company', 'title', 'overall', 'reason')] for r in failing])
        ready = [r for r in results if not r['reason'] and (r['overall'] or 0) >= criteria.apply_threshold]
        print(f"\n{len(results)} rechecked · {len(failing)} fail a rule · {len(results) - len(failing)} pass · "
              f"{len(ready)} pass and score >= {criteria.apply_threshold:g}"
              + (' · failing new jobs moved to skipped' if args.apply else ' · nothing changed (use --apply)'))
        return 0
    if args.command == 'label-load':
        from .labels import default_csv, load_batch
        path = args.csv or default_csv(root)
        view = load_batch(store, scope, path, seed=args.seed, replace=args.replace)
        print(f"Loaded {view['total']} jobs from {path} · {view['labeled']} already labeled · "
              f"{view['remaining']} to review")
        return 0
    if args.command != 'run':
        backlog = Backlog(store, scope)
        if args.command == 'mark':
            if args.feedback == 'yes' and not args.dry_run and args.status in (None, 'saved'):
                from ..apply_deck import enqueue_prep
                enqueue_prep(store, scope, args.id, from_finder=True, note=args.note)
            else:
                backlog.mark(args.id, args.feedback, args.note, args.status)
            print(f'Recorded {args.feedback} for Finder job {args.id}.')
        else:
            from .labels import evaluate, export_labels, labels_for, report as label_report
            known = labels_for(store, scope)
            if known:
                _, rows = export_labels(store, scope)
                print(label_report(evaluate(rows)))
            result = backlog.agreement()
            pct = result['agreement_pct']
            if known and pct is None:
                return 0
            print(('No labels yet (0 reviewed jobs).' if pct is None else
                   f"Agreement on reviewed apply-deck recommendations: {pct:.1f}% ({result['agree']}/{result['labels']})."))
        return 0
    criteria = Criteria.load(args.criteria)
    run_id = ident()
    if args.dry_run:
        print('Offline demo · synthetic employers and judgments · $0 spend')
    ranked, summary = run_finder(store, scope, run_id, criteria, dry_run=args.dry_run, check_links=args.check_links)
    report(ranked, summary)
    return 2 if summary['stop_reason'] in ('failed', 'budget_stop') else 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (ValueError, OSError, sqlite3.IntegrityError) as exc:
        sys.exit(str(exc))
