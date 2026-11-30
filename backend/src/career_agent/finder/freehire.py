"""Read full public listings from Freehire's agent search endpoint."""
import json
import os
import re
from collections import deque
from threading import Lock
from time import monotonic, sleep

import httpx

from ..discovery import public_url
from .criteria import JobRecord, matches_title, title_patterns
from .public_search import feed_result, read_public

COUNTRIES = {'us': 'us', 'usa': 'us', 'united states': 'us', 'ca': 'ca', 'canada': 'ca',
             'uk': 'gb', 'united kingdom': 'gb', 'germany': 'de', 'france': 'fr', 'brazil': 'br'}
REGIONS = {'global', 'eu', 'uk', 'north_america', 'latam', 'apac', 'mena', 'africa', 'cis'}
LEVELS = {'Internship': 'intern', 'Entry': 'junior', 'Associate': 'middle', 'Mid-Senior': 'senior',
          'Director': 'director', 'Executive': 'executive'}
PAGE_SIZE = 100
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
        for places in geography(criteria.locations):
            yield [*places, *mode]
    if criteria.remote_ok:
        for places in geography(criteria.remote_regions) or [[]]:
            yield [*places, ('work_mode', 'remote')]


def country_name(code):
    return {'us': 'United States', 'ca': 'Canada', 'gb': 'United Kingdom'}.get(code.lower(), code)


def posting_url(row):
    # Guest search often omits the employer URL; the public Freehire job page still identifies the posting.
    url = row.get('url') if isinstance(row.get('url'), str) else ''
    if url.strip() and public_url(url):
        return url.strip()
    slug = row.get('public_slug') if isinstance(row.get('public_slug'), str) else ''
    if not slug.strip():
        return ''
    return os.environ.get('FREEHIRE_API_URL', 'https://freehire.me').rstrip('/') + '/jobs/' + slug.strip()


def opening(row):
    title, company, url = row.get('title'), row.get('company'), posting_url(row)
    if not all(isinstance(value, str) and value.strip() for value in (title, company, url)) or not public_url(url):
        return None
    if not all(isinstance(row.get(key) or '', str) for key in ('location', 'description', 'work_mode', 'posted_at')):
        return None
    enrichment = row.get('enrichment') or {}
    location = row.get('location') or ', '.join(row.get('cities') or [])
    countries = [country_name(c) for c in (row.get('countries') or []) if isinstance(c, str)]
    if countries:
        location = '; '.join(filter(None, (location, *countries)))
    low, high = enrichment.get('salary_min'), enrichment.get('salary_max')
    salary = '–'.join(str(n) for n in (low, high) if isinstance(n, (int, float)))
    return JobRecord(company, title, location, url, row.get('posted_at'), row.get('description') or '',
                     Freehire.route, 'freehire', remote_status=row.get('work_mode') or 'unknown',
                     employment_type=enrichment.get('employment_type'),
                     salary=(f"{enrichment.get('salary_currency') or ''} {salary}".strip() if salary else None),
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
            budget.event('search', credits=0, cost_usd=0)
            try:
                return read_public(endpoint, params, transport=self.transport)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 429:
                    self.rate_limited = True  # Back off for the remainder of this run.
                raise
            finally:
                self.next_request = monotonic() + .25  # At most 240 requests/minute.

    def search(self, query, criteria, budget):
        titles = (query,) if isinstance(query, str) else query
        terms = [re.sub(r'\s+OR\s+', ' ', t) for t in titles]
        params = [('q', ' OR '.join('title:' + t for t in terms)), ('description_format', 'text'),
                  ('limit', str(PAGE_SIZE))]
        params.extend(('seniority', LEVELS[v]) for v in criteria.experience_levels if v in LEVELS)
        if criteria.posted_within_days is not None:
            params.append(('posted_within_days', str(criteria.posted_within_days)))
        patterns = budget.patterns if budget.patterns is not None else title_patterns(criteria, titles)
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
                matches = [r for r in rows if isinstance(r, dict) and isinstance(r.get('title'), str)
                           and matches_title(r['title'], patterns)]
                feed_result(budget, 'freehire', len(rows), len(matches))
                for row in matches:
                    if budget.stopped():
                        return
                    job = opening(row)
                    if job:
                        yield job
                    else:
                        budget.event('filter_reject', reason='invalid source identity',
                                     company=row.get('company'), job_title=row['title'])
                next_offset = offset + PAGE_SIZE
                total = (body.get('meta') or {}).get('total', RESULT_WINDOW)
                if len(rows) == PAGE_SIZE and next_offset < total and next_offset + PAGE_SIZE <= RESULT_WINDOW:
                    pages.append((facets, next_offset))
            except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as exc:
                budget.end_reason = 'freehire search unavailable'
                feed_result(budget, 'freehire', 0, 0, exc)
                return
