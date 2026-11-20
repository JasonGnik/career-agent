"""Public ATS listings and exact posting checks. No browser, redirects or application endpoints."""
import re
from html import unescape
from urllib.parse import urlsplit

import httpx

from .. import sources
from ..ats_schema import parse_posting
from ..discovery import public_url
from ..job_identity import canonical_posting
from ..search_policy import linkedin_host
from ..store import now

DOMAINS = ['boards.greenhouse.io', 'job-boards.greenhouse.io', 'boards.eu.greenhouse.io',
           'job-boards.eu.greenhouse.io', 'jobs.lever.co', 'jobs.eu.lever.co',
           'jobs.ashbyhq.com', 'myworkdayjobs.com']
SLUG = re.compile(r'[a-zA-Z0-9_-]{1,80}')
DEFAULT_TARGETS = {
    'roles': ['forward deployed engineer', 'solutions engineer', 'AI solutions engineer',
              'AI implementation manager', 'implementation consultant', 'technical project manager (AI)',
              'technical program manager (AI)'],
    'locations': ['Chicago, IL', 'Remote (US)'],
    'candidate_level': '',
    'exclude_levels': ['senior', 'staff', 'principal', 'lead', 'director', 'manager of managers', 'internship'],
    'boards': {'greenhouse': ['anthropic', 'databricks', 'scaleai', 'vercel', 'gleanwork', 'sproutsocial', 'tempus'],
               'lever': ['palantir', 'braze'],
               'ashby': ['openai', 'cohere', 'ramp', 'harvey', 'sierra', 'decagon']},
}


def parse_board(ats, board, body):
    rows = body if ats == 'lever' else body['jobs']
    if not isinstance(rows, list):
        raise ValueError('Invalid board listing')
    jobs = []
    for row in rows:
        if ats == 'lever':
            title, url = row['text'], row['hostedUrl']
            category = row.get('categories') or {}
            locations = category.get('allLocations') or [category.get('location') or 'Unknown']
            details = [row.get('descriptionPlain') or sources.plain(row.get('description') or '')]
            details.extend(f"{item['text']}\n{sources.plain(item['content'])}" for item in row.get('lists', []))
            remote = row.get('workplaceType')
        else:
            if row.get('isListed') is False:
                continue
            title, url = row['title'], row['jobUrl']
            locations = [row.get('location') or 'Unknown']
            locations += [x['location'] for x in row.get('secondaryLocations', []) if x.get('location')]
            country = (row.get('address') or {}).get('postalAddress', {}).get('addressCountry')
            if country:
                locations[0] += ', ' + country
            details = [row.get('descriptionPlain') or sources.plain(row.get('descriptionHtml') or '')]
            remote = row.get('workplaceType') or ('remote' if row.get('isRemote') else 'unknown')
        posting = parse_posting(url)
        if not posting or posting.ats != ats or posting.board.casefold() != board.casefold():
            continue
        jobs.append(dict(id=canonical_posting(url), title=title, company=board, url=url,
                         location='; '.join(locations), remote_status=(remote or 'unknown').lower(),
                         description='\n'.join(details)[:40_000], source=ats, last_checked_at=now()))
    return jobs


def read_board(ats, board, *, eu=False):
    if not SLUG.fullmatch(board):
        raise ValueError('Invalid board identifier')
    if ats == 'greenhouse':
        jobs, errors = sources.greenhouse([board], '', full_board=True)
        for job in jobs:
            # Custom careers URLs can identify the same requisition as the hosted board URL.
            job['listed_url'] = job['url']
            job['url'] = f"https://job-boards.greenhouse.io/{board}/jobs/{job['id'].rsplit(':', 1)[1]}"
            job['description'] = sources.plain(unescape(job['description']))
        return jobs, errors
    if ats == 'ashby':
        endpoint = f'https://api.ashbyhq.com/posting-api/job-board/{board}'
    elif ats == 'lever':
        host = 'api.eu.lever.co' if eu else 'api.lever.co'
        endpoint = f'https://{host}/v0/postings/{board}?mode=json'
    else:
        raise ValueError('Unknown ATS')
    try:
        return parse_board(ats, board, sources.public_feed(endpoint, max_bytes=40_000_000)), []
    except httpx.HTTPStatusError as exc:
        reason = f'HTTP {exc.response.status_code}'
    except (httpx.HTTPError, KeyError, ValueError, AttributeError, TypeError):
        reason = 'Source unavailable or returned unsupported data'
    return [], [{'board': board, 'reason': reason}]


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
    def __init__(self):
        self.boards = {}
        self.failures = []

    def get(self, ats, board, *, eu=False):
        key = (ats, board.casefold(), eu)
        if key not in self.boards:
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
        posting = parse_posting(url)
        if posting:
            if '.eu.greenhouse.io' in host:
                return None, 'EU Greenhouse feed unsupported'
            rows = self.get(posting.ats, posting.board, eu=host == 'jobs.eu.lever.co')
            listing = next((j for j in rows if canonical_posting(j['url']) == canonical_posting(url)), None)
            return listing, 'Listed in public board API' if listing else 'Absent from available board evidence'
        if host.endswith('.myworkdayjobs.com'):
            try:
                listing = workday_job(job)
            except (httpx.HTTPError, ValueError, KeyError, AttributeError, TypeError):
                listing = None
            return listing, 'Public Workday posting API' if listing else 'No public posting evidence'
        return None, 'Unsupported posting URL'
