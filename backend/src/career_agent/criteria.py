"""Compare confirmed preferences with posted evidence. No model or external lookup."""
from datetime import date
import math
import re
from typing import Literal

from .career_interview import known_values
from .filters import contains_term
from .models import StrictModel
from .profile_projection import country_name


class Criterion(StrictModel):
    criterion: str
    status: Literal['met', 'miss', 'unknown']
    detail: str
    job_evidence: str | None


class CriteriaMatch(StrictModel):
    items: list[Criterion]
    met: int
    total: int


def criteria_from_facts(facts):
    values = known_values(facts)
    criteria = {k.removeprefix('criteria.'): v for k, v in values.items() if k.startswith('criteria.')}
    countries = {k.removeprefix('application.visa_sponsorship.'): v for k, v in values.items()
                 if k.startswith('application.visa_sponsorship.') and type(v) is bool}
    if countries:
        criteria['visa_sponsorship'] = countries
    return criteria


def _text(job, key):
    value = job.get(key)
    if isinstance(value, str) and value.strip().lower() not in ('', 'unknown', 'n/a'):
        return value.strip()
    return ''


def _number(value):
    if type(value) in (int, float) and 0 <= value <= 1_000_000_000_000:
        return value
    return None


def _item(name, result, detail, evidence=None):
    status = 'unknown' if result is None else 'met' if result else 'miss'
    return Criterion(criterion=name, status=status, detail=detail, job_evidence=evidence or None)


def _choices(name, choices, value):
    if not value:
        return _item(name, None, 'Posting does not give this information.')
    match = any(contains_term(value, option) for option in choices)
    return _item(name, match, f'{value} compared with {", ".join(choices)}.', value)


def _salary(job, floor):
    maximum = _number(job.get('salary_max'))
    currency = _text(job, 'salary_currency').upper()
    period = _text(job, 'salary_period').lower()
    evidence = f'{maximum:g} {currency} {period}'.strip() if maximum is not None else None
    if maximum is None or currency != floor['currency'] or period not in ('annual', 'year', 'yearly', 'annually', 'per year', 'per_year', 'yr'):
        return _item('salary_floor', None, 'An annual maximum in the chosen currency is required.', evidence)
    return _item('salary_floor', maximum >= floor['amount'],
                 f'Posted maximum {maximum:g} {currency} vs your annual floor {floor["amount"]} {currency}.', evidence)


def _travel(job, limit):
    pct = _number(job.get('travel_percent'))
    evidence = None
    if pct is not None and pct <= 100:
        evidence = f'{pct:g}%'
    else:
        # Tie the percentage to travel. Percentages elsewhere often describe unrelated metrics.
        pattern = (r'\btravel(?:\s+(?:required|requirement))?\s*[:=]?\s*(?:(?:up to|of|is|at most)\s+)?'
                   r'(\d{1,3}(?:\.\d+)?)\s*%|'
                   r'\b(?:up to\s+)?(\d{1,3}(?:\.\d+)?)\s*%\s+(?:business\s+)?travel\b')
        description = _text(job, 'description')
        matches = list(re.finditer(pattern, description, re.I))
        if len(matches) != 1:
            return _item('travel_limit', None, 'No single posted travel percentage.')
        match = matches[0]
        before, after = description[:match.start()], description[match.end():]
        if (re.search(r'(?:at least|minimum(?: of)?|more than|starting at)\s*$', before, re.I)
                or re.match(r'\s*(?:-|–|to|or more)\s*(?:\d|\b)', after, re.I)):
            return _item('travel_limit', None, 'Travel has no single comparable upper bound.', match[0])
        pct = float(match[1] or match[2])
        evidence = match[0]
        if pct > 100:
            return _item('travel_limit', None, 'Posted travel percentage is unclear.', evidence)
    return _item('travel_limit', pct <= limit, f'Travel up to {pct:g}% vs your limit {limit}%.', evidence)


def _headcount(value):
    """Compare only explicit employee counts. Labels like 'startup' have no fixed size."""
    text = str(value).lower().strip().replace(',', '')
    match = re.fullmatch(r'(\d{1,9})(?:\s*[-–]\s*(\d{1,9})|(\+))?(?:\s+employees)?', text)
    if match:
        low = int(match[1])
        high = math.inf if match[3] else int(match[2] or match[1])
        if low <= high:
            return low, high
    return None


