"""Visible per-filter checks. Unknowns stay unknown; no fabricated LinkedIn metadata."""
from datetime import datetime, timezone
import re


def terms(value):
    return [t.strip().casefold() for t in value.split(',') if t.strip()]


def contains_term(text, term):
    return bool(re.search(r'(?<!\w)' + re.escape(term) + r'(?!\w)', text, re.I))


def preferred_locations(prefs):
    return prefs['locations'] if prefs.get('locations') is not None else ([prefs['location']] if prefs.get('location') else [])


def required(prefs, field):
    if field == 'salary_target': return False
    if field in ('salary_min', 'excluded_keywords', 'excluded_companies', 'posting_read'): return True
    field = {'remote_required': 'workplace_types', 'radius': 'location',
             'source_seniority': 'experience_levels', 'source_compensation_seniority': 'experience_levels'}.get(field, field)
    selected = prefs.get('must_have')
    return selected is None or field in selected


def is_required(check):
    return check.get('importance', 'required') == 'required'


def annotate_checks(checks, prefs):
    return [{**c, 'importance': 'required' if required(prefs, c['filter']) else 'preferred'} for c in checks]


def match_summary(checks):
    tradeoffs = [c['filter'].replace('_', ' ') for c in checks if c['status'] == 'conflict' and not is_required(c)]
    unknowns = [c['filter'].replace('_', ' ') for c in checks if c['status'] == 'unknown']
    return {'match_label': 'worth_considering' if tradeoffs else 'needs_checking' if unknowns else 'matches_preferences',
            'preference_tradeoffs': tradeoffs}


def check_filters(job, prefs):
    checks = []
    def add(name, status, detail):
        checks.append({'filter': name, 'status': status, 'detail': detail})
    text = (job['title'] + ' ' + job['description']).casefold()
    company = job['company'].casefold()
    for field, value in [('excluded_keywords', text), ('excluded_companies', company)]:
        selected = terms(prefs.get(field, ''))
        if selected:
            add(field, 'conflict' if any(contains_term(value, t) for t in selected) else 'clear', 'Checked against returned posting text')
    if prefs.get('companies'):
        add('companies', 'clear' if any(contains_term(company, t) for t in terms(prefs['companies'])) else 'conflict', 'Compared employer names')
    if prefs.get('keywords'):
        add('keywords', 'clear' if all(t in text for t in terms(prefs['keywords'])) else 'unknown', 'Missing keywords may reflect incomplete source text')
    for field, key in [('experience_levels', 'experience_level'), ('employment_types', 'employment_type'), ('workplace_types', 'remote_status')]:
        selected = prefs.get(field, [])
        if selected:
            value = job.get(key)
            add(field, 'unknown' if not value or value == 'unknown' else 'clear' if value in selected else 'conflict', f'Source value: {value or "unknown"}')
    if prefs.get('remote') == 'required':
        value = job.get('remote_status', 'unknown')
        add('remote_required', 'unknown' if value == 'unknown' else 'clear' if value == 'remote' else 'conflict', 'Remote eligibility must still be checked for your location')
    locations = preferred_locations(prefs)
    if locations:
        source_location = job.get('location', '').strip()
        match = any(contains_term(source_location, place.strip()) for place in locations)
        explicit_city = bool(re.fullmatch(r'[A-Za-z .\-]+,\s*[A-Z]{2}(?:,?\s*(?:USA|United States))?', source_location))
        requested_cities = all(',' in place or len(place.split()) <= 3 for place in locations)
        conflict = not match and explicit_city and requested_cities and job.get('remote_status') == 'onsite'
        add('location', 'clear' if match else 'conflict' if conflict else 'unknown',
            'Observed onsite city differs from selected locations' if conflict else 'Any selected location can match; remote hiring geography may need verification')
    if prefs.get('radius_miles') is not None:
        add('radius', 'unknown', 'No geocoded distance available; radius is used in the search query')
    if prefs.get('posted_within_days'):
        try:
            posted = datetime.fromisoformat(job.get('source_posted_at') or '').replace(tzinfo=timezone.utc)
            age = (datetime.now(timezone.utc) - posted).total_seconds() / 86400
            status = 'unknown' if age < 0 else 'clear' if age <= prefs['posted_within_days'] else 'conflict'
        except (ValueError, TypeError):
            status = 'unknown'
        add('posted_within_days', status, 'Employer posting date only, never index/update date')
    if prefs.get('salary_min') is not None:
        value = job.get('salary_max') if job.get('salary_max') is not None else job.get('salary_min')
        known = value is not None and job.get('salary_currency') == prefs['salary_currency'] and job.get('salary_period') == 'annual'
        add('salary_min', 'unknown' if not known else 'clear' if value >= prefs['salary_min'] else 'conflict',
            'Advertised annual range can reach your minimum; the offer and salary floor are not guaranteed' if known and value >= prefs['salary_min']
            else 'Annual advertised range; no currency or hourly conversion inferred')
    if prefs.get('salary_target') is not None:
        value = job.get('salary_max') if job.get('salary_max') is not None else job.get('salary_min')
        known = value is not None and job.get('salary_currency') == prefs['salary_currency'] and job.get('salary_period') == 'annual'
        add('salary_target', 'unknown' if not known else 'clear' if value >= prefs['salary_target'] else 'conflict',
            'Desired pay is a preference, not a minimum or an offer guarantee')
    for field in ('industries', 'constraints'):
        if prefs.get(field):
            add(field, 'unknown', 'Requires model assessment and source verification')
    return annotate_checks(checks, prefs)


def apply_filters(jobs, preferences):
    accepted, excluded = [], []
    for job in jobs:
        checks = check_filters(job, preferences)
        statuses = {c['status'] for c in checks if is_required(c)}
        row = {**job, 'filter_checks': checks, **match_summary(checks)}
        if 'conflict' in statuses or ('unknown' in statuses and preferences.get('unknown_policy') == 'exclude'):
            excluded.append({'id': job['id'], 'checks': checks})
        else:
            accepted.append(row)
    return accepted, excluded
