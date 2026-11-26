"""Read full public listings from Freehire's agent search endpoint."""
import json
import os
import re

import httpx

from ..ats_locations import label_country
from ..discovery import public_url
from ..profile_import import US_CODES
from .criteria import JobRecord, matches_title, title_patterns
from .options import CITIES
from .public_search import feed_result, read_public

COUNTRIES = {'us': 'us', 'usa': 'us', 'united states': 'us', 'ca': 'ca', 'canada': 'ca',
             'uk': 'gb', 'united kingdom': 'gb', 'germany': 'de', 'france': 'fr', 'brazil': 'br'}
REGIONS = {'global', 'eu', 'uk', 'north_america', 'latam', 'apac', 'mena', 'africa', 'cis'}
LEVELS = {'Internship': 'intern', 'Entry': 'junior', 'Associate': 'middle', 'Mid-Senior': 'senior',
          'Director': 'director', 'Executive': 'executive'}


def facets(criteria):
    params = []
    geography = [*criteria.locations, *(criteria.remote_regions if criteria.remote_ok else [])]
    if criteria.remote_ok and not criteria.remote_regions:
        geography = []  # Worldwide remote jobs can be outside the selected local metros.
    us_metros = {alias for city, aliases in CITIES.items() for alias in (city, *aliases)}
    for place in geography:
        key = place.strip().lower()
        if country := COUNTRIES.get(key):
            params.append(('countries', country))
        elif key.replace(' ', '_') in REGIONS:
            params.append(('regions', key.replace(' ', '_')))
        elif len(key) == 2 and key.isalpha():
            params.append(('countries', key))
        else:
            city, _, state = place.partition(',')
            params.append(('cities', city.strip()))
            if place in us_metros or state.strip() in US_CODES or label_country(place) == 'United States':
                params.append(('countries', 'us'))
    params.extend(('seniority', LEVELS[v]) for v in criteria.experience_levels if v in LEVELS)
    if criteria.posted_within_days is not None:
        params.append(('posted_within_days', str(criteria.posted_within_days)))
    return list(dict.fromkeys(params))


def country_name(code):
    return {'us': 'United States', 'ca': 'Canada', 'gb': 'United Kingdom'}.get(code.lower(), code)


def opening(row):
    title, company, url = (row.get(key) for key in ('title', 'company', 'url'))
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

    def __init__(self, transport=None):
        self.transport = transport

    def search(self, query, criteria, budget):
        titles = (query,) if isinstance(query, str) else query
        terms = [re.sub(r'\s+OR\s+', ' ', t) for t in titles]
        params = [('q', ' OR '.join('title:' + t for t in terms)), ('description_format', 'text'),
                  ('limit', '25'), *facets(criteria)]
        local = criteria.local_workplace if criteria.local_workplace is not None else ['On-site', 'Hybrid']
        modes = [v.lower().replace('-', '') for v in local] + (['remote'] if criteria.remote_ok else [])
        # The endpoint accepts one workplace per query. Rotate modes before paging any one mode.
        modes = [None] if len(modes) == 3 else modes
        patterns = budget.patterns if budget.patterns is not None else title_patterns(criteria, titles)
        pages = [(mode, 0) for mode in modes]
        endpoint = os.environ.get('FREEHIRE_API_URL', 'https://freehire.me').rstrip('/') + '/api/v1/agent/jobs/search'
        for _ in range(budget.searches):
            if not pages or budget.stopped():
                return
            mode, offset = pages.pop(0)
            params_page = [*params, ('offset', str(offset)), *([('work_mode', mode)] if mode else [])]
            budget.event('search', credits=0, cost_usd=0)
            try:
                body = json.loads(read_public(endpoint, params_page, transport=self.transport))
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
                if len(rows) == 25 and offset + 25 < (body.get('meta') or {}).get('total', 10000):
                    pages.append((mode, offset + 25))
            except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as exc:
                budget.end_reason = 'freehire search unavailable'
                feed_result(budget, 'freehire', 0, 0, exc)
                return
