"""Private Finder settings and deterministic checks on employer-supplied evidence."""
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from ..ats_locations import label_country
from ..employer_boards import words
from ..filters import contains_term
from ..profile_import import US_CODES, US_STATES
from ..profile_projection import country_name
from ..tavily_search import BASIC_CREDIT_USD
from .job_key import board_employer, company_slug
from .employer_url import demo_board
from .levels import LEVELS, RANK, highest, posting_level, secondary_levels, years_stage
from .salary import annual_maximum, annual_minimum
from .yaml_config import read_mapping

NOTE_LIMIT = 4000
Term = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


Duty = Literal['direct_reports', 'daily_operations', 'revenue_target']


class Criteria(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False, hide_input_in_errors=True)
    target_roles: list[Term] = Field(default_factory=list)
    seed_titles: list[Term] = Field(default_factory=list)
    locations: list[Term] = Field(default_factory=list)
    local_workplace: list[Literal['On-site', 'Hybrid']] | None = None
    experience_years: int | None = Field(default=None, ge=0)
    years_tolerance: int = Field(default=2, ge=0)
    employment_types: list[Term] = Field(default_factory=list)
    open_to_relocation: bool = False

    @model_validator(mode='before')
    @classmethod
    def retire_management_filter(cls, values):
        if isinstance(values, dict) and 'individual_contributor_only' in values:
            return {k: v for k, v in values.items() if k != 'individual_contributor_only'}
        return values

    experience_levels: list[Term] = Field(default_factory=list)
    selection_guidance: list[str] = Field(default_factory=list)
    preference_checks: list[Term] = Field(default_factory=list)
    remote_ok: bool = True
    remote_regions: list[Term] = Field(default_factory=lambda: ['US'])
    max_years_required: int | None = Field(default=None, ge=0)
    excluded_title_terms: list[Term] = Field(default_factory=list)
    candidate_notes: str = Field(default='', max_length=NOTE_LIMIT)
    auto_apply_only: bool = True
    prefer_startups: bool = False
    preferred_companies: list[Term] = Field(default_factory=list)
    excluded_companies: list[Term] = Field(default_factory=list)
    required_duties: list[Duty] = Field(default_factory=list)
    strict_seniority: bool = False
    strict_territory: bool = False
    require_published_floor: bool = False
    salary_min: int | None = Field(default=None, ge=0)
    # Optional. Entry/Associate searches can veto a pay band that *starts* at or above this.
    # Off by default: a high floor is not treated as senior on its own.
    associate_pay_ceiling: int | None = Field(default=None, ge=0)
    # Applies only to consent for automatic submission, never to review.
    apply_threshold: float = Field(default=60, ge=0, le=100)
    # Freehire's own seniority tags hide most US listings (7 vs 158 rule-passing jobs in one week).
    # Off by default: Finder's year, title and pay vetoes do the levelling instead.
    freehire_seniority_facet: bool = False
    # Extra "ats:token" boards for the ats_board_seed route, on top of finder/seed_boards.txt.
    seed_boards: list[Term] = Field(default_factory=list)
    must_have_keywords: list[Term] = Field(default_factory=list)
    dealbreakers: list[Term] = Field(default_factory=list)
    # Limits model judgments per run. Discovery and saving continue after this many.
    target_count: int = Field(default=20, ge=0)
    per_branch_search_budget: int = Field(default=1, ge=0)
    posted_within_days: int | None = Field(default=None, ge=0)
    preferred_posting_days: int | None = Field(default=None, ge=1)
    backlog_cap: int = Field(default=120, gt=0)  # Accepted for legacy settings only.
    recency_bonus: float = Field(default=5, ge=0)
    tavily_credit_usd: float = Field(default=BASIC_CREDIT_USD, gt=0)
    enabled_routes: list[Term]

    @field_validator('enabled_routes', 'seed_titles')
    @classmethod
    def distinct(cls, items):
        if len({item.casefold() for item in items}) != len(items):
            raise ValueError('Use distinct entries')
        return items

    @property
    def entry_or_associate_only(self):
        return bool(self.experience_levels) and set(self.experience_levels) <= {'Entry', 'Associate'}

    def prefers(self, company):
        return matches_company(company, self.preferred_companies)

    def validate_for_run(self):
        if not self.target_roles or not (self.locations or self.remote_ok):
            raise ValueError('Add at least one target role and a location or remote.')
        if not self.enabled_routes:
            raise ValueError('Select at least one search route.')
        if self.auto_apply_only and set(self.enabled_routes) == {'public_boards'}:
            raise ValueError('Select a supported board source or allow manual applications for SmartRecruiters and Workable.')

    @classmethod
    def load(cls, path: Path):
        from .options import FileSelections, derive_file
        data = read_mapping(path.read_text(encoding='utf-8'))
        if 'enabled_routes' in data:
            return cls.model_validate(data)
        return derive_file(FileSelections.model_validate(data))


