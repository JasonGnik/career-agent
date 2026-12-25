"""Extract posting evidence without knowing who will review the job."""
from __future__ import annotations

import re
from functools import lru_cache
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING

from ..ats_locations import label_country
from ..experience import OPTIONAL, experience_evidence
from ..profile_import import US_CODES, US_STATES
from ..profile_projection import country_name
from .preferences import (ALTERNATIVE_STATUS, AUTH_REQUIRED, NO_SPONSOR, SPONSOR_OFFERED,
                          citizenship_requirement, mandatory)
from .qualifications import ManagementRequirement, requirements
from .rule_profile import CLEARANCES, DEGREES, FAMILIES, LEVELS, PLACES
from .salary import AMOUNT, amount
from .titles import title_phrase

if TYPE_CHECKING:
    from .criteria import JobRecord


@dataclass(frozen=True)
class YearRequirement:
    low: int
    high: int
    preferred: bool
    quote: str


@dataclass(frozen=True)
class JobFacts:
    company: str = ''
    places: tuple[str, ...] = ()
    site: str = ''
    mode: str | None = None
    years: tuple[float, float] | None = None
    management: tuple[ManagementRequirement, ...] = ()
    required_skills: tuple[str, ...] = ()
    year_requirements: tuple[YearRequirement, ...] = ()
    travel: tuple[int, int] | None = None
    families: tuple[str, ...] = ()
    level: str | None = None
    pay: float | None = None
    citizen_required: bool = False
    permanent_resident_ok: bool = False
    authorization_required: bool = False
    sponsorship: bool | None = None
    clearance: str | None = None
    clearance_sponsored: bool = False
    degree: str | None = None
    equivalent_experience: bool = False
    employment_type: str | None = None
    age_days: int | None = None
    history: tuple[str, ...] = ()


def _words(text: str) -> str:
    return ' ' + ' '.join(re.findall(r'[a-z0-9]+', text.casefold().replace('.', ''))) + ' '


def _phrases(key):
    return {family: {_words(term) for term in spec[key]} for family, spec in FAMILIES.items()}


TITLES = _phrases('x-title_words')
DUTIES = _phrases('x-duty_words')
CUSTOMER_WORK = re.compile(r' (?:customers?|partners?|clients?) facing | (?:with|for) (?:customers|partners|clients) ')


def job_families(title: str, description: str = '') -> tuple[str, ...]:
    name = _words(title_phrase(title))
    if ' program manager ' in name:
        if ' deployment ' in name or ' onboarding ' in name:
            return ('implementation_onboarding',)
        if ' customer ' in name:
            return ('customer_success',)
    matches = tuple(family for family, terms in TITLES.items() if any(term in name for term in terms))
    if matches and ' applied ai engineer ' not in name:
        return matches
    body = _words(description)
    if ' ai engineer ' in name:
        if CUSTOMER_WORK.search(name) or CUSTOMER_WORK.search(body):
            return ('forward_deployed_engineer',)
        if any(term in body for term in DUTIES['data_scientist_ml']):
            return ('data_scientist_ml',)
    if matches or not description:
        return matches
    scores = {family: sum(term in body for term in terms) for family, terms in DUTIES.items()}
    best = max(scores.values())
    return tuple(family for family, score in scores.items() if score == best and score)


