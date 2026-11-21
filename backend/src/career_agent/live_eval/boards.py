"""Public ATS listings and exact posting checks. No browser, redirects or application endpoints."""
import re
from urllib.parse import urlsplit

import httpx

from .. import sources
from ..discovery_targets import DEFAULT_BOARD_LIMIT, EARLY_CAREER_ROLES
from ..employer_boards import parse_board, posting_board, read_board
from ..discovery import public_url
from ..job_identity import canonical_posting
from ..search_policy import linkedin_host
from ..store import now

DOMAINS = ['boards.greenhouse.io', 'job-boards.greenhouse.io', 'boards.eu.greenhouse.io',
           'job-boards.eu.greenhouse.io', 'jobs.lever.co', 'jobs.eu.lever.co',
           'jobs.ashbyhq.com', 'jobs.smartrecruiters.com', 'myworkdayjobs.com']
DEFAULT_TARGETS = {
    'roles': [*EARLY_CAREER_ROLES, 'AI implementation manager', 'technical project manager (AI)',
              'technical program manager (AI)'],
    'max_boards_per_run': DEFAULT_BOARD_LIMIT,
    'locations': ['Chicago, IL', 'Remote (US)'],
    'candidate_level': '',
    'exclude_levels': [],
    'boards': {'greenhouse': ['anthropic', 'databricks', 'scaleai', 'vercel', 'gleanwork', 'sproutsocial', 'tempus'],
               'lever': ['palantir', 'braze'],
               'ashby': ['openai', 'cohere', 'ramp', 'harvey', 'sierra', 'decagon'], 'smartrecruiters': []},
}


def workday_job(job):
    url = urlsplit(job['url'])
    host = re.fullmatch(r'([a-z0-9-]+)\.wd\d+\.myworkdayjobs\.com', url.hostname or '')
    path = re.fullmatch(r'/(?:[a-z]{2}-[A-Z]{2}/)?([\w-]+)(/job/(?:[\w%.~-]+/)*[\w%.~-]+)', url.path)
    if not host or not path or any(part in ('.', '..') for part in path[2].split('/')):
        return None
    endpoint = f'https://{url.hostname}/wday/cxs/{host[1]}/{path[1]}{path[2]}'
    info = sources.public_feed(endpoint).get('jobPostingInfo') or {}
    if (not info.get('jobReqId') or not info.get('jobDescription') or not info.get('title')
            or info.get('canApply') is False or info.get('isExpired') is True):
        return None
    return {'id': canonical_posting(job['url']), 'url': job['url'], 'title': info['title'],
            'company': host[1], 'location': info.get('location') or 'Unknown', 'remote_status': 'unknown',
            'description': sources.plain(info['jobDescription']), 'verification_url': endpoint,
            'last_checked_at': now(), 'availability': 'listed_at_source', 'source': 'workday'}


class BoardIndex:
    def __init__(self, limit=DEFAULT_BOARD_LIMIT):
        self.limit = limit
        self.boards = {}
        self.failures = []

    def get(self, ats, board, *, eu=False):
        key = (ats, board.casefold(), eu)
        if key not in self.boards:
            if len(self.boards) >= self.limit:
                return []
            jobs, errors = read_board(ats, board, eu=eu)
            self.boards[key] = jobs
            self.failures.extend({'ats': ats, **error} for error in errors)
        return self.boards[key]

    def verify(self, job):
        """Return employer evidence and method. Unresolved LinkedIn leads stay identification-only."""
        url = job['url']
        if not public_url(url):
            return None, 'Invalid public URL'
        host = urlsplit(url).hostname
        if linkedin_host(host):
            def normalized(s):
                return re.sub(r'[^a-z0-9]+', '', s.casefold())
            matches = [j for board in self.boards.values() for j in board
                       if normalized(j['company']) == normalized(job['company'])
                       and normalized(j['title']) == normalized(job['title'])
                       and normalized(job['location']) and normalized(job['location']) == normalized(j['location'])]
            if len(matches) == 1:
                return matches[0], 'Inferred from unique board employer, title and location'
            return None, 'LinkedIn identification only'
        board = posting_board(url)
        if board:
            if board.key not in self.boards and len(self.boards) >= self.limit:
                return None, 'Board read limit reached'
            rows = self.get(board.ats, board.board, eu=board.eu)
            listing = next((j for j in rows if canonical_posting(j['url']) == canonical_posting(url)), None)
            return listing, 'Listed in public board API' if listing else 'Absent from available board evidence'
        if host.endswith('.myworkdayjobs.com'):
            try:
                listing = workday_job(job)
            except (httpx.HTTPError, ValueError, KeyError, AttributeError, TypeError):
                listing = None
            return listing, 'Public Workday posting API' if listing else 'No public posting evidence'
        return None, 'Unsupported posting URL'
