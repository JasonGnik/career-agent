"""Finder controls, their public vocabulary, and the translation to engine settings."""
from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator, model_validator

from ..tavily_search import BASIC_CREDIT_USD
from .levels import LEVELS, highest
from .criteria import NOTE_LIMIT, Criteria, Duty, Term

ROLES = {
    'Forward Deployed Engineer': ['Forward Deployed Engineer', 'Forward Deployed Software Engineer', 'Deployment Engineer'],
    'Solutions Engineer': ['Solutions Engineer', 'Solution Engineer', 'Customer Solutions Engineer', 'Solutions Consultant'],
    'Solutions Consultant': ['Solutions Consultant', 'Solution Consultant'],
    'Solutions Architect': ['Solutions Architect', 'Solution Architect', 'Customer Architect'],
    'Sales Engineer': ['Sales Engineer', 'Presales Engineer', 'Pre-Sales Engineer', 'Customer Engineer'],
    'Implementation Manager / Consultant': ['Implementation Manager', 'Implementation Consultant', 'Implementation Specialist', 'Implementation Engineer'],
    'Customer Success / Technical Account Manager': [
        'Customer Success Manager', 'Technical Customer Success Manager', 'Technical Account Manager',
        'Customer Onboarding Manager', 'Onboarding Manager',
    ],
    'Deployment Strategist': ['Deployment Strategist'],
    'Product Operations': ['Product Operations', 'Product Operations Manager', 'Product Ops Manager'],
    'Technical Project / Program Manager': ['Technical Project Manager', 'Technical Program Manager'],
    'Product Manager': ['Product Manager', 'Technical Product Manager'],
    'AI Engineer': ['AI Engineer', 'Machine Learning Engineer', 'Applied AI Engineer'],
    'Software Engineer': ['Software Engineer', 'Software Developer', 'Application Engineer'],
    'Data Engineer': ['Data Engineer', 'Analytics Engineer', 'Data Platform Engineer'],
    'Data Analyst': ['Data Analyst', 'Analytics Specialist', 'Business Intelligence Analyst'],
    'Operations / BizOps': ['Operations Manager', 'Business Operations Analyst', 'BizOps Associate'],
}

# Display names and common employer labels for each metro.
CITIES = {
    'Chicago, IL': ['Chicago'], 'New York, NY': ['New York', 'NYC'],
    'San Francisco Bay Area': ['San Francisco', 'Bay Area', 'Oakland', 'San Jose', 'Palo Alto', 'Mountain View'],
    'Seattle, WA': ['Seattle'], 'Boston, MA': ['Boston'], 'Austin, TX': ['Austin'],
    'Los Angeles, CA': ['Los Angeles'], 'Denver, CO': ['Denver'], 'Atlanta, GA': ['Atlanta'],
    'Washington, DC': ['Washington, DC', 'District of Columbia'], 'Philadelphia, PA': ['Philadelphia'],
    'Minneapolis, MN': ['Minneapolis'], 'Dallas, TX': ['Dallas'], 'San Diego, CA': ['San Diego'],
}
WORKPLACE = ['On-site', 'Hybrid', 'Remote']
EMPLOYMENT_TYPES = ['Full-time', 'Part-time', 'Contract', 'Internship', 'Temporary']
REGIONS = {'US': ['US'], 'US & Canada': ['US', 'Canada'], 'Anywhere': []}
POSTED = {'Any time': None, 'Past 24 hours': 1, 'Past 3 days': 3, 'Past week': 7, 'Past 2 weeks': 14, 'Past month': 30}
ROUTES = {'greenhouse_site_search': 'Greenhouse', 'ashby_site_search': 'Ashby',
          'freehire_search': 'Freehire', 'linkedin_guest_search': 'LinkedIn guest',
          'ats_board_seed': 'Startup ATS boards', 'public_boards': 'SmartRecruiters and Workable (manual only)'}
DEFAULT_ROUTES = ('freehire_search',)
DEFAULT_POSTED_WITHIN_DAYS = 30

UI_LIMITS = dict(per_branch_search_budget=3, backlog_cap=120, recency_bonus=5, tavily_credit_usd=BASIC_CREDIT_USD)
RETIRED_CONTROLS = {'preferences', 'note', 'individual_contributor_only', 'target_count', *UI_LIMITS}

# Legacy structured CLI files can still use these presets.
PREFERENCES = {
    'No security clearance': (['must hold an active security clearance'],
                              'Flag a required security clearance. An optional clearance is acceptable.'),
    'No heavy travel': (['this role requires extensive travel'], 'Flag required frequent or extensive travel. Cite any stated percentage.'),
    'No on-call': (['participation in the on-call rotation is required'], 'Flag required on-call shifts or rotations.'),
    'Needs visa sponsorship': (['unable to sponsor visas', 'visa sponsorship is not available'],
                               'Check whether visa sponsorship is available. An unstated policy is unknown.'),
    'Startups only': ([], 'Look for explicit evidence that this employer is a startup.'),
    'Mission: AI/ML': ([], "Check whether AI or machine learning is part of the employer’s mission."),
    'Mission: healthcare': ([], "Check whether healthcare is part of the employer’s mission."),
}


