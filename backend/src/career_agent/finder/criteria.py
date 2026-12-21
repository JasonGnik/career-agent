"""Private Finder settings and deterministic checks on employer-supplied evidence."""
import re
from dataclasses import dataclass, replace
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from ..filters import contains_term
from ..profile_import import US_CODES, US_STATES
from ..profile_projection import country_name
from .job_key import board_employer, company_slug
from .employer_url import demo_board
from .rule_profile import Profile
from .titles import matching_title
from .yaml_config import read_mapping

NOTE_LIMIT = 4000
Term = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


def upgrade_saved_routes(data):
    """Map legacy board searches to the direct employer feeds in saved settings."""
    key = 'enabled_routes' if 'enabled_routes' in data else 'routes'
    routes = data.get(key)
    if not isinstance(routes, list):
        return data
    upgraded = []
    for route in routes:
        if isinstance(route, str) and route.endswith('_site_search'):
            route = 'ats_board_seed'
        if route != 'ats_board_seed' or route not in upgraded:
            upgraded.append(route)
    settings = {k: v for k, v in data.items() if not k.endswith('_credit_usd')}
    settings[key] = upgraded
    return settings


class Criteria(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False, hide_input_in_errors=True)
    rule_profile: Profile | None = None
    include_adjacent: bool = True
    target_roles: list[Term] = Field(default_factory=list)
    seed_titles: list[Term] = Field(default_factory=list)
    locations: list[Term] = Field(default_factory=list)
    local_workplace: list[Literal['On-site', 'Hybrid']] | None = None
    individual_contributor_only: bool = False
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
    salary_min: int | None = Field(default=None, ge=0)
    # Read retired fields so existing saved records can be opened.
    associate_pay_ceiling: int | None = Field(default=None, ge=0)
    # Applies only to consent for automatic submission, never to review.
    apply_threshold: float = Field(default=60, ge=0, le=100)
    freehire_seniority_facet: bool = False
    # Extra "ats:token" boards for the ats_board_seed route, on top of finder/seed_boards.txt.
    seed_boards: list[Term] = Field(default_factory=list)
    must_have_keywords: list[Term] = Field(default_factory=list)
    dealbreakers: list[Term] = Field(default_factory=list)
    # Historical runs include this field in their summaries.
    target_count: int = Field(default=20, ge=0)
    per_branch_search_budget: int = Field(default=1, ge=0)
    posted_within_days: int | None = Field(default=None, ge=0)
    preferred_posting_days: int | None = Field(default=None, ge=1)
    backlog_cap: int = Field(default=120, gt=0)  # Accepted for legacy settings only.
    recency_bonus: float = Field(default=5, ge=0)
    enabled_routes: list[Term]

    @field_validator('enabled_routes', 'seed_titles')
    @classmethod
    def distinct(cls, items):
        if len({item.casefold() for item in items}) != len(items):
            raise ValueError('Use distinct entries')
        return items

    @property
    def profile(self) -> Profile:
        from .options import profile_from_legacy
        return self.rule_profile or profile_from_legacy(self)

    @property
    def anywhere(self) -> bool:
        return bool(self.rule_profile and any('anywhere' in tier for tier in self.rule_profile.locations.tiers))

    def validate_for_run(self):
        if not self.target_roles or not (self.locations or self.remote_ok or self.anywhere):
            raise ValueError('Add at least one target role and a location or remote.')
        if not self.enabled_routes:
            raise ValueError('Select at least one search route.')
        if self.auto_apply_only and set(self.enabled_routes) == {'public_boards'}:
            raise ValueError('Select a supported board source or allow manual applications for SmartRecruiters and Workable.')

    @classmethod
    def load(cls, path: Path):
        from .options import FileSelections, derive_file, with_profile
        data = upgrade_saved_routes(read_mapping(path.read_text(encoding='utf-8')))
        if 'enabled_routes' in data:
            config = cls.model_validate(data)
            return with_profile(config, config.rule_profile) if config.rule_profile else config
        return derive_file(FileSelections.model_validate(data))


ISO_ALPHA2 = frozenset("""
ad ae af ag ai al am ao aq ar as at au aw ax az
ba bb bd be bf bg bh bi bj bl bm bn bo bq br bs bt bv bw by bz
ca cc cd cf cg ch ci ck cl cm cn co cr cu cv cw cx cy cz
de dj dk dm do dz ec ee eg eh er es et fi fj fk fm fo fr
ga gb gd ge gf gg gh gi gl gm gn gp gq gr gs gt gu gw gy
hk hm hn hr ht hu id ie il im in io iq ir is it je jm jo jp
ke kg kh ki km kn kp kr kw ky kz la lb lc li lk lr ls lt lu lv ly
ma mc md me mf mg mh mk ml mm mn mo mp mq mr ms mt mu mv mw mx my mz
na nc ne nf ng ni nl no np nr nu nz om pa pe pf pg ph pk pl pm pn pr ps pt pw py
qa re ro rs ru rw sa sb sc sd se sg sh si sj sk sl sm sn so sr ss st sv sx sy sz
tc td tf tg th tj tk tl tm tn to tr tt tv tw tz ua ug um us uy uz
va vc ve vg vi vn vu wf ws ye yt za zm zw
""".split())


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
    category: str = ''
    department: str = ''
    source_location: str | None = None
    country_codes: tuple[str, ...] = ()
    company_url: str = ''
    company_linkedin_url: str = ''

    def __post_init__(self):
        if isinstance(self.skills, list):
            object.__setattr__(self, 'skills', tuple(self.skills))
        if self.country_codes == ():
            return
        # Saved posting JSON restores tuples as lists.
        codes = self.country_codes if isinstance(self.country_codes, (list, tuple)) else ()
        normalized = (code.strip().lower() for code in codes if isinstance(code, str) and code.isascii())
        object.__setattr__(self, 'country_codes', tuple(dict.fromkeys(c for c in normalized if c in ISO_ALPHA2)))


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