CHICAGO_SUBURBS = (
    'Northfield', 'Deerfield', 'Northbrook', 'Glenview', 'Skokie', 'Lake Forest', 'Oak Park',
    'Downers Grove', 'Itasca', 'Rosemont', 'Des Plaines', 'Lombard', 'Lisle', 'Elk Grove Village',
    'Arlington Heights', 'Hoffman Estates', 'Buffalo Grove', 'Lincolnshire', 'Bannockburn', 'Vernon Hills',
)
ALIASES = {
    'chicago_il': ('Chicagoland', 'Naperville', 'Evanston', 'Schaumburg', 'Oak Brook',
                   *(f'{city} {state}' for city in CHICAGO_SUBURBS for state in ('IL', 'Illinois'))),
    'san_francisco_bay_area': ('SF', 'San Francisco', 'Bay Area', 'Oakland', 'San Jose', 'Palo Alto',
                               'Mountain View', 'Sunnyvale', 'Redwood City', 'San Mateo', 'Silicon Valley'),
    'new_york_ny': ('NYC', 'New York City', 'Brooklyn', 'Manhattan', 'Queens', 'Jersey City', 'Hoboken'),
    'washington_dc': ('DC', 'District of Columbia', 'Arlington VA', 'Arlington Virginia', 'Reston',
                      'Alexandria VA', 'McLean', 'Tysons', 'Falls Church', 'Bethesda', 'Silver Spring', 'Fairfax'),
    'seattle_wa': ('Bellevue WA', 'Redmond WA'),
    'boston_ma': ('Cambridge MA', 'Somerville MA'),
    'dallas_tx': ('DFW', 'Fort Worth', 'Plano TX', 'Irving TX'),
    'los_angeles_ca': ('Santa Monica', 'Culver City', 'Burbank CA'),
    'minneapolis_mn': ('Twin Cities', 'St Paul MN'),
    'raleigh_nc': ('Raleigh', 'Durham NC', 'Research Triangle'),
    'philadelphia_pa': ('Philly',),
}
METROS = {key: tuple(map(_words, (option['title'].split(',')[0], *ALIASES.get(key, ()))))
          for key, option in PLACES.items() if not key.startswith('remote_')}
METROS['washington_dc'] = tuple(map(_words, ALIASES['washington_dc']))
WORLD = re.compile(r'\b(?:worldwide|anywhere in the world|global|any country)\b', re.I)
USA = re.compile(r'\b(?:usa?|united states|north america)\b', re.I)
STATE = re.compile(r',\s*(?:' + '|'.join(US_CODES | US_STATES) + r')\b')
REMOTE = re.compile(r'\b(?:remote|anywhere|work from home)\b', re.I)
OFFICE_DAYS = re.compile(
    r'\b(?:this (?:role|position|job) is (?:fully |strictly |an? )?(?:on[- ]?site|in[- ]office|hybrid)|'
    r'(?:must|required to) (?:be able to )?work (?:on[- ]?site|in (?:the |our |person)|from (?:the |our )office)|'
    r'no remote option|not (?:a )?(?:fully )?remote(?: role| position)?|'
    r'(?:\d|one|two|three|four|five)(?:\s*[-–]\s*\w+)? days? (?:a|per|each) week (?:in|at|from) (?:the |our |an? )?(?:\w+ )?office|'
    r'(?:in[- ]office|on[- ]?site) (?:\d|one|two|three|four|five)(?:\s*[-–]\s*\w+)? days? (?:a|per) week|'
    r'(?:\d|one|two|three|four|five) (?:coordinated )?days? in (?:the |our )?office (?:a|per) week|'
    r'hybrid (?:role|position|schedule|work model) (?:based )?(?:in|at|from|out of))\b', re.I)
WORK_SITE = re.compile(
    r'\b(?:(?:work(?:site)? |office |job )?locations?\s*:|(?:hybrid|on[- ]?site|work|based|report) '
    r'(?:in|at|from|to|out of)\b|must (?:live|reside) in)\s*([^;!\n]{1,100})', re.I)
EITHER_SITE = re.compile(
    r'[.!]\s+[^.!?]{0,60}\b(?:based|work) (?:in|at|from|out of) either (?:location|site|office)\b', re.I)
REMOTE_ROLE = re.compile(r'\b(?:100%|fully|mainly|largely|work arrangement:|this (?:position|role) is) remote\b'
                         r'|\bremote[- ](?:eligible|position|role)\b|\bwork from anywhere\b|#LI-remote\b', re.I)


def metros(text: str) -> tuple[str, ...]:
    label = _words(text)
    cities = tuple(k for k, names in METROS.items() if any(name in label for name in names))
    if REMOTE.search(text):
        if WORLD.search(text):
            return (*cities, 'remote_worldwide', 'remote_us')
        if cities or USA.search(label) or STATE.search(text):
            return (*cities, 'remote_us')
    return cities


def legacy_place(city: str) -> str:
    """Only collapse exact legacy names and aliases into a preset metro."""
    name = _words(city)
    for key, aliases in METROS.items():
        if name in aliases or name == _words(PLACES[key]['title']):
            return key
    return 'city:' + ' '.join(city.split())