def options():
    return dict(roles=ROLES, cities=list(CITIES), workplace=WORKPLACE, remote_regions=REGIONS,
                experience_levels=list(LEVELS), employment_types=EMPLOYMENT_TYPES,
                posted_within=POSTED, routes=ROUTES)


class Selections(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)
    role_list: list[Term] = Field(default_factory=lambda: list(ROLES))
    role_categories: list[Term] = Field(default_factory=list)
    custom_roles: list[Term] = Field(default_factory=list)
    cities: list[Term] = Field(default_factory=list)
    workplace: list[Term] = Field(default_factory=lambda: list(WORKPLACE))
    remote_regions: list[Term] = Field(default_factory=lambda: ['US'])
    open_to_relocation: bool = False
    experience_years: int | None = Field(default=None, ge=0)
    years_tolerance: int = Field(default=2, ge=0)
    employment_types: list[str] = Field(default_factory=list)
    experience_levels: list[Term] = Field(default_factory=list)
    auto_apply_only: bool = True
    prefer_startups: bool = False
    excluded_title_terms: list[Term] = Field(default_factory=list)
    excluded_companies: list[Term] = Field(default_factory=list)
    preferred_companies: list[Term] = Field(default_factory=list)
    required_duties: list[Duty] = Field(default_factory=list)
    strict_seniority: bool = False
    strict_territory: bool = False
    require_published_floor: bool = False
    salary_min: int = Field(default=0, ge=0, le=300000)
    posted_within_days: int | None = Field(default=None, ge=0)
    preferred_posting_days: int | None = Field(default=None, ge=1)
    routes: list[Term] = Field(default_factory=lambda: list(DEFAULT_ROUTES))

    @model_validator(mode='before')
    @classmethod
    def ignore_retired_controls(cls, data):
        if isinstance(data, dict):
            return {key: value for key, value in data.items() if key not in RETIRED_CONTROLS or key in cls.model_fields}
        return data

    @model_validator(mode='after')
    def check_role_list(self):
        if 'role_list' not in self.model_fields_set:
            # Older selections stored only the checked roles. Retain custom chips on first load.
            presets = {role.casefold(): role for role in ROLES}
            newly_curated = [presets[role.casefold()] for role in self.custom_roles if role.casefold() in presets]
            self.role_categories = unique([*self.role_categories, *newly_curated])
            self.custom_roles = [role for role in self.custom_roles if role.casefold() not in presets]
            self.role_list = unique([*ROLES, *self.custom_roles])
        if not set(self.role_categories + self.custom_roles).issubset(self.role_list):
            raise ValueError('Selected roles must be present in the role list')
        return self

    @field_validator('role_list', 'role_categories', 'custom_roles', 'cities', 'workplace', 'remote_regions',
                     'experience_levels', 'employment_types', 'required_duties', 'routes', 'excluded_title_terms', 'excluded_companies', 'preferred_companies')
    @classmethod
    def choices(cls, items, info: ValidationInfo):
        allowed = {'role_categories': ROLES, 'workplace': WORKPLACE, 'experience_levels': LEVELS,
                   'employment_types': EMPLOYMENT_TYPES, 'routes': ROUTES}.get(info.field_name)
        if allowed and any(item not in allowed for item in items):
            raise ValueError('Unknown selection for ' + info.field_name)
        if len(unique(items)) != len(items):
            raise ValueError('Use distinct selections')
        return items


class FileSelections(Selections):
    """Compatibility for structured YAML written when the card had advanced settings."""
    preferences: list[Term] = Field(default_factory=list)
    note: str = ''
    per_branch_search_budget: int = Field(default=2, ge=0)
    backlog_cap: int = Field(default=120, gt=0)
    recency_bonus: float = Field(default=5, ge=0)
    tavily_credit_usd: float = Field(default=BASIC_CREDIT_USD, gt=0)

    @field_validator('preferences')
    @classmethod
    def known_preferences(cls, values):
        if any(value not in PREFERENCES for value in values) or len(unique(values)) != len(values):
            raise ValueError('Use distinct known preference names')
        return values


def unique(items):
    result = {}
    for item in items:
        result.setdefault(item.casefold(), item)
    return list(result.values())


