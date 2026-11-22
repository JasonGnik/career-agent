"""Run with python -m career_agent.finder from the backend environment."""
import argparse
import os
import sqlite3
import sys
from pathlib import Path

from ..config import ROOT, readiness, settings
from ..providers import AnthropicProvider
from ..store import Store, ident
from .backlog import Backlog
from .criteria import Criteria
from .demo import Demo
from .graph import Finder
from .sources import link_ok, live_index, source_registry


def table(headers, rows):
    data = [headers, *[[str(value) if value is not None else '—' for value in row] for row in rows]]
    widths = [max(map(len, column)) for column in zip(*data)]
    for row in data:
        print('  '.join(value.ljust(width) for value, width in zip(row, widths)).rstrip())


def report(ranked, summary):
    print(f"Run {summary['run_id']}  {summary['stop_reason']}  "
          f"{summary['overall']['good_saved']}/{summary['target_count']} new good jobs")
    for route, reason in summary['disabled_routes'].items():
        print(f'{route}: {reason}')
    print('\nRanked backlog')
    columns = ('id', 'company', 'title', 'location', 'posted_at', 'route', 'tier', 'score', 'rank_score',
               'status', 'feedback', 'note', 'url')
    table(columns, [[row[key] for key in columns] for row in ranked])
    print('\nRoute comparison (USD; overall includes the shared title rewrite)')
    columns = ('jobs_found', 'unique', 'passed_filter', 'judged_fit', 'judged_stretch', 'good_saved',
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
    evaluate = commands.add_parser('eval')
    for sub in (run, mark, evaluate):
        sub.add_argument('--dry-run', action='store_true', help='Use the separate synthetic demo database')
    args = parser.parse_args(argv)
    root = Path(os.environ.get('CAREER_DATA_DIR', ROOT / '.data'))
    scope = 'local-candidate'
    if args.dry_run:
        root, scope = root / 'finder-demo', 'finder-demo'
    if args.command != 'run':
        backlog = Backlog(Store(root), scope)
        if args.command == 'mark':
            backlog.mark(args.id, args.feedback, args.note, args.status)
            print(f'Recorded {args.feedback} for Finder job {args.id}.')
        else:
            result = backlog.agreement()
            pct = result['agreement_pct']
            print('No labels yet (0 reviewed jobs).' if pct is None else
                  f"Agreement on reviewed recommendations: {pct:.1f}% ({result['agree']}/{result['labels']}).")
        return 0
    criteria = Criteria.load(args.criteria)
    run_id = ident()
    if args.dry_run:
        store = Store(root)
        provider = Demo(criteria)
        sources = source_registry(provider.search, provider.feed)
        check = (lambda url: True) if args.check_links else None
        print('Offline demo · synthetic employers and judgments · $0 spend')
    else:
        config = settings()
        state = readiness(config, model_key='CAREER_FINDER_MODEL')
        if not state['ready']:
            raise ValueError('Live calls are disabled: ' + ', '.join(state['missing']))
        if state['search_provider'] != 'tavily' or not state['search_key_present']:
            raise ValueError('Finder site searches require CAREER_SEARCH_PROVIDER=tavily and a configured Tavily key')
        store = Store(root)
        provider = AnthropicProvider(store, scope, run_id, model_key='CAREER_FINDER_MODEL')
        sources = source_registry(live_index(provider, store, scope, run_id))
        check = link_ok if args.check_links else None
    ranked, summary = Finder(store, scope, run_id, criteria, provider, sources, check_link=check).run()
    report(ranked, summary)
    return 2 if summary['stop_reason'] in ('failed', 'budget_stop') else 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (ValueError, OSError, sqlite3.IntegrityError) as exc:
        sys.exit(str(exc))