def remote_region_match(location: str, regions: list[str]) -> bool | None:
    """Honor country names from saved searches that predate the US metro picker."""
    if not regions or WORLD.search(location):
        return True
    accepted = {country_name(name).casefold() for name in regions}
    if 'united states' in accepted and 'remote_us' in metros('Remote ' + location):
        return True
    sites = REMOTE.sub('', location).strip(' -–—(),:')
    if not sites or sites.casefold() == 'unknown':
        return None
    for site in re.split(r'[;/|]|\s+(?:or|and|&)\s+', sites, flags=re.I):
        if label_country(site).casefold() in accepted:
            return True
        if any(country_name(part.strip()).casefold() in accepted for part in site.split(',')):
            return True
    return False


FOREIGN_REGION = re.compile(
    r'\b(?:EMEA|APAC|LATAM|EU|Europe|Asia|Africa|Latin America|South America|'
    r'London|Ontario|Vancouver,? BC|Haryana)\b', re.I)
OTHER_COUNTRY = re.compile(r'\b(?:(?<!new )Mexico|Costa Rica|Philippines|China|Poland|Belgium)\b', re.I)
US_SUFFIX = re.compile(r'(?<!-)\s(?:' + '|'.join(US_CODES | US_STATES) + r')$')


def outside_us(job: JobRecord, mode: str | None) -> bool:
    from .criteria import ISO_ALPHA2

    site = job.source_location or job.location
    if job.country_codes and 'us' not in job.country_codes:
        return mode == 'remote' or label_country(site) != 'United States'
    # Older Freehire records appended country facets to the employer's site label.
    if job.source_location is None and job.board == 'freehire':
        primary, *facets = site.split('; ')
        if facets and all(re.fullmatch('[a-z]{2}', f) or label_country(f) == f for f in facets):
            if all(f in ISO_ALPHA2 and f != 'us' for f in facets):
                return True
            if len(facets) > 1 or facets == ['United States']:
                site = primary
    if USA.search(_words(site)) or WORLD.search(site) or STATE.search(site) or US_SUFFIX.search(site):
        return False
    alternatives = re.split(r'[;/|&]|\b(?:or|and)\b', site, flags=re.I)
    if len(alternatives) > 1 and any(
            metros(part) or label_country(part) == 'United States' for part in alternatives):
        return False
    if re.search(r',\s*[A-Z]{2}$', site) and site[-2:].lower() in ISO_ALPHA2:
        return True
    if metros(site) and not OTHER_COUNTRY.search(site):
        return False
    if OTHER_COUNTRY.search(site) or FOREIGN_REGION.search(site) or re.search(r'\bRemote - IN\b', site):
        return True
    for part in re.split(r'[,;/|()]|\s+[-–—]\s+', REMOTE.sub('', site)):
        name = re.sub(r'^(?:in|within) (?:the )?', '', part.strip(' -–—:'), flags=re.I)
        country = label_country(re.sub(r'\s+(?:home )?office$', '', name, flags=re.I))
        if country and country != 'United States':
            return True
    return False