def derive(s: Selections) -> Criteria:
    roles = unique([*(ROLES[r][0] for r in s.role_categories), *s.custom_roles])
    seeds = unique([*(title for r in s.role_categories for title in ROLES[r]), *s.custom_roles])
    local = [mode for mode in s.workplace if mode != 'Remote']
    places = unique(alias for city in s.cities for alias in CITIES.get(city, [city])) if local else []
    arrangements = []
    if 'Remote' in s.workplace:
        arrangements.append('Remote (' + (' & '.join(s.remote_regions) or 'anywhere') + ')')
    if local and s.cities:
        arrangements.append(', '.join(s.cities) + ' (' + ' / '.join(local) + ')')
    guidance = ['Roles: ' + ', '.join([*s.role_categories, *s.custom_roles])] if roles else []
    if arrangements:
        guidance.append('Workplace: ' + ' or '.join(arrangements))
    maximum = LEVELS.get(highest(s.experience_levels))
    if s.experience_levels:
        label = 'Experience level: ' + ', '.join(s.experience_levels)
        if maximum is not None:
            label += f' (maximum {maximum} years required)'
        guidance.append(label)
    if s.salary_min:
        guidance.append(f'Minimum annual base salary: USD ${s.salary_min:,}')
    return Criteria(target_roles=roles, seed_titles=seeds, locations=places, remote_ok='Remote' in s.workplace,
                    auto_apply_only=s.auto_apply_only, remote_regions=s.remote_regions, local_workplace=local, max_years_required=maximum,
                    experience_years=s.experience_years, years_tolerance=s.years_tolerance,
                    employment_types=s.employment_types, open_to_relocation=s.open_to_relocation,
                    excluded_title_terms=s.excluded_title_terms, salary_min=s.salary_min or None,
                    required_duties=s.required_duties, strict_seniority=s.strict_seniority, strict_territory=s.strict_territory,
                    require_published_floor=s.require_published_floor,
                    excluded_companies=s.excluded_companies, preferred_companies=s.preferred_companies, prefer_startups=s.prefer_startups,
                    experience_levels=s.experience_levels, selection_guidance=guidance,
                    posted_within_days=s.posted_within_days, preferred_posting_days=s.preferred_posting_days,
                    enabled_routes=s.routes,
                    **UI_LIMITS)


def derive_file(s: FileSelections) -> Criteria:
    criteria = derive(s)
    guidance = list(criteria.selection_guidance)
    if s.preferences:
        guidance.append('Preferences: ' + ', '.join(s.preferences))
        guidance.extend(PREFERENCES[p][1] for p in s.preferences)
    if len(s.note) > NOTE_LIMIT:
        guidance.append('Candidate note (continued): ' + s.note[NOTE_LIMIT:])
    return criteria.model_copy(update={
        **{key: getattr(s, key) for key in UI_LIMITS},
        'dealbreakers': unique(term for p in s.preferences for term in PREFERENCES[p][0]),
        'preference_checks': s.preferences, 'candidate_notes': s.note[:NOTE_LIMIT], 'selection_guidance': guidance,
    })


def migrate(c: Criteria) -> Selections:
    """Project the visible choices from an old engine record into the current card."""
    categories, custom = [], []
    by_title = {title.casefold(): role for role, seeds in ROLES.items() for title in [role, *seeds]}
    for title in unique(c.target_roles + c.seed_titles):
        if role := by_title.get(title.casefold()):
            categories.append(role)
        else:
            custom.append(title)
    by_city = {name.casefold(): city for city, aliases in CITIES.items() for name in [city, *aliases[:1]]}
    cities = unique(by_city.get(place.casefold(), place) for place in c.locations)
    levels = []
    if c.max_years_required is not None:
        # Use the nearest finite ceiling. At a tie, keep openings the old maximum admitted.
        bounded = {level: limit for level, limit in LEVELS.items() if limit is not None}
        if c.max_years_required <= max(bounded.values()):
            nearest = min(bounded, key=lambda level: (abs(bounded[level] - c.max_years_required), -bounded[level]))
            levels = [nearest]
    salary = min(300000, ((c.salary_min or 0) + 9999) // 10000 * 10000)
    local = c.local_workplace if c.local_workplace is not None else ['On-site', 'Hybrid']
    return Selections(role_categories=unique(categories), custom_roles=custom, cities=cities,
                      workplace=[*local, *(['Remote'] if c.remote_ok else [])],
                      remote_regions=unique(c.remote_regions), experience_levels=c.experience_levels or levels,
                      experience_years=c.experience_years, years_tolerance=c.years_tolerance,
                      employment_types=c.employment_types, open_to_relocation=c.open_to_relocation,
                      excluded_title_terms=unique(c.excluded_title_terms), excluded_companies=unique(c.excluded_companies),
                      preferred_companies=unique(c.preferred_companies),
                      auto_apply_only=c.auto_apply_only, prefer_startups=c.prefer_startups, salary_min=salary,
                      required_duties=c.required_duties, strict_seniority=c.strict_seniority, strict_territory=c.strict_territory,
                      require_published_floor=c.require_published_floor,
                      posted_within_days=c.posted_within_days, preferred_posting_days=c.preferred_posting_days,
                      routes=[r for r in c.enabled_routes if r in ROUTES])