@dataclass(frozen=True)
class JobRecord:
    company: str
    title: str
    location: str
    url: str
    posted_at: str | None
    description: str
    route: str
    board: str
    remote_status: str = 'unknown'
    discovery_url: str = ''
    employment_type: str | None = None
    salary: str | None = None
    posting_flag: bool = False
    provider_id: str = ''
    detail_verified: bool = False
    experience_years_min: int | None = None
    company_token: str | None = None
    company_type: str | None = None
    company_size: str | None = None
    apply_url: str = ''
    direct_apply: bool = False
    site_seniority: str = ''
    skills: tuple[str, ...] = ()
    country_codes: tuple[str, ...] = ()
    source_location: str | None = None
    source_aliases: tuple[dict, ...] = field(default=(), hash=False)


def posting_day(posted_at):
    if not posted_at:
        return None
    try:
        value = datetime.fromisoformat(posted_at)
    except (TypeError, ValueError):
        return None
    if value.tzinfo:
        value = value.astimezone(timezone.utc)
    return value.date()


def age_days(posted_at, today: date):
    published = posting_day(posted_at)
    day = today.date() if isinstance(today, datetime) else today
    return (day - published).days if published else None


def within_window(posted_at, days, reference):
    if not isinstance(reference, datetime):
        age = age_days(posted_at, reference)
        return age is not None and 0 <= age <= days
    try:
        published = datetime.fromisoformat(posted_at)
    except (TypeError, ValueError):
        return False
    if published.tzinfo is None:
        published = published.replace(tzinfo=timezone.utc)
    return 0 <= (reference - published).total_seconds() <= days * 86400


class CriterionCheck(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, str_strip_whitespace=True)
    criterion: str = Field(min_length=1, max_length=256)
    met: bool | None
    note: str = Field(min_length=1, max_length=240)
    source: Literal['rules', 'model']


LEVEL_PHRASE = re.compile(r'\b(?:entry|mid|senior|junior)[ -]level\b', re.I)
LEVEL_WORDS = {'senior', 'sr', 'junior', 'jr', 'staff', 'principal', 'lead', 'associate', 'i', 'ii', 'iii', 'iv'}


GENERIC_TITLES = {frozenset([word]) for word in ('engineer', 'manager', 'analyst', 'consultant', 'specialist')}


def title_patterns(criteria, variants=()):
    patterns = set()
    for term in [*criteria.target_roles, *criteria.seed_titles, *variants]:
        tokens = words(LEVEL_PHRASE.sub(' ', re.sub(r'\([^()]*\)', ' ', term)))
        # "Implementation Lead" names a role. "Lead Solutions Engineer" uses a level prefix.
        if tokens - (LEVEL_WORDS - {'lead'}) in ({'implementation', 'lead'}, {'implementation', 'manager'}):
            patterns.update((frozenset(('implementation', 'lead')), frozenset(('implementation', 'manager'))))
        else:
            pattern = frozenset(tokens - LEVEL_WORDS)
            if pattern:
                patterns.add(pattern)
    if any(len(p) > 1 for p in patterns):
        patterns -= GENERIC_TITLES
    return frozenset(patterns)


def matches_title(title, patterns):
    tokens = words(title)
    for pattern in patterns:
        if pattern <= tokens and (pattern not in GENERIC_TITLES or tokens - LEVEL_WORDS == pattern):
            return True
    return False


REMOTE = re.compile(r'(?:\b(?:fully|100%)\s+)?\b(?:remote|anywhere|work from home)\b(?:\s+(?:in|within)\s+(?:the\s+)?)?', re.I)
NOT_REMOTE = re.compile(r'\b(?:non[- ]remote|no remote|not remote|hybrid|on[- ]?site)\b', re.I)


