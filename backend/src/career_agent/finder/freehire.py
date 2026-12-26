"""Read full public listings from Freehire's agent search endpoint."""
import json
import os
import re
from collections import deque
from threading import Lock
from time import monotonic, sleep

import httpx

from ..ats_schema import parse_deck_posting
from ..discovery import public_url
from .employer_url import SUPPORTED
from .titles import role_matcher
from .criteria import JobRecord
from .job_key import employer_name, readable_company
from .options import metro_groups
from .salary import freehire_salary
from .public_search import feed_result, read_public

COUNTRIES = {'us': 'us', 'usa': 'us', 'united states': 'us', 'ca': 'ca', 'canada': 'ca',
             'uk': 'gb', 'united kingdom': 'gb', 'germany': 'de', 'france': 'fr', 'brazil': 'br'}
REGIONS = {'global', 'eu', 'uk', 'north_america', 'latam', 'apac', 'mena', 'africa', 'cis'}
LEVELS = {'Internship': 'intern', 'Entry': 'junior', 'Associate': 'middle', 'Mid-Senior': 'senior',
          'Director': 'director', 'Executive': 'executive'}
PAGE_SIZE = 100
MAX_COUNTRIES = 3
RESULT_WINDOW = 10_000


def geography(places):
    # Values of one facet are alternatives. Different facet keys would be ANDed.
    groups = {}
    for place in places:
        key = place.strip().lower()
        if country := COUNTRIES.get(key):
            facet = ('countries', country)
        elif key.replace(' ', '_') in REGIONS:
            facet = ('regions', key.replace(' ', '_'))
        elif len(key) == 2 and key.isalpha():
            facet = ('countries', key)
        else:
            facet = ('cities', place.partition(',')[0].strip())
        groups.setdefault(facet[0], []).append(facet)
    return [list(dict.fromkeys(group)) for group in groups.values()]


def workplace_queries(criteria):
    local = criteria.local_workplace
    if local is None or local:
        # Both local modes also admit postings with an unspecified workplace.
        mode = [('work_mode', local[0].lower().replace('-', ''))] if local and len(local) == 1 else []
        # Give each metro its own cursor, grouping aliases of the same city.
        if criteria.anywhere:
            yield mode
        for metro_places in metro_groups(criteria.locations):
            for places in geography(metro_places):
                yield [*places, *mode]
    if criteria.remote_ok:
        for places in geography(criteria.remote_regions) or [[]]:
            yield [*places, ('work_mode', 'remote')]


def country_name(code):
    return {'us': 'United States', 'ca': 'Canada', 'gb': 'United Kingdom'}.get(code.lower(), code)


def ats_url(row):
    """Use a validated public posting identity without the per-job redirect."""
    source = row.get('source')
    board, _, key = field_text(row.get('external_id')).partition(':')
    if not board or not key:
        return ''
    if source == 'greenhouse':
        url = f'https://job-boards.greenhouse.io/{board}/jobs/{key}'
    elif source == 'lever':
        url = f'https://jobs.lever.co/{board}/{key}'
    elif source == 'ashby':
        url = f'https://jobs.ashbyhq.com/{board}/{key}'
    elif source == 'workday':
        url = f'https://{board}{key}'
    else:
        return ''
    posting = parse_deck_posting(url)
    return url if posting and posting.ats == source else ''


def posting_url(row):
    # Guest search often omits the employer URL; the public Freehire job page still identifies the posting.
    url = row.get('url') if isinstance(row.get('url'), str) else ''
    if url.strip() and public_url(url):
        return url.strip()
    slug = row.get('public_slug') if isinstance(row.get('public_slug'), str) else ''
    if not slug.strip():
        return ''
    return os.environ.get('FREEHIRE_API_URL', 'https://freehire.me').rstrip('/') + '/jobs/' + slug.strip()


def field_text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ''


def field_list(value: object) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)):
        return ()
    return tuple(dict.fromkeys(text for item in value if (text := field_text(item))))


def minimum_years(value: object) -> int | None:
    return value if type(value) is int and value >= 0 else None


def workplace(value: object, remote: object = None) -> str:
    mode = re.sub(r'[-_ ]', '', field_text(value).casefold())
    if mode in ('remote', 'hybrid', 'onsite'):
        return mode
    return 'remote' if remote is True else 'unknown'