REMOTE = re.compile(r'(?:\b(?:fully|100%)\s+)?\b(?:remote|anywhere|work from home)\b(?:\s+(?:in|within)\s+(?:the\s+)?)?', re.I)
def matches_company(company, names):
    if not names:
        return False
    key = company_slug(company) or company.casefold()
    return any((company_slug(name) or name.casefold()) == key for name in names)


CLOSED_NOTICE = re.compile(
    r'(?:^|[.!?\n])[ \t]*(?:sorry[,!]\s*)?'
    r'(?:(?:this |the )?(?:job(?: posting)?|position|role|posting|vacancy) '
    r'(?:has (?:expired|been (?:filled|closed|removed))|is (?:closed|no longer (?:available|open)))|'
    r'(?:we are |this (?:job|position|role) is )?no longer accepting applications(?: for this (?:job|position|role))?|'
    r'applications (?:are closed|have closed))[ \t]*(?=[.!?\r\n]|$)', re.I)
TALENT_POOL = re.compile(r'\b(?:talent pool|future opportunities|join our talent (?:network|community))\b[)\]]?$', re.I)


def source_rejection(job, criteria, today):
    if demo_board(job.company, job.company_token, job.url) or demo_board(token=job.board, url=job.apply_url):
        return 'demo or test employer board'
    if board_employer(job.company, job.description):
        return 'job board or aggregator employer'
    if (criteria.rule_profile and criteria.rule_profile.posting_age == 'd1' and posting_day(job.posted_at)
            and not within_window(job.posted_at, 1, today)):
        return 'out-of-window or future posting date'
    if not criteria.include_adjacent and not matching_title(job.title, criteria.target_roles):
        return 'outside selected titles'
    if TALENT_POOL.search(job.title.strip()):
        return 'talent pool or future opportunities'
    if CLOSED_NOTICE.search(job.description):
        return 'posting closed or expired'
    if criteria.rule_profile is None:
        if criteria.posted_within_days is not None and posting_day(job.posted_at) and not within_window(
                job.posted_at, criteria.posted_within_days, today):
            return 'out-of-window or future posting date'
        if matches_company(job.company, criteria.excluded_companies):
            return 'excluded company'
        text = f'{job.title}\n{job.description}'
        for term in criteria.dealbreakers:
            if contains_term(f'{job.company}\n{job.location}\n{text}', term):
                return f'dealbreaker: {term}'
        for term in criteria.must_have_keywords:
            if job.description and not contains_term(text, term):
                return f'missing required keyword: {term}'


def record(posting: dict) -> JobRecord:
    fields = {name: posting.get(name) or '' for name in
              ('company', 'title', 'location', 'url', 'description', 'board', 'route')}
    fields['posted_at'] = posting.get('posted_at')
    fields.update({k: v for k, v in posting.items() if k in JobRecord.__dataclass_fields__ and k not in fields})
    return JobRecord(**fields)


def decide(job: JobRecord, criteria: Criteria, today: date, profile: Profile | None = None):
    from .facts import extract, remote_region_match
    from .rules import evaluate
    facts = extract(job, today.date() if isinstance(today, datetime) else today)
    if criteria.rule_profile is None and criteria.remote_ok and (facts.mode == 'remote' or (
            facts.mode is None and {country_name(part.strip()).casefold() for part in job.location.split(";")} <=
            {country_name(r).casefold() for r in criteria.remote_regions})):
        regions = [r for r in criteria.remote_regions
                   if facts.places != ('other',) or country_name(r).casefold() != 'united states']
        if not criteria.remote_regions or (regions and remote_region_match(job.location, regions) is not False):
            facts = replace(facts, places=('remote_us' if criteria.remote_regions else 'remote_worldwide',))
    target = None if facts.families else matching_title(job.title, criteria.target_roles)
    return evaluate(facts, profile or criteria.profile, target_title=target)


def rejection(job: JobRecord, criteria: Criteria, today: date):
    if reason := source_rejection(job, criteria, today):
        return reason
    if cut := decide(job, criteria, today).cut:
        return cut.rule


def rule_checks(job, criteria, today):
    checks = checks_for(decide(job, criteria, today))
    if criteria.rule_profile is None and criteria.posted_within_days is not None:
        days = criteria.posted_within_days
        checks.append(CriterionCheck(criterion=f'Posted within {days} days', source='rules',
                      met=within_window(job.posted_at, days, today) if posting_day(job.posted_at) else None,
                      note=job.posted_at or 'Posting date unknown'))
    return checks


def checks_for(decision):
    return [CriterionCheck(criterion=r.rule, met=None if r.fact is None else r.action != 'cut',
                           note=str(r.fact if r.fact is not None else 'Unknown')[:240], source='rules')
            for r in decision.reasons if r.action != 'rank']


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