OFFICE_DAYS = re.compile(
    r'\b(?:this (?:role|position|job) is (?:fully |strictly |an? )?(?:on[- ]?site|in[- ]office|hybrid)|'
    r'(?:must|required to) (?:be able to )?work (?:on[- ]?site|in (?:the |our |person)|from (?:the |our )office)|'
    r'no remote option|not (?:a )?(?:fully )?remote(?: role| position)?|'
    r'(?:\d|one|two|three|four|five)(?:\s*[-–]\s*\w+)? days? (?:a|per|each) week (?:in|at|from) (?:the |our |an? )?(?:\w+ )?office|'
    r'(?:in[- ]office|on[- ]?site) (?:\d|one|two|three|four|five)(?:\s*[-–]\s*\w+)? days? (?:a|per) week|'
    r'hybrid (?:role|position|schedule|work model) (?:based )?(?:in|at|from|out of))\b', re.I)


def onsite_evidence(job):
    """Office evidence. The description outranks the source's work-mode flag."""
    return NOT_REMOTE.search(job.location) or OFFICE_DAYS.search(job.description)


def is_remote(job):
    if onsite_evidence(job):
        return False
    return job.remote_status == 'remote' or (
        job.remote_status == 'unknown' and bool(REMOTE.search(job.location)) and not NOT_REMOTE.search(job.location))


def remote_region_match(location, regions):
    """Return None when a remote posting omits its hiring geography."""
    if not regions:
        return True
    countries = {country_name(r).casefold() for r in regions}
    # Keep city/state pairs together for the shared employer-location resolver.
    sites = re.split(r'[;/|]|\s+(?:or|and|&)\s+', location, flags=re.I)
    specified = False
    for site in sites:
        site = REMOTE.sub('', site)
        site = re.sub(r'\b(?:only|based)\b', ' ', site, flags=re.I)
        site = site.strip(' -–—(),:')
        if not site or site.casefold() == 'unknown':
            continue
        specified = True
        if site.casefold() in ('worldwide', 'global', 'the world', 'world'):
            return True
        # LinkedIn uses these metro labels even on US-remote cards.
        metro = re.sub(r'^greater | (?:metropolitan |bay )?area$', '', site, flags=re.I)
        if label_country(metro).casefold() in countries:
            return True
        parts = site.split(',')
        if (len(parts) == 2 and parts[1].strip() in US_CODES
                and label_country(parts[0]).casefold() == 'united states' and 'united states' in countries):
            return True
        for part in parts:
            place = part.strip(' -–—():')
            if country_name(place).casefold() in countries:
                return True
            if place.casefold() in ('north america', 'americas') and 'united states' in countries:
                return True
    return False if specified else None


def location_match(job, criteria):
    if is_remote(job):
        return criteria.remote_ok and remote_region_match(job.location, criteria.remote_regions) is not False
    if criteria.remote_ok and job.remote_status == 'unknown' and not onsite_evidence(job):
        labels = {country_name(part).casefold() for part in re.split(r'[;,/|]', job.location) if part.strip()}
        selected = {country_name(region).casefold() for region in criteria.remote_regions}
        if len(labels) == 1:
            country = next(iter(labels))
            if country in selected or (not selected and label_country(country).casefold() == country):
                return True
    if criteria.local_workplace is not None:
        mode = (job.remote_status or 'unknown').casefold().replace('-', '')
        if onsite_evidence(job) and mode != 'hybrid':
            mode = 'hybrid' if re.search(r'\bhybrid\b', job.location, re.I) else 'onsite'
        if mode not in ('onsite', 'hybrid'):
            if re.search(r'\bhybrid\b', job.location, re.I):
                mode = 'hybrid'
            elif re.search(r'\bon[ -]?site\b|\bin[ -]office\b', job.location, re.I):
                mode = 'onsite'
        selected = {m.casefold().replace('-', '') for m in criteria.local_workplace}
        if mode in ('hybrid', 'onsite'):
            if mode not in selected:
                return False
        elif len(selected) != 2:
            return False
    if any(words(place) <= words(job.location) for place in criteria.locations):
        return True
    # "United States; United States" names no site. Look for a configured city in the description.
    if not site_named(job.location):
        return any(re.search(r'\b' + re.escape(place) + r'\b', job.description, re.I) for place in criteria.locations)
    return False



def matches_company(company, names):
    if not names:
        return False
    key = company_slug(company) or company.casefold()
    return any((company_slug(name) or name.casefold()) == key for name in names)


def site_named(location):
    parts = [p.strip() for p in re.split(r'[;,/|]', location) if p.strip()]
    return any(country_name(p).casefold() != 'united states' and p.casefold() not in ('us', 'usa', 'remote', 'unknown')
               for p in parts)