def work_sites(job: JobRecord) -> tuple[tuple[str, ...], str | None, str]:
    description = job.description.replace('*', '')
    location = job.location
    sites = []
    alternatives = []
    mandatory_site = False
    for match in WORK_SITE.finditer(description):
        site = re.split(r'\.\s+', match[1], maxsplit=1)[0]
        if metros(site) or STATE.search(site):
            sites.append(site)
            end = match.start(1) + len(site)
            prefix = description[max(0, match.start() - 20):match.start()]
            if (re.search(r'\b(?:[Ee]ither|[Oo]r)\b', site) or EITHER_SITE.match(description, end) or
                    re.search(r'\b(?:can|may) (?:also )?be $', prefix, re.I)):
                alternatives.append(site)
            if re.search(r'\b(?:must|required to)\s*$', prefix, re.I) or re.match(
                    r'(?:hybrid|on[- ]?site|must (?:live|reside))\b', match[0], re.I):
                mandatory_site = True
    mode = {'onsite': 'on_site', 'hybrid': 'hybrid', 'remote': 'remote'}.get(job.remote_status)
    if mandatory_site:
        if re.search(r'\bhybrid\b|\b[1-4] days? (?:a|per) week', description, re.I):
            mode = 'hybrid'
        elif re.search(r'\bon[- ]?site\b|\b(?:5|five) days? (?:a|per) week', description, re.I):
            mode = 'on_site'
        else:
            mode = None
    elif OFFICE_DAYS.search(description):
        mode = 'hybrid' if re.search(r'\bhybrid\b', description, re.I) else 'on_site'
    elif REMOTE_ROLE.search(description):
        mode = 'remote'
    elif re.search(r'\bhybrid\b', location, re.I) and not REMOTE.search(location):
        mode = 'hybrid'
    elif re.search(r'\b(?:on[- ]?site|in[- ]office|no remote|non[- ]remote|not remote)\b', location, re.I) and not mode:
        mode = 'on_site'
    elif REMOTE.search(location) and not mode:
        mode = 'remote'
    site = '; '.join(sites) if mandatory_site or not location else '; '.join([location, *alternatives])
    if outside_us(job, mode):
        return ('other',), mode, site
    if mode == 'remote':
        places = metros('Remote ' + location)
        remote = tuple(p for p in places if p.startswith('remote_'))
        if remote:
            return remote, mode, site
        if 'us' in job.country_codes:
            return ('remote_us',), mode, site
        if not REMOTE.sub('', location).strip(' -–—(),:'):
            return ('remote_worldwide', 'remote_us'), mode, site
        return (), mode, site
    cities = tuple(p for p in metros(site) if not p.startswith('remote_'))
    if cities:
        return cities, mode, site
    country = label_country(site)
    outside = (country and country != 'United States') or STATE.search(site)
    return ('other',) if outside else (), mode, site


LEVEL_TAGS = {_words(level).strip(): level for level in LEVELS}
LEVEL_TAGS.update(intern='internship', entry='entry_level', junior='entry_level', middle='associate',
                  mid='mid_senior_level', senior='mid_senior_level', lead='mid_senior_level')
LEVEL_TAGS['mid senior'] = 'mid_senior_level'
LEVEL_LINE = re.compile(
    r'\b(?:(?:level|engineer|developer|analyst|associate|consultant) (?:[1-9]|[ivx]+)|'
    r'junior|associate|mid[- ]level|senior|lead|staff|principal|director)\s*:', re.I)
NON_EXPERIENCE = re.compile(
    r"\b(?:\d+\s+years? (?:old|of age|of (?:innovation|growth|history|proven success))|"
    r"proud of (?:our )?\d+ years|with (?:over )?\d+ years of [^.;\n]{0,90}, (?:we|our)\b)", re.I)


def site_level(tag: str) -> str | None:
    return LEVEL_TAGS.get(_words((tag or '').partition('(')[0]).strip())


def _years(text: str, source: int | None) -> tuple[tuple[int, int] | None, tuple[YearRequirement, ...]]:
    # Separate requirements add constraints. Alternative levels are independent entry points.
    clean = re.sub(r'\*+', '', text)
    clean = re.sub(r'(?im)^([^\n:]+ (?:[1-9]|[ivx]+))\s*\n(?=\d+\+? years)', r'\1: ', clean)
    multi = LEVEL_LINE.search(clean) is not None
    clean = NON_EXPERIENCE.sub('', clean)
    clean = LEVEL_LINE.sub('Required: ', clean)
    clean = re.sub(r'\byears? operating\b', 'years working on', clean, flags=re.I)
    rows = experience_evidence({'description': clean}, for_finder=True)
    requirements = tuple(YearRequirement(row['years'], row['upper'], row['preferred'], row['quote'])
                         for row in rows if not row.get('uncertain'))
    bands = [(r.low, r.high) for r in requirements if not r.preferred]
    if not rows and source is not None and not OPTIONAL.search(text) and not NON_EXPERIENCE.search(text):
        return (source, source), ()
    select = min if multi else max
    return select(bands, default=None), requirements


def years_required(text: str, source: int | None = None) -> tuple[int, int] | None:
    return _years(text, source)[0]


PERCENT = re.compile(r'(?<![\d.])(\d{1,3})(?:\s*%?\s*(?:[-–—]|to)\s*(\d{1,3}))?\s*(?:%|percent\b)', re.I)


