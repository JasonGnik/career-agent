"""Read a fixed list of startup ATS boards through their public JSON APIs. No search engine, no cost."""
import os
import re
from pathlib import Path

from .. import employer_boards
from .criteria import JobRecord, matches_title, title_patterns
from .job_key import readable_company

SEED_FILE = Path(__file__).with_name('seed_boards.txt')
ATS = ('greenhouse', 'ashby', 'lever')


def load_seeds(criteria=None, path=None):
    """Seeds come from the shipped list, an optional private file, and criteria.seed_boards."""
    lines = SEED_FILE.read_text(encoding='utf-8').splitlines()
    private = path or (Path(os.environ['CAREER_DATA_DIR']) / 'finder-seed-boards.txt'
                       if os.environ.get('CAREER_DATA_DIR') else None)
    if private and private.is_file():
        lines += private.read_text(encoding='utf-8').splitlines()
    lines += list(getattr(criteria, 'seed_boards', None) or [])
    seeds = []
    for line in lines:
        line = line.split('#', 1)[0].strip()
        match = re.fullmatch(r'(greenhouse|ashby|lever):([A-Za-z0-9][\w.-]{0,80})', line)
        if match and employer_boards.SLUG.fullmatch(match[2]):
            seeds.append((match[1], match[2]))
    return list(dict.fromkeys(seeds))


class SeedBoards:
    route = 'ats_board_seed'
    # One branch reads every board once; title batches would only re-read the same feeds.
    batch_size = 10_000
    pages_per_search = 100

    def __init__(self, feed=employer_boards.read_board, seeds=None):
        self.feed, self.seeds = feed, seeds

    def search(self, query, criteria, budget):
        titles = (query,) if isinstance(query, str) else query
        patterns = budget.patterns if budget.patterns is not None else title_patterns(criteria, titles)
        seeds = self.seeds if self.seeds is not None else load_seeds(criteria)
        for ats, token in seeds[:budget.searches]:
            if budget.stopped():
                return
            budget.event('search', board=f'{ats}:{token}', credits=0, cost_usd=0)
            rows, errors = self.feed(ats, token)
            matches = [row for row in rows if matches_title(row.get('title') or '', patterns)]
            budget.event('feed_fetch', board=f'{ats}:{token}', listed=len(rows), scanned=len(rows),
                         title_matches=len(matches), errors=errors)
            for row in matches:
                if budget.stopped():
                    return
                listed = employer_boards.posting_board(row.get('url'))
                if not listed or listed.ats != ats or listed.board.casefold() != token.casefold():
                    budget.event('filter_reject', company=token, job_title=row.get('title') or 'Unknown title',
                                 url=row.get('url'), reason='feed posting identity mismatch')
                    continue
                yield JobRecord(company=readable_company(row['company'], token=row['company'] == token),
                                company_token=token, title=row['title'], location=row['location'],
                                url=row['url'], posted_at=row.get('source_posted_at'),
                                description=row['description'], route=self.route, board=f'{ats}:{token}',
                                remote_status=row.get('remote_status', 'unknown'), apply_url=row['url'],
                                posting_flag=bool(row.get('posting_flag')), employment_type=row.get('employment_type'),
                                salary=row.get('salary'), detail_verified=True)
