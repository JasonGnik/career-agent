"""Public posting sources and link checks."""
from dataclasses import dataclass
from typing import Callable, Iterable, Protocol
from urllib.parse import urljoin

import httpx

from .. import employer_boards
from ..job_identity import canonical_posting
from .freehire import Freehire
from .linkedin_guest import LinkedInGuest
from .seed_boards import SeedBoards
from .public_boards import PublicBoards
from .criteria import Criteria, JobRecord


@dataclass
class BranchBudget:
    searches: int
    stopped: Callable[[], bool]
    event: Callable
    end_reason: str | None = None
    priority: Callable[[JobRecord], float] | None = None
    page_done: Callable | None = None

    def ordered(self, jobs):
        yield from sorted(jobs, key=self.priority, reverse=True) if self.priority else jobs
        if self.page_done:
            self.page_done()


class JobSource(Protocol):
    route: str

    def search(self, query: str, criteria: Criteria, budget: BranchBudget) -> Iterable[JobRecord]: ...


class MyGreenhouse:
    route = 'mygreenhouse'
    disabled_reason = 'MyGreenhouse is disabled. No source adapter is implemented.'

    def search(self, query, criteria, budget):
        budget.event('source_disabled', reason=self.disabled_reason)
        return ()


def source_registry(*, history=None):
    sources = {}
    for adapter in (MyGreenhouse(), Freehire(), LinkedInGuest(), PublicBoards(), SeedBoards(history=history)):
        sources[adapter.route] = adapter
    return sources


def link_ok(url, *, transport=None):
    """Follow only equivalent posting aliases on supported public boards."""
    board = employer_boards.posting_board(url)
    if not board or board.ats not in ('greenhouse', 'ashby'):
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