def _company_size(job, sizes):
    value = job.get('company_size')
    if type(value) not in (str, int) or not str(value).strip() or str(value).lower() == 'unknown':
        return _item('company_sizes', None, 'No company size posted.')
    evidence = str(value)
    detail = f'Posted size {evidence} vs your choices {", ".join(sizes)}.'
    if evidence.casefold() in {s.casefold() for s in sizes}:
        return _item('company_sizes', True, detail, evidence)
    posted = _headcount(value)
    bands = [_headcount(s) for s in sizes]
    if posted and any(b and b[0] <= posted[0] and posted[1] <= b[1] for b in bands):
        return _item('company_sizes', True, detail, evidence)
    if posted and all(b and (b[1] < posted[0] or posted[1] < b[0]) for b in bands):
        return _item('company_sizes', False, detail, evidence)
    return _item('company_sizes', None, 'Size labels or overlapping ranges need clarification.', evidence)


def _date(job, earliest):
    posted = _text(job, 'start_date')
    try:
        result = date.fromisoformat(posted) >= date.fromisoformat(earliest)
    except ValueError:
        return _item('start_date', None, 'No comparable job start date.', posted)
    return _item('start_date', result, f'Job start {posted} vs your earliest date {earliest}.', posted)


def _sponsorship(job, countries):
    needs = {country_name(k).casefold() for k, v in countries.items() if v is True}
    country = country_name(_text(job, 'country'))
    if not country:
        return _item('visa_sponsorship', None, 'Posting does not identify the work country.')
    if country.casefold() not in needs:
        if any(country_name(k).casefold() == country.casefold() and v is False for k, v in countries.items()):
            return None  # There is no sponsorship requirement to score for this country.
        return _item('visa_sponsorship', None, f'Your sponsorship needs in {country} are unknown.', country)
    available = job.get('visa_sponsorship')
    if type(available) is bool:
        evidence = f'{country}: visa sponsorship {available}'
    else:
        description = _text(job, 'description')
        # A qualified or conditional offer isn't evidence that this role offers sponsorship.
        clause_end = r'(?=\s*(?:[.!;\n]|$))'
        no = re.search(r'\b(?:no (?:visa )?sponsorship(?: (?:is )?(?:available|provided|offered))?|'
                       r'(?:cannot|can.t|unable to|do(?:es)? not|will not) '
                       r'(?:(?:provide|offer) (?:visa )?sponsorship|sponsor(?: (?:visas|work visas))?)|'
                       r'(?:visa )?sponsorship (?:is )?(?:not available|unavailable|not provided))'
                       r'(?: for this (?:position|role))?\b' + clause_end,
                       description, re.I)
        # Consume the complete clause so “no sponsorship available” cannot count as a positive offer.
        yes = re.search(r'(?:^|[.!;\n])\s*(?:(?:we (?:offer|provide)|we can provide) (?:visa )?sponsorship|'
                        r'(?:visa )?sponsorship (?:is )?available)\b' + clause_end, description, re.I)
        if bool(no) == bool(yes):
            return _item('visa_sponsorship', None, f'No unambiguous sponsorship policy for {country}.', country)
        available = bool(yes)
        evidence = (yes or no)[0]
    return _item('visa_sponsorship', available, f'Employer sponsorship needed in {country}.', evidence)


def _deal_breakers(job, terms):
    for key in ('title', 'company', 'description'):
        text = _text(job, key)
        for term in terms:
            match = re.search(r'(?<!\w)' + re.escape(term) + r'(?!\w)', text, re.I)
            if match:
                # Cite a short, contiguous piece of the actual posting.
                evidence = text[max(0, match.start() - 35):match.end() + 35]
                return _item('deal_breakers', False, f'Posting mentions “{term}”.', evidence)
    return _item('deal_breakers', None, 'No listed keyword found. Silence does not establish the working conditions.')


def match_criteria(job: dict, criteria: dict) -> CriteriaMatch:
    """Count each expressed constraint once. Unknown items remain in the denominator."""
    items = []
    for name, field in [('target_roles', 'title'), ('locations', 'location'), ('remote', 'remote_status'),
                        ('industries', 'industry')]:
        if choices := criteria.get(name):
            value = _text(job, field)
            item = _choices(name, choices, value)
            if name == 'locations' and item.status == 'miss' and _text(job, 'remote_status') != 'onsite':
                item = _item(name, None, 'The posted location does not establish hiring eligibility in your locations.', value)
            items.append(item)
    for key, compare in [('salary_floor', _salary), ('travel_limit', _travel), ('company_sizes', _company_size),
                         ('start_date', _date), ('deal_breakers', _deal_breakers)]:
        value = criteria.get(key)
        if value is not None and value != []:
            items.append(compare(job, value))
    countries = criteria.get('visa_sponsorship', {})
    if any(v is True for v in countries.values()):
        item = _sponsorship(job, countries)
        if item:
            items.append(item)
    return CriteriaMatch(items=items, met=sum(i.status == 'met' for i in items), total=len(items))
