"""Disposable, candidate-scoped projections. Decisions always read the source records."""
import hashlib
from datetime import date, datetime, timezone
from threading import Lock

from .config import answer_provider
from .deck_answers import profile_filename
from .deck_intake import template_path
from .review_capacity import chicago_today
from .apply_deck import (can_draft, deck, digest, dry_run_placeholder_files, submit_enabled,
                         workday_draft_only_enabled)
from .finder.fit import evidence, refresh_fit
from .finder.queue import engine_criteria, saved_settings
from .finder.searches import DEFAULT_SEARCH


class DeckViews:
    def __init__(self, store, scope):
        self.store = store
        self.scope = scope
        self.lock = Lock()
        self.current = {}
        with store.db() as db:
            db.execute("CREATE TABLE IF NOT EXISTS deck_versions (scope TEXT PRIMARY KEY, revision INTEGER NOT NULL)")
            for table in ('records', 'profile_facts', 'finder_jobs', 'runs'):
                for event in ('INSERT', 'UPDATE', 'DELETE'):
                    row = 'OLD' if event == 'DELETE' else 'NEW'
                    db.execute(f"""CREATE TRIGGER IF NOT EXISTS deck_{table}_{event}
                        AFTER {event} ON {table} BEGIN
                        INSERT INTO deck_versions VALUES ({row}.scope, 1)
                        ON CONFLICT(scope) DO UPDATE SET revision=revision+1;
                        END""")

    def version(self):
        with self.store.db() as db:
            row = db.execute('SELECT revision FROM deck_versions WHERE scope=?', (self.scope,)).fetchone()
        profile = self.store.app_path.parent / profile_filename(self.store, self.scope)
        inputs = []
        for path in (profile, template_path(self.store)):
            try:
                inputs.append(hashlib.sha256(path.read_bytes()).hexdigest())
            except OSError:
                inputs.append(None)
        return digest(row[0] if row else 0, inputs, date.today(), chicago_today(),
                      datetime.now(timezone.utc).date(), can_draft(), answer_provider(), submit_enabled(),
                      dry_run_placeholder_files(), workday_draft_only_enabled())

    def read(self, search_id=DEFAULT_SEARCH):
        with self.lock:
            current = self.current.get(search_id)
            if current is None:
                criteria = engine_criteria(saved_settings(self.store, self.scope, search_id))
                refresh_fit(self.store, self.scope, search_id, evidence(self.store, self.scope, criteria.profile))
            version = self.version()
            if not current or current['version'] != version:
                current = self.current[search_id] = dict(deck(self.store, self.scope, search_id), version=version)
            return current


def summary(view):
    cards = []
    for card in view['cards']:
        job = card['job']
        cards.append(dict(finder_id=card['finder_id'], version=card.get('version'), status=card['status'],
                          offline=card.get('offline', False), deferred_at=card.get('deferred_at'),
                          has_form=bool((card.get('form') or {}).get('fields')),
                          job={k: job.get(k) for k in ('company', 'title', 'posting_level', 'company_history_tags', 'duplicate_company',
                                                       'posted_at', 'ats', 'overall',
                                                       'rank_score', 'web_fill_supported', 'saved_in_other_searches')}))
    pipeline = [{k: v for k, v in item.items() if k != 'readback' and v is not None and v != []}
                for item in view['pipeline']]
    for row, item in zip(pipeline, view['pipeline']):
        if item.get('readback'):
            row['has_readback'] = True
    return dict(view, cards=cards, pipeline=pipeline)
