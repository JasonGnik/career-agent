"""Read known employer ATS boards through their public JSON APIs. No search engine, no cost."""
import os
import re
from pathlib import Path
from time import sleep

from .. import employer_boards
from .titles import role_matcher
from .criteria import JobRecord
from .freehire import field_list, field_text, minimum_years, workplace
from .job_key import readable_company

SEED_FILE = Path(__file__).with_name('seed_boards.txt')
ATS = ('greenhouse', 'ashby', 'lever')


def known_boards(store, scope):
    """Use this workspace's resolved posting URLs, including pre-discovery history."""
    with store.db() as db:
        urls = db.execute("""SELECT coalesce(nullif(json_extract(posting, '$.employer_url'), ''),
                                           json_extract(posting, '$.url'))
                             FROM finder_jobs WHERE scope=? ORDER BY id DESC LIMIT 2000""", (scope,))
        return [board for (url,) in urls if (board := employer_boards.posting_board(url))
                and board.ats in ATS and not board.eu]


def load_seeds(criteria=None, path=None, known=()):
    """Prefer explicit seeds and recent workspace history over the shipped list."""
    lines = list(getattr(criteria, 'seed_boards', None) or [])
    private = path or (Path(os.environ['CAREER_DATA_DIR']) / 'finder-seed-boards.txt'
                       if os.environ.get('CAREER_DATA_DIR') else None)
    if private and private.is_file():
        lines += private.read_text(encoding='utf-8').splitlines()
    lines.extend(f'{b.ats}:{b.board}' for b in known)
    lines += SEED_FILE.read_text(encoding='utf-8').splitlines()
    seeds = {}
    for line in lines:
        line = line.split('#', 1)[0].strip()
        match = re.fullmatch(r'(greenhouse|ashby|lever):([A-Za-z0-9][\w.-]{0,80})', line)
        if match and employer_boards.SLUG.fullmatch(match[2]):
            seeds.setdefault(line.casefold(), (match[1], match[2]))
    return list(seeds.values())


class SeedBoards:
    route = 'ats_board_seed'
    # One branch reads every board once; title batches would only re-read the same feeds.
    batch_size = 10_000
    pages_per_search = 300

    def __init__(self, feed=employer_boards.read_board, seeds=None, *, history=None, paused=None):
        self.feed, self.seeds = feed, seeds
        self.history = history
        self.paused = paused

    def boards(self, criteria):
        return self.seeds if self.seeds is not None else load_seeds(
            criteria, known=self.history() if self.history else ())

    def split_followed(self, criteria):
        followed = {key.casefold() for key in criteria.seed_boards}
        first, rest = [], []
        for ats, token in self.boards(criteria):
            (first if f'{ats}:{token}'.casefold() in followed else rest).append((ats, token))
        paused = set()
        return SeedBoards(self.feed, first, paused=paused), SeedBoards(self.feed, rest, paused=paused)

    def search(self, query, criteria, budget):
        relevant = role_matcher(criteria, query)
        paused = self.paused if self.paused is not None else set()
        for ats, token in self.boards(criteria)[:budget.searches]:
            if budget.stopped():
                return
            if ats in paused:
                continue
            sleep(.15)
            budget.event('search', board=f'{ats}:{token}')
            rows, errors = self.feed(ats, token)
            if any(error.get('reason') == 'HTTP 429' for error in errors):
                paused.add(ats)
            for error in errors:
                reason = error['reason']
                status = reason.removeprefix('HTTP ')
                budget.event('feed_error', board=f'{ats}:{token}', board_token=token, reason=reason,
                             http_status=int(status) if reason.startswith('HTTP ') and status.isdigit() else None,
                             error_type=error.get('error_type'))
            listings = [row for row in rows if isinstance(row, dict)
                       and all(field_text(row.get(key)) for key in ('url', 'title', 'company'))]
            matches = [row for row in listings if relevant(row['title'], field_text(row.get('description')))]
            budget.event('feed_fetch', board=f'{ats}:{token}', listed=len(rows), scanned=len(rows),
                         title_matches=len(matches), off_title=len(listings) - len(matches), errors=errors)
            jobs = []
            for row in matches:
                if budget.stopped():
                    return
                listed = employer_boards.posting_board(row.get('url'))
                if not listed or listed.ats != ats or listed.board.casefold() != token.casefold():
                    budget.event('filter_reject', company=token, job_title=row.get('title') or 'Unknown title',
                                 url=row.get('url'), reason='feed posting identity mismatch')
                    continue
                jobs.append(JobRecord(company=readable_company(row['company'], token=row['company'] == token),
                                company_token=token, title=row['title'], location=field_text(row.get('location')),
                                url=row['url'], posted_at=row.get('source_posted_at'),
                                description=field_text(row.get('description')), route=self.route, board=f'{ats}:{token}',
                                remote_status=workplace(row.get('remote_status')), apply_url=row['url'],
                                posting_flag=bool(row.get('posting_flag')), employment_type=row.get('employment_type'),
                                salary=row.get('salary'), detail_verified=True,
                                site_seniority=field_text(row.get('site_seniority')),
                                experience_years_min=minimum_years(row.get('experience_years_min')),
                                skills=field_list(row.get('skills'))))
            yield from budget.ordered(jobs)