def opening(row: dict) -> JobRecord | None:
    if row.get('closed_at') or row.get('source') == 'linkedin':
        return None
    token = row.get('company_slug')
    company = employer_name(row.get('company_display_name'), row.get('employer_name'), row.get('employer'),
                            row.get('company_name'), row.get('company'), token)
    display = company if company == row.get('company_display_name') else readable_company(company, token=company == token)
    direct = ats_url(row)
    title, url = row.get('title'), direct or posting_url(row)
    if not all(isinstance(value, str) and value.strip() for value in (title, company, url)) or not public_url(url):
        return None
    enrichment = row.get('enrichment')
    if not isinstance(enrichment, dict):
        enrichment = {}
    source_location = field_text(row.get('location')) or ', '.join(field_list(row.get('cities')))
    location = source_location
    country_codes = field_list(row.get('countries'))
    countries = [country_name(c) for c in country_codes]
    # A long country list marks a global listing ("UK; ad; ae; ... United States"). It would
    # otherwise satisfy the US region check, so keep only the employer's own location text.
    if countries and len(countries) <= MAX_COUNTRIES:
        location = '; '.join(filter(None, (location, *countries)))
    return JobRecord(display, title, location, url, field_text(row.get('posted_at')) or None,
                     field_text(row.get('description')), Freehire.route, 'freehire',
                     remote_status=workplace(row.get('work_mode'), row.get('remote')),
                     employment_type=field_text(row.get('employment_type')) or None,
                     site_seniority=field_text(row.get('experience_level')),
                     skills=field_list(row.get('skills')),
                     category=field_text(row.get('category')),
                     department=field_text(row.get('department')),
                     source_location=source_location, country_codes=country_codes,
                     salary=freehire_salary(row, enrichment),
                     experience_years_min=minimum_years(enrichment.get('experience_years_min')),
                     company_url=field_text(row.get('company_website') or row.get('company_domain') or row.get('company_url')),
                     company_linkedin_url=field_text(row.get('company_linkedin_url')),
                     company_token=token if isinstance(token, str) else None,
                     company_type=enrichment.get('company_type'), company_size=enrichment.get('company_size'),
                     apply_url=row.get('apply_url') if isinstance(row.get('apply_url'), str) else '',
                     direct_apply=bool(direct) or row.get('direct_apply') is True,
                     provider_id='freehire:' + str(row['public_slug']) if row.get('public_slug') else '')


class Freehire:
    route = 'freehire_search'
    batch_size = 5
    pages_per_search = 8

    def __init__(self, transport=None):
        self.transport = transport
        self.lock = Lock()
        self.next_request = 0.
        self.rate_limited = False

    def read_page(self, endpoint, params, budget):
        # One client serves every title batch in the run, including concurrent branches.
        with self.lock:
            if self.rate_limited:
                budget.end_reason = 'freehire rate limited'
                return None
            remaining = self.next_request - monotonic()
            if remaining > 0:
                sleep(remaining)
            if budget.stopped():
                return None
            budget.event('search')
            try:
                return read_public(endpoint, params, transport=self.transport)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 429:
                    self.rate_limited = True  # Back off for the remainder of this run.
                raise
            finally:
                self.next_request = monotonic() + .5  # Paginated guest reads also share a two-per-second limit.

    def search(self, query, criteria, budget):
        relevant = role_matcher(criteria, query)
        titles = (query,) if isinstance(query, str) else query
        terms = [re.sub(r'\s+OR\s+', ' ', t) for t in titles]
        params = [('q', ' OR '.join('title:' + t for t in terms)), ('description_format', 'text'),
                  ('limit', str(PAGE_SIZE))]
        if criteria.auto_apply_only:
            params.extend(('source', source) for source in SUPPORTED)
        if criteria.freehire_seniority_facet:
            params.extend(('seniority', LEVELS[v]) for v in criteria.experience_levels if v in LEVELS)
        if criteria.posted_within_days is not None:
            params.append(('posted_within_days', str(criteria.posted_within_days)))
        pages = deque((facets, 0) for facets in workplace_queries(criteria))
        endpoint = os.environ.get('FREEHIRE_API_URL', 'https://freehire.me').rstrip('/') + '/api/v1/agent/jobs/search'
        for _ in range(budget.searches):
            if not pages or budget.stopped():
                return
            facets, offset = pages.popleft()
            try:
                raw = self.read_page(endpoint, [*params, *facets, ('offset', str(offset))], budget)
                if raw is None:
                    return
                body = json.loads(raw)
                rows = body['data']
                if not isinstance(rows, list):
                    raise ValueError('Invalid search results')
                listings = [r for r in rows if isinstance(r, dict) and isinstance(r.get('title'), str)]
                matches = [r for r in listings if relevant(r['title'], field_text(r.get('description')))]
                feed_result(budget, 'freehire', len(rows), len(matches), off_title=len(listings) - len(matches))
                jobs = []
                for row in matches:
                    if budget.stopped():
                        return
                    job = opening(row)
                    if job:
                        jobs.append(job)
                    else:
                        budget.event('filter_reject', reason='invalid source identity', board='freehire', source=field_text(row.get('source')),
                                     company=row.get('company'), job_title=row['title'])
                yield from budget.ordered(jobs)
                next_offset = offset + PAGE_SIZE
                total = (body.get('meta') or {}).get('total', RESULT_WINDOW)
                if len(rows) == PAGE_SIZE and next_offset < total and next_offset + PAGE_SIZE <= RESULT_WINDOW:
                    pages.append((facets, next_offset))
            except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as exc:
                budget.end_reason = 'freehire search unavailable'
                feed_result(budget, 'freehire', 0, 0, exc)
                return
