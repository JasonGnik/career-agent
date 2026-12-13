"""Manual-application boards with a bounded public feed per employer."""
import json
import re
from dataclasses import replace
from pathlib import Path
from time import sleep

import httpx

from ..employer_boards import SLUG, smart_listing
from .criteria import JobRecord, matches_title, title_patterns
from .public_search import read_public
from .salary import freehire_salary

SEED_FILE = Path(__file__).with_suffix('.txt')


def load_seeds(path=SEED_FILE):
    seeds = []
    for line in path.read_text(encoding='utf-8').splitlines():
        ats, _, token = line.partition('#')[0].strip().partition(':')
        if ats in ('smartrecruiters', 'workable') and SLUG.fullmatch(token):
            seeds.append((ats, token))
    return list(dict.fromkeys(seeds))


def _read(url, transport):
    sleep(.25)
    return json.loads(read_public(url, transport=transport))


def _workable(token, transport):
    page = _read(f'https://apply.workable.com/api/v1/widget/accounts/{token}?details=true', transport)
    for row in page['jobs']:
        code = row.get('shortcode')
        if not isinstance(code, str) or not re.fullmatch(r'[A-Za-z0-9]{5,32}', code):
            continue
        url = f'https://apply.workable.com/j/{code}'
        if row.get('url') != url:
            continue
        places = [', '.join(filter(None, (p.get('city'), p.get('region') or p.get('state'), p.get('country'))))
                  for p in row.get('locations') or [row] if not p.get('hidden')]
        text = '\n'.join(row.get(k) or '' for k in ('description', 'requirements', 'benefits'))
        yield JobRecord(page['name'], row['title'], '; '.join(filter(None, places)) or 'Unknown', url,
                        row.get('published_on'), text, PublicBoards.route, f'workable:{token}',
                        remote_status='remote' if row.get('telecommuting') is True else 'unknown',
                        employment_type=row.get('employment_type'), apply_url=url, detail_verified=bool(text.strip()))


def _smart(token, patterns, stopped, transport):
    endpoint = f'https://api.smartrecruiters.com/v1/companies/{token}/postings'
    page = _read(endpoint + '?limit=100&country=us', transport)
    for row in page['content'][:100]:
        if stopped():
            return
        listed = smart_listing(token, row)
        if (not listed or row.get('visibility') != 'PUBLIC'
                or (row.get('company') or {}).get('identifier', '').casefold() != token.casefold()):
            continue
        salary = None
        if patterns is None or matches_title(listed['title'], patterns):
            try:
                detail = _read(f"{endpoint}/{row['id']}", transport)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in (404, 410) and 'retry-after' not in exc.response.headers:
                    continue
                raise
            verified = smart_listing(token, detail)
            if (not verified or verified['id'] != listed['id'] or detail.get('active') is not True
                    or detail.get('visibility') != 'PUBLIC'
                    or (detail.get('company') or {}).get('identifier', '').casefold() != token.casefold()):
                continue
            listed = verified
            row = detail
            salary = freehire_salary({'salary': detail.get('compensation')}, {})
        mode = 'hybrid' if (row.get('location') or {}).get('hybrid') is True else listed['remote_status']
        yield JobRecord(listed['company'], listed['title'], listed['location'], listed['url'],
                        listed['source_posted_at'], listed['description'], PublicBoards.route,
                        f'smartrecruiters:{token}', remote_status=mode, salary=salary, apply_url=listed['url'],
                        employment_type=(row.get('typeOfEmployment') or {}).get('label'),
                        detail_verified=bool(listed['description']))


def read_board(ats, token, patterns=None, stopped=lambda: False, *, transport=None):
    if ats not in ('smartrecruiters', 'workable') or not SLUG.fullmatch(token):
        raise ValueError('Invalid public board')
    jobs = []
    try:
        listings = _workable(token, transport) if ats == 'workable' else _smart(token, patterns, stopped, transport)
        for job in listings:
            if (all(isinstance(v, str) and v.strip() for v in (job.title, job.company))
                    and all(v is None or isinstance(v, str) for v in (job.posted_at, job.employment_type))):
                jobs.append(job)
        return jobs, []
    except httpx.HTTPStatusError as exc:
        return jobs, [{'board': token, 'reason': f'HTTP {exc.response.status_code}',
                       'backoff': exc.response.status_code == 429 or 'retry-after' in exc.response.headers}]
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        reason = 'Source unavailable or returned unsupported data'
    return jobs, [{'board': token, 'reason': reason}]


class PublicBoards:
    route = 'public_boards'
    batch_size = 10_000
    pages_per_search = 100

    def __init__(self, *, seeds=None, transport=None):
        self.seeds = load_seeds() if seeds is None else seeds
        self.transport = transport

    def search(self, query, criteria, budget):
        if criteria.auto_apply_only:
            return
        patterns = budget.patterns
        if patterns is None:
            patterns = title_patterns(criteria, (query,) if isinstance(query, str) else query)
        blocked = set()
        for ats, token in self.seeds[:budget.searches]:
            if budget.stopped():
                return
            if ats in blocked:
                continue
            board = f'{ats}:{token}'
            budget.event('search', board=board, credits=0, cost_usd=0)
            jobs, errors = read_board(ats, token, patterns, budget.stopped, transport=self.transport)
            if any(error.get('backoff') for error in errors):
                blocked.add(ats)
            matches = [j for j in jobs if j.detail_verified and matches_title(j.title, patterns)]
            budget.event('feed_fetch', board=board, listed=len(jobs), scanned=len(jobs),
                         title_matches=len(matches), errors=errors)
            # Workable repeats a shortcode per location. Preserve all sites before Finder claims the URL.
            unique = {}
            for job in matches:
                if prior := unique.get(job.url):
                    job = replace(job, location=f'{prior.location}; {job.location}')
                unique[job.url] = job
            for job in budget.ordered(unique.values()):
                if budget.stopped():
                    return
                yield job