def travel_range(text: str) -> tuple[int, int] | None:
    bands = []
    for match in PERCENT.finditer(text):
        left = text[max(0, match.start() - 60):match.start()]
        right = text[match.end():match.end() + 50]
        if re.match(r'\s*(?:remote|bonus|commission|match)\b', right, re.I):
            continue
        if (re.search(r'\btravel\b[^.;%\n]*$', left, re.I) or
                re.match(r'\s*(?:of (?:your |the )?time )?(?:will be spent )?(?:domestic |international )?travel', right, re.I)):
            low, high = int(match[1]), int(match[2] or match[1])
            if low <= high <= 100:
                bands.append((low, high))
    if bands:
        return max(bands)
    if re.search(r'\b(?:no travel|travel:? (?:none|not required))\b', text, re.I):
        return 0, 0
    return None


MONEY = re.compile(
    rf'(?:US\$|USD|\$)\s*(?:up to\s*)?({AMOUNT})(?:\s*(?:[-–—]|to)\s*(?:US\$|USD|\$)?\s*({AMOUNT}))?', re.I)
PAY = re.compile(r'\b(?:salary|pay|base|compensation|wages?|hourly rate)\b', re.I)
FOREIGN = re.compile(r'\b(?:CAD|AUD|NZD|SGD|HKD|EUR|GBP)\b|(?:CA|AU|HK)\$', re.I)
NON_PAY = re.compile(
    r'\b(?:bonuses|bonus|budget|stipend|allowance|coverage|benefits?|revenue|funding|raised|'
    r'tuition|reimbursement|education(?:al)?|relocation|insurance)\b', re.I)
OPEN_PAY = re.compile(r'(?:starts? at|starting at|from|floor|minimum(?: of)?|at least)\s*:?\s*$', re.I)


def pay_ceiling(salary: str | None, text: str) -> float | None:
    for source, structured in ((salary or '', True), (text, False)):
        offers = []
        # A pay range heading often sits directly above the amounts.
        source = re.sub(r'\b((?:salary|pay|compensation)(?: range)?[ *:]*)\n\s*(?=US\$|USD|\$)',
                        r'\1 ', source, flags=re.I)
        for line in re.split(r'\n|(?<=[.!?])\s+', source):
            if FOREIGN.search(line) or (not structured and not PAY.search(line)):
                continue
            for match in MONEY.finditer(line):
                before, after = line[:match.start()], line[match.end():]
                qualifier = re.split(r'[,;+]|\b(?:plus|and)\b', after, maxsplit=1, flags=re.I)[0]
                if NON_PAY.search(before) or NON_PAY.search(qualifier):
                    continue
                if not match[2] and OPEN_PAY.search(before):
                    continue
                if re.match(r'\s*(?:\+|or more|and up|[mb]\b|[-–—])', after, re.I):
                    continue
                high = amount(match[2] or match[1])
                if re.search(r'\b(?:hour(?:ly)?|hr)\b', after[:18] + ' ' + before[-18:], re.I):
                    if high < 10000:
                        offers.append(high * 2080)
                elif high >= 10000 and not re.search(r'\b(?:month|week|day)(?:ly)?\b', after[:15], re.I):
                    offers.append(high)
        if offers:
            return max(offers)
    return None


CLEARANCE = re.compile(
    r'\b(public trust|ts\s*/\s*sci|top[- ]secret(?:\s*(?:/|with|\(ts/)\s*sci)?|secret|security clearance)\b', re.I)
DEGREE = re.compile(r"\b(associate|bachelor|master|ph\.?d|doctoral|doctorate)(?:['’]?s)?\b", re.I)
NEEDED = re.compile(r'\b(?:must|requires?|required|mandatory|minimum|hold|active|possess|ability to obtain)\b', re.I)
OPTIONAL_REQUIREMENT = re.compile(r"\b(?:may|might|could|not|never|no|optional|doesn't|don't)\b", re.I)
REQUIRED_HEADING = re.compile(
    r'(?:requirements(?: and qualifications)?|(?:required|minimum|basic) (?:qualifications|requirements|skills))', re.I)
