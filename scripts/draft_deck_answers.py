"""Backfill model-drafted answers for existing application review cards."""
import argparse
import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend' / 'src'))

from career_agent.apply_deck import KIND, draft_card_answers, draftable_card
from career_agent.config import readiness
from career_agent.store import Store

SCOPE = 'local-candidate'


class PreviewStore(Store):
    """Read the existing workspace without initializing or migrating either database."""

    def __init__(self, root):
        self.app_path = root / 'application.db'

    def db(self):
        # A read-only WAL connection still creates sidecars on an idle database.
        options = '?mode=ro' if self.app_path.with_suffix('.db-wal').exists() else '?immutable=1'
        connection = sqlite3.connect(self.app_path.resolve().as_uri() + options, uri=True)
        connection.row_factory = sqlite3.Row
        return closing(connection)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dry-run', action='store_true', help='Count eligible questions without model calls or writes.')
    parser.add_argument('--finder-id', type=int, action='append', help='Limit to a Finder job ID. Repeat for multiple jobs.')
    args = parser.parse_args(argv)
    root = Path(os.getenv('CAREER_DATA_DIR', ROOT / '.data'))
    if not (root / 'application.db').is_file():
        parser.error('Point CAREER_DATA_DIR at an existing workspace.')
    if not args.dry_run:
        config = readiness(require_search=False, model_key='CAREER_COVER_MODEL')
        if not config['ready']:
            parser.error('Answer drafting is unavailable. ' + ', '.join(config['missing']))
    store = PreviewStore(root) if args.dry_run else Store(root)
    cards = sorted(store.all(SCOPE, KIND), key=lambda card: card['finder_id'])
    summary = dict(dry_run=args.dry_run, cards=0, draftable=0, drafted=0, unavailable=0)
    for card in cards:
        if not draftable_card(card) or (args.finder_id and card['finder_id'] not in args.finder_id):
            continue
        result = draft_card_answers(store, SCOPE, card['finder_id'], dry_run=args.dry_run, retry_failed=True)
        if not result['draftable']:
            continue
        print(json.dumps(dict(finder_id=card['finder_id'], **result)), flush=True)
        summary['cards'] += 1
        for key, count in result.items():
            summary[key] += count
    print(json.dumps(summary))


if __name__ == '__main__':
    main()
