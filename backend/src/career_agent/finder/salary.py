"""Comparable salary evidence for the pre-judge floor. Unknown units stay unknown."""
import re

from ..ats_locations import label_country
from ..profile_import import US_CODES

ANNUAL = re.compile(r'\b(?:annual(?:ly)?|year(?:ly)?|yr|annum)\b', re.I)
USD = re.compile(r'\bUSD\b|US\$', re.I)
AMOUNT = r'(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?k?'
PAY = re.compile(rf'(?:up to\s+|max(?:imum)?\s+)?({AMOUNT})(?:\s*(?:[-–—]|to)\s*({AMOUNT}))?', re.I)
LABELS = re.compile(r'\b(?:for this (?:role|position)|the|is|of|a|an|at|per|base|salary|pay|range|rate|USD)\b'
                    r'|US\$|[$/:]', re.I)


def amount(value):
    number = float(value.lower().removesuffix('k').replace(',', ''))
    return number * 1000 if value.lower().endswith('k') else number


def stated_maximum(text, us_dollars, pick=max):
    if not ANNUAL.search(text) or not (USD.search(text) or (us_dollars and '$' in text)):
        return None
    # Only a fixed amount, explicit cap or closed range qualifies. Extra wording
    # (e.g. "starting at", "OTE", "bonus", "CAD" or "+") keeps it unverified.
    amounts = LABELS.sub(' ', ANNUAL.sub(' ', text)).strip(' .')
    match = PAY.fullmatch(' '.join(amounts.split()))
    if not match:
        return None
    return pick(amount(value) for value in match.groups() if value)


def annual_maximum(job):
    # Bare dollars are comparable only at an unambiguously US work site.
    site = re.sub(r'\bremote\b', '', job.location, flags=re.I).strip(' -,;')
    city, comma, state = site.rpartition(',')
    if comma and state.strip() in US_CODES and label_country(city) == 'United States':
        site = city
    us_dollars = label_country(site) == 'United States'
    if job.salary and (maximum := stated_maximum(job.salary, us_dollars)) is not None:
        return maximum
    # Salary-only lines in unstructured postings. If any advertised band is
    # ambiguous, avoid rejecting a multi-location or open-ended offer.
    lines = [line.strip(' -*•') for line in re.split(r'\n|(?<=[.!?])\s+', job.description)
             if re.search(r'\b(?:salary|base pay|USD)\b|\$\s*\d', line, re.I)]
    if not any(re.search(r'\b(?:salary|base pay)\b', line, re.I) for line in lines):
        return None
    maxima = [stated_maximum(line, us_dollars) for line in lines]
    return max(maxima) if maxima and None not in maxima else None


def freehire_salary(row, enrichment):
    pay = row.get('salary')
    if not isinstance(pay, dict) or not any(pay.get(key) is not None for key in ('min', 'max')):
        pay = {key: enrichment.get('salary_' + key) for key in ('min', 'max', 'period', 'currency')}
    low, high = pay.get('min'), pay.get('max')
    if type(low) not in (int, float):
        low = None
    if type(high) not in (int, float):
        high = None
    if low is None and high is None:
        return None
    if low is None:
        band = f'up to {high}'
    elif high is None:
        band = f'from {low}'
    else:
        band = f'{low}–{high}'
    return ' '.join(v for v in (pay.get('currency'), band, pay.get('period')) if isinstance(v, str) and v)


def annual_minimum(job):
    """Lowest annual USD base in the structured salary field only; prose stays unverified."""
    site = re.sub(r'\bremote\b', '', job.location, flags=re.I).strip(' -,;')
    city, comma, state = site.rpartition(',')
    if comma and state.strip() in US_CODES and label_country(city) == 'United States':
        site = city
    if not job.salary or re.search(r'\bup to\b', job.salary, re.I):
        return None
    return stated_maximum(job.salary.replace('from ', ''), label_country(site) == 'United States', pick=min)