DEGREE_REQUIRED = re.compile(
    r'\b(?:must (?:have|hold|possess)|requires?|required|mandatory|minimum(?!\s+\d)|requirements?(?=:))\b', re.I)


def credentials(text: str) -> dict:
    text = re.sub(r'\bU\.S\.(?:A\.)?', 'US', text.replace('*', ''), flags=re.I)
    facts = {}
    degrees, clearances = [], []
    section = None
    for clause in re.split(r'\n|;|(?<=[.!?])\s+', text):
        if not clause.strip():
            continue
        if NO_SPONSOR.search(clause) and not re.search(
                r'with or without|no (?:visa )?sponsorship (?:is )?required', clause, re.I):
            facts['sponsorship'] = False
        elif SPONSOR_OFFERED.fullmatch(clause.strip(' .')):
            facts['sponsorship'] = True
        heading = clause.strip(' :\t')
        if REQUIRED_HEADING.fullmatch(heading):
            section = 'required'
        elif re.fullmatch(r'(?:preferred|desired|bonus|nice to have)(?: qualifications| requirements| skills)?',
                          heading, re.I):
            section = 'preferred'
        elif re.fullmatch(r'(?:benefits|compensation(?: and benefits)?|what we offer|responsibilities|about us)',
                          heading, re.I):
            section = None
        if section == 'preferred' or OPTIONAL.search(clause):
            continue
        if mandatory(citizenship_requirement('united states'), clause):
            facts['citizen_required'] = True
            facts['permanent_resident_ok'] = bool(ALTERNATIVE_STATUS.search(clause))
        if mandatory(AUTH_REQUIRED, clause):
            facts['authorization_required'] = True
        if OPTIONAL_REQUIREMENT.search(clause):
            continue
        if NEEDED.search(clause) or re.search(r'\bclearance\s*:', clause, re.I):
            for match in CLEARANCE.finditer(clause):
                tag = match[1].casefold()
                if tag == 'secret' and not re.search(r'\b(?:clearance|active|dod|us)\b', clause, re.I):
                    continue
                level = ('top_secret_sci' if 'sci' in tag else 'top_secret' if 'top' in tag
                         else 'public_trust' if 'trust' in tag else 'secret')
                clearances.append(level)
                if re.search(r'\bobtain\b', clause, re.I):
                    facts['clearance_sponsored'] = True
        if section == 'required' or DEGREE_REQUIRED.search(clause):
            for match in DEGREE.finditer(clause):
                tag = match[1].casefold()
                if tag in ('associate', 'master') and not re.search(
                        r'\bdegree\b', clause, re.I) and not match[0].endswith(('s', 'S')):
                    continue
                degrees.append(tag if tag in DEGREES else 'doctorate')
                if re.search(r'\bor (?:an? )?equivalent\b|\bin lieu of\b', clause, re.I):
                    facts['equivalent_experience'] = True
    if clearances:
        facts['clearance'] = min(clearances, key=CLEARANCES.index)
    if degrees:
        facts['degree'] = min(degrees, key=DEGREES.index)
    return facts


EMPLOYMENT = {'fulltime': 'full_time', 'parttime': 'part_time', 'contract': 'contract',
              'temporary': 'temporary', 'temp': 'temporary', 'intern': 'internship', 'internship': 'internship'}


@lru_cache(maxsize=2048)
def extract(job: JobRecord, today: date) -> JobFacts:
    from .criteria import age_days

    places, mode, site = work_sites(job)
    management, required_skills = requirements(job.title, job.description)
    years, year_requirements = _years(job.description, job.experience_years_min)
    employment = re.sub(r'\(\s*\d[\d .–-]*(?:hours?|hrs?)\b[^()]*\)$', '', job.employment_type or '', flags=re.I)
    return JobFacts(
        company=job.company, places=places, mode=mode, site=site,
        management=management, required_skills=required_skills,
        years=years, year_requirements=year_requirements,
        travel=travel_range(job.description + '\n' + job.location),
        families=job_families(job.title, job.description), level=site_level(job.site_seniority),
        pay=pay_ceiling(job.salary, job.description),
        employment_type=EMPLOYMENT.get(_words(employment).replace(' ', '')), age_days=age_days(job.posted_at, today),
        **credentials(job.title + '\n' + job.description),
    )