def years_limit(criteria: Criteria) -> int | None:
    maximum = LEVELS.get(highest(criteria.experience_levels))
    if criteria.experience_years is not None:
        # The settings adapter copies the level default into max_years_required.
        window = criteria.experience_years + criteria.years_tolerance
        if criteria.max_years_required is None or criteria.max_years_required == maximum:
            return window
        return min(window, criteria.max_years_required)
    return min((n for n in (maximum, criteria.max_years_required) if n is not None), default=None)


def level_conflict(job, criteria: Criteria) -> str | None:
    """Only dispute a native rank when at least one reading fits the search."""
    selected = RANK.keys() & criteria.experience_levels
    if not selected:
        return None
    native = posting_level(job)
    if not native.evidence.startswith('site says '):
        return None
    accepts_tag = native.matches_selection(selected, '', ())
    cap = LEVELS[native.level]
    years = native.years
    if years is not None:
        stage = years_stage(years)
        above_tag = cap is not None and years > cap and (accepts_tag or stage in selected)
        early_floor = (not accepts_tag and native.level == 'Mid-Senior' and
                       stage in {'Entry', 'Associate'} and
                       (stage in selected or stage == 'Entry' and 'Associate' in selected))
        if above_tag or early_floor:
            return f'Site says {native.level}, minimum {years} year{"s" if years != 1 else ""}'
    for other in secondary_levels(job):
        alternate = other.level in selected or (other.level == 'Entry' and 'Associate' in selected)
        if other.level != native.level and (accepts_tag or alternate):
            return f'Site says {native.level}, {other.evidence.split(" · ")[0]}'
    return None


def level_rejection(job, criteria: Criteria) -> str | None:
    selected = RANK.keys() & criteria.experience_levels
    if not (criteria.experience_years is not None or selected or criteria.max_years_required is not None):
        return None
    assessment = posting_level(job)
    limit = years_limit(criteria)
    exceeds = limit is not None and assessment.years is not None and assessment.years > limit
    # Personal numeric limits are independent of defaults inferred from a stage.
    explicit = criteria.experience_years is not None or criteria.max_years_required not in (
        None, LEVELS.get(highest(selected)))
    if exceeds and explicit:
        return f'requires {assessment.years} years (maximum {limit})'
    if conflict := level_conflict(job, criteria):
        return conflict if criteria.strict_seniority else None
    title = job.get('title') if isinstance(job, dict) else getattr(job, 'title', '')
    if not assessment.matches_selection(selected, title or '', [*criteria.target_roles, *criteria.seed_titles]):
        if assessment.level == 'Internship':
            return 'excluded employment type: internship'
        return f'{assessment.level}: {assessment.evidence}'
    if exceeds:
        return f'requires {assessment.years} years (maximum {limit})'
    return None


def rule_checks(job, criteria, today):
    """Observations frozen at discovery. Missing evidence stays unknown."""
    checks = []
    def add(label, met, note):
        checks.append(CriterionCheck(criterion=label, met=met, note=note[:240], source='rules'))

    if is_remote(job):
        from .constraints import _workplace

        (met, note), sites = _workplace(job, criteria)
        if met is None and not any(site.country or site.region for site in sites):
            note = 'Remote · hiring region unstated'
        add('Location and remote work', met, note)
    else:
        known = job.location.strip().casefold() not in ('', 'unknown')
        met = location_match(job, criteria) if known else None
        if met is False and not site_named(job.location) and not onsite_evidence(job):
            met = None
        add('Location and remote work', met, display_location(job.location) or 'Location not stated')
    if conflict := level_conflict(job, criteria):
        add('Seniority', False if criteria.strict_seniority else None, conflict)
    elif (limit := years_limit(criteria)) is not None:
        years = posting_level(job).years
        add(f'Up to {limit} years required',
            None if years is None else years <= limit,
            'No definite minimum stated' if years is None else f'{years} years minimum required')
    text = f'{job.company} {job.location} {job.title} {job.description}'
    for term in criteria.dealbreakers:
        hit = contains_term(text, term)
        add(f'Exclude {term}', not hit, 'Found in posting' if hit else 'No mention in posting')
    if criteria.posted_within_days is not None:
        age = age_days(job.posted_at, today)
        add(f'Posted within {criteria.posted_within_days} days',
            None if age is None else within_window(job.posted_at, criteria.posted_within_days, today),
            f'Posted {job.posted_at[:10]}' if age is not None else 'Posting date unknown')
    return checks


