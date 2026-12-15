"""Bounded site searches lead to official board feeds. Search snippets never become jobs."""
from dataclasses import dataclass
from itertools import islice
from typing import Callable, Iterable, Protocol
from urllib.parse import urljoin, urlsplit

import httpx

from .. import employer_boards, tavily_search
from ..employer_boards import Board
from ..job_identity import canonical_posting
from .freehire import Freehire, field_list, field_text, minimum_years, workplace
from .job_key import readable_company
from .linkedin_guest import LinkedInGuest
from .seed_boards import SeedBoards
from .public_boards import PublicBoards
from .criteria import Criteria, JobRecord, matches_title, title_patterns

DOMAINS = {
    'greenhouse_site_search': ('job-boards.greenhouse.io', 'boards.greenhouse.io'),
    'ashby_site_search': ('jobs.ashbyhq.com',),
}


@dataclass
class BranchBudget:
    searches: int
    stopped: Callable[[], bool]
    event: Callable
    patterns: frozenset[frozenset[str]] | None = None
    end_reason: str | None = None
    priority: Callable[[JobRecord], float] | None = None

    def ordered(self, jobs):
        return sorted(jobs, key=self.priority, reverse=True) if self.priority else jobs


class JobSource(Protocol):
    route: str

    def search(self, query: str, criteria: Criteria, budget: BranchBudget) -> Iterable[JobRecord]: ...


class MyGreenhouse:
    route = 'mygreenhouse'
    disabled_reason = 'MyGreenhouse is disabled. No source adapter is implemented.'

    def search(self, query, criteria, budget):
        budget.event('source_disabled', reason=self.disabled_reason)
        return ()


def discovered_board(url, domains, ats):
    board = employer_boards.posting_board(url)
    try:
        parts = urlsplit(url)
        if parts.hostname not in domains:
            return None
        if board and board.ats == ats:
            return board
        # Search can return the board home itself. Accept exactly one public tenant slug.
        token = parts.path.strip('/')
        if (parts.scheme == 'https' and parts.port in (None, 443) and parts.username is None
                and parts.password is None and employer_boards.SLUG.fullmatch(token)):
            return Board(ats, token)
    except (ValueError, TypeError, AttributeError):
        pass
    return None


class BoardSource:
    def __init__(self, route, search, feed):
        self.route = route
        self.domains = DOMAINS[route]
        self.ats = route.removesuffix('_site_search')
        self.search_index = search
        self.feed = feed

    def search(self, query, criteria, budget):
        sites = ' OR '.join(f'site:{domain}' for domain in self.domains)
        patterns = budget.patterns if budget.patterns is not None else title_patterns(criteria, [query])
        seen = set()
        qualifiers = ['', *criteria.locations, *(['remote'] if criteria.remote_ok else []),
                      *criteria.must_have_keywords]
        for qualifier in islice(dict.fromkeys(qualifiers), budget.searches):
            if budget.stopped():
                return
            phrase = f'{sites} "{query}" {qualifier}'[:300].rstrip()
            urls, credits = self.search_index(phrase, self.domains, criteria, self.route)
            budget.event('search', query=phrase, urls=urls, credits=credits,
                         cost_usd=credits * criteria.tavily_credit_usd)
            for url in urls:
                board = discovered_board(url, self.domains, self.ats)
                if not board or board.key in seen:
                    continue
                if budget.stopped():
                    return
                seen.add(board.key)
                rows, errors = self.feed(board.ats, board.board, eu=board.eu)
                matches = [row for row in rows if matches_title(row.get('title') or '', patterns)]
                budget.event('feed_fetch', board=board.label, discovery_url=url, listed=len(rows), scanned=len(rows),
                             title_matches=len(matches), errors=errors)
                for error in errors:
                    reason = error['reason']
                    status = reason.removeprefix('HTTP ')
                    budget.event('feed_error', board=board.label, board_token=board.board, reason=reason,
                                 http_status=int(status) if reason.startswith('HTTP ') and status.isdigit() else None,
                                 error_type=error.get('error_type'))
                for row in matches:
                    if budget.stopped():
                        return
                    listed = employer_boards.posting_board(row.get('url'))
                    if not listed or listed.key != board.key:
                        identity = {'company': row.get('company') or board.board,
                                    'job_title': row.get('title') or 'Unknown title', 'url': row.get('url')}
                        budget.event('found', **identity)
                        budget.event('filter_reject', **identity, reason='feed posting identity mismatch')
                        continue
                    yield JobRecord(company=readable_company(row['company'], token=row['company'] == board.board),
                                    company_token=board.board, title=row['title'], location=row['location'],
                                    url=row['url'], posted_at=field_text(row.get('source_posted_at')) or None,
                                    description=row['description'], route=self.route, board=board.label,
                                    remote_status=workplace(row.get('remote_status')), discovery_url=url,
                                    posting_flag=bool(row.get('posting_flag')),
                                    employment_type=field_text(row.get('employment_type')) or None,
                                    salary=field_text(row.get('salary')) or None,
                                    site_seniority=field_text(row.get('site_seniority')),
                                    experience_years_min=minimum_years(row.get('experience_years_min')),
                                    skills=field_list(row.get('skills')))


def live_index(provider, store, scope, run_id):
    def search(query, domains, criteria, route):
        result, credits, _ = tavily_search.metered_search(
            provider, query, list(domains), criteria.posted_within_days, store, scope, run_id,
            credit_usd=criteria.tavily_credit_usd, trace={'route': route})
        return [r['url'] for r in result['results'][:10]
                if isinstance(r, dict) and isinstance(r.get('url'), str)], credits
    return search


def source_registry(search, feed=employer_boards.read_board, *, optional_sources=(), history=None):
    sources = {route: BoardSource(route, search, feed) for route in DOMAINS}
    for adapter in (MyGreenhouse(), Freehire(), LinkedInGuest(), PublicBoards(), SeedBoards(feed, history=history), *optional_sources):
        sources[adapter.route] = adapter
    return sources


def link_ok(url, *, transport=None):
    """Follow only equivalent posting aliases on supported public boards."""
    board = employer_boards.posting_board(url)
    if not board or board.ats + '_site_search' not in DOMAINS:
        return False
    key = canonical_posting(url)
    try:
        with httpx.Client(transport=transport, timeout=8, follow_redirects=False) as client:
            for _ in range(4):
                with client.stream('GET', url) as response:
                    if response.is_success:
                        return True
                    if not response.is_redirect or not response.headers.get('location'):
                        return False
                    url = urljoin(url, response.headers['location'])
                    if not employer_boards.posting_board(url) or canonical_posting(url) != key:
                        return False
    except (httpx.HTTPError, ValueError):
        pass
    return False
