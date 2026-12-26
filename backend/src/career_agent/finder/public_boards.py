"""Manual-application boards with a bounded public feed per employer."""
import json
import re
from dataclasses import replace
from pathlib import Path
from time import sleep

import httpx

from ..employer_boards import SLUG, smart_listing
from .titles import role_matcher
from .criteria import JobRecord
from .freehire import field_list, field_text, workplace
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


def _workable_place(row: dict) -> tuple[str, str]:
    primary = row.get('location')
    locations = row.get('locations') or [primary if isinstance(primary, dict) else row]
    if not isinstance(locations, list):
        locations = []
    visible = [p for p in locations if isinstance(p, dict) and not p.get('hidden')]
    places = [', '.join(field_list([p.get('city'), p.get('region') or p.get('state') or p.get('state_code'),
                                    p.get('country') or p.get('country_name') or p.get('country_code')]))
              for p in visible]
    mode = workplace(row.get('workplace_type'))
    modes = {workplace(p.get('workplace_type'), p.get('telecommuting')) for p in visible}
    if mode == 'unknown' and (not modes or modes == {'unknown'}):
        if isinstance(primary, dict) and not primary.get('hidden'):
            mode = workplace(primary.get('workplace_type'), primary.get('telecommuting'))
        if mode == 'unknown':
            mode = workplace(None, row.get('telecommuting'))
    elif mode == 'unknown' and len(modes) == 1:
        mode = modes.pop()
    return '; '.join(field_list(places)) or 'Unknown', mode


def _workable_salary(value: object) -> str | None:
    if not isinstance(value, dict):
        return None
    pay = dict(min=value.get('salary_from'), max=value.get('salary_to'), currency=value.get('salary_currency'))
    return freehire_salary({'salary': pay}, {})


def _workable(token, transport):
    page = _read(f'https://apply.workable.com/api/v1/widget/accounts/{token}?details=true', transport)
    for row in page['jobs']:
        # Widget v1 also uses state for the region. Confirm that against a location.
        state = row.get('state')
        if row.get('isInternal') or (state and state != 'published' and not any(
                isinstance(site, dict) and site.get('region') == state for site in row.get('locations') or [])):
            continue
        code = row.get('shortcode')
        if not isinstance(code, str) or not re.fullmatch(r'[A-Za-z0-9]{5,32}', code):
            continue
        url = f'https://apply.workable.com/j/{code}'
        if row.get('url') != url:
            continue
        location, mode = _workable_place(row)
        text = '\n'.join(field_text(row.get(k)) for k in ('description', 'requirements', 'benefits'))
        yield JobRecord(page['name'], row['title'], location, url,
                        field_text(row.get('published_on')) or None, text, PublicBoards.route, f'workable:{token}',
                        remote_status=mode, salary=_workable_salary(row.get('salary')),
                        site_seniority=field_text(row.get('experience')),
                        employment_type=field_text(row.get('employment_type')) or None,
                        apply_url=url, detail_verified=bool(text.strip()))


def _label(value: object) -> str:
    return field_text(value.get('label')) if isinstance(value, dict) else ''


def _smart(token, stopped, transport, relevant):
    endpoint = f'https://api.smartrecruiters.com/v1/companies/{token}/postings'
    page = _read(endpoint + '?limit=100&country=us', transport)
    for row in page['content'][:100]:
        if stopped():
            return
        listed = smart_listing(token, row)
        if (not listed or (relevant and not relevant(listed['title'])) or row.get('visibility') != 'PUBLIC'
                or (row.get('company') or {}).get('identifier', '').casefold() != token.casefold()):
            continue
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
        if verified['location'] == 'Unknown':
            verified['location'] = listed['location']
        listed = verified
        row = {**row, **detail}
        salary = freehire_salary({'salary': row.get('compensation')}, {})
        place = row.get('location') or {}
        mode = 'hybrid' if place.get('hybrid') is True else workplace(place.get('typeOfRemote'), place.get('remote'))
        yield JobRecord(listed['company'], listed['title'], listed['location'], listed['url'],
                        field_text(row.get('releasedDate')) or None, listed['description'], PublicBoards.route,
                        f'smartrecruiters:{token}', remote_status=mode, salary=salary, apply_url=listed['url'],
                        employment_type=_label(row.get('typeOfEmployment')) or None,
                        site_seniority=_label(row.get('experienceLevel')),
                        detail_verified=bool(listed['description']))


def read_board(ats, token, stopped=lambda: False, *, transport=None, relevant=None):
    if ats not in ('smartrecruiters', 'workable') or not SLUG.fullmatch(token):
        raise ValueError('Invalid public board')
    jobs = []
    try:
        listings = _workable(token, transport) if ats == 'workable' else _smart(token, stopped, transport, relevant)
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
        relevant = role_matcher(criteria, query)
        if criteria.auto_apply_only:
            return
        blocked = set()
        for ats, token in self.seeds[:budget.searches]:
            if budget.stopped():
                return
            if ats in blocked:
                continue
            board = f'{ats}:{token}'
            budget.event('search', board=board)
            jobs, errors = read_board(ats, token, budget.stopped, transport=self.transport, relevant=relevant)
            if any(error.get('backoff') for error in errors):
                blocked.add(ats)
            matches = [j for j in jobs if j.detail_verified and relevant(j.title, j.description)]
            budget.event('feed_fetch', board=board, listed=len(jobs), scanned=len(jobs),
                         title_matches=len(matches), off_title=sum(j.detail_verified for j in jobs) - len(matches), errors=errors)
            # Workable repeats a shortcode per location. Preserve all sites before Finder claims the URL.
            unique = {}
            for job in matches:
                if prior := unique.get(job.url):
                    mode = job.remote_status if job.remote_status == prior.remote_status else 'unknown'
                    job = replace(job, location=f'{prior.location}; {job.location}', remote_status=mode)
                unique[job.url] = job
            for job in budget.ordered(unique.values()):
                if budget.stopped():
                    return
                yield job