CLOSED_NOTICE = re.compile(
    r'(?:^|[.!?\n])[ \t]*(?:sorry[,!]\s*)?'
    r'(?:(?:this |the )?(?:job(?: posting)?|position|role|posting|vacancy) '
    r'(?:has (?:expired|been (?:filled|closed|removed))|is (?:closed|no longer (?:available|open)))|'
    r'(?:we are |this (?:job|position|role) is )?no longer accepting applications(?: for this (?:job|position|role))?|'
    r'applications (?:are closed|have closed))[ \t]*(?=[.!?\r\n]|$)', re.I)
TALENT_POOL = re.compile(r'\b(?:talent pool|future opportunities|join our talent (?:network|community))\b[)\]]?$', re.I)


def rejection(job: JobRecord, criteria: Criteria, today: date, *, patterns=None):
    from .decision import decide
    from .preferences import FinderPreferences

    result = decide(job, criteria, today, FinderPreferences())
    return result.reason.removeprefix('Cut: ') if result.decision == 'cut' else None


def exclusion(job: JobRecord, criteria: Criteria, today: date) -> str | None:
    if demo_board(job.company, job.company_token, job.url) or demo_board(token=job.board, url=job.apply_url):
        return 'demo or test employer board'
    if criteria.posted_within_days is not None:
        # Unknown dates stay eligible; only a known out-of-window or future date is rejected.
        if job.posted_at and not within_window(job.posted_at, criteria.posted_within_days, today):
            return 'out-of-window or future posting date'
    if matches_company(job.company, criteria.excluded_companies):
        return 'excluded company'
    if board_employer(job.company):
        return 'job board or aggregator employer'
    if TALENT_POOL.search(job.title.strip()):
        return 'talent pool or future opportunities'
    if CLOSED_NOTICE.search(job.description):
        return 'posting closed or expired'
    if criteria.entry_or_associate_only and (job.employment_type or '').casefold() in ('intern', 'internship'):
        return 'excluded employment type: internship'
    title = ' '.join(re.findall(r'\w+', job.title.casefold()))
    for phrase in criteria.excluded_title_terms:
        normalized = ' '.join(re.findall(r'\w+', phrase.casefold()))
        if normalized and (contains_term(title, normalized) or
                           (normalized == 'intern' and re.search(r'\binternships?\b', title))):
            return f'excluded title term: {phrase}'
    text = f'{job.title}\n{job.description}'
    for term in criteria.dealbreakers:
        if contains_term(f'{job.company}\n{job.location}\n{text}', term):
            return f'dealbreaker: {term}'
    for term in criteria.must_have_keywords:
        if not contains_term(text, term):
            return f'missing required keyword: {term}'
    if criteria.entry_or_associate_only and (ceiling := criteria.associate_pay_ceiling):
        minimum = annual_minimum(job)
        if minimum is not None and minimum >= ceiling:
            return f'senior veto: pay starts at ${minimum:,.0f}, above the associate band (${ceiling:,})'
    return None


def display_location(location):
    """Shorten the label for review only. Rules and traces use the full source text."""
    places, seen = [], set()
    includes_us = repeated = False
    original = location.strip()
    location = re.sub(r'\s*\((remote|hybrid|on[- ]?site)\)', r';\1', location, flags=re.I)
    for group in re.split(r'[;|/\n]|\s+[-–—]\s+', location):
        parts = []
        for raw in group.split(','):
            part = raw.strip()
            key = part.casefold()
            if not part:
                continue
            if parts and parts[-1].casefold() == key:
                repeated = True
                continue
            if country_name(part).casefold() == 'united states':
                repeated |= includes_us
                includes_us = True
                continue
            # Keep a city and its state together when commas also separate offices.
            if parts and (part.upper() in US_CODES or part.title() in US_STATES):
                parts[-1] += ', ' + part
            else:
                parts.append(part)
        for part in parts:
            if part.casefold() in seen:
                repeated = True
                continue
            places.append(part)
            seen.add(part.casefold())
    if not repeated and len(places) <= 3:
        return original
    shown = places[:3]
    if len(places) > len(shown):
        shown.append(f'+{len(places) - len(shown)} more')
        if REMOTE.search(location) and not any(REMOTE.search(p) for p in shown):
            shown.insert(0, 'Remote')
    if includes_us and not any(re.search(r'\bUnited States\b', part, re.I) for part in shown):
        shown.append('United States')
    return '; '.join(shown)
