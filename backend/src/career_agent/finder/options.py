"""Finder controls, their public vocabulary, and the translation to engine settings."""
from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator, model_validator

from .levels import LEVELS
from .rule_profile import Profile, PLACES, FAMILIES, SCHEMA, LEVELS as LEVEL_KEYS
from .criteria import NOTE_LIMIT, Criteria, Term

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
REGIONS = {'US': ['US'], 'US & Canada': ['US', 'Canada'], 'Anywhere': []}
POSTED = {'Any time': None, 'Past 24 hours': 1, 'Past 3 days': 3, 'Past week': 7, 'Past 2 weeks': 14, 'Past month': 30}
ROUTES = {'freehire_search': 'Freehire', 'linkedin_guest_search': 'LinkedIn guest',
          'ats_board_seed': 'Startup ATS boards', 'public_boards': 'SmartRecruiters and Workable (manual only)'}
DEFAULT_ROUTES = ('freehire_search',)
DEFAULT_CITIES = ('Chicago, IL', 'San Francisco Bay Area', 'New York, NY')
DEFAULT_POSTED_WITHIN_DAYS = 30

UI_LIMITS = dict(per_branch_search_budget=3, backlog_cap=120, recency_bonus=5)
RETIRED_CONTROLS = {'preferences', 'note', *UI_LIMITS}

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
    return dict(rule_schema=SCHEMA, roles=ROLES, cities=list(CITIES), workplace=WORKPLACE, remote_regions=REGIONS,
                experience_levels=list(LEVELS), posted_within=POSTED, routes=ROUTES)


class Selections(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)
    rule_profile: Profile | None = None
    include_adjacent: bool = True
    role_list: list[Term] = Field(default_factory=lambda: list(ROLES))
    role_categories: list[Term] = Field(default_factory=list)
    custom_roles: list[Term] = Field(default_factory=list)
    cities: list[Term] = Field(default_factory=list)
    workplace: list[Term] = Field(default_factory=lambda: list(WORKPLACE))
    remote_regions: list[Term] = Field(default_factory=lambda: ['US'])
    individual_contributor_only: bool = False
    experience_levels: list[Term] = Field(default_factory=list)
    auto_apply_only: bool = True
    prefer_startups: bool = False
    excluded_title_terms: list[Term] = Field(default_factory=list)
    excluded_companies: list[Term] = Field(default_factory=list)
    preferred_companies: list[Term] = Field(default_factory=list)
    salary_min: int = Field(default=0, ge=0, le=300000)
    posted_within_days: int | None = Field(default=None, ge=0)
    preferred_posting_days: int | None = Field(default=None, ge=1)
    target_count: int = Field(default=20, ge=0)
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
                     'experience_levels', 'routes', 'excluded_title_terms', 'excluded_companies', 'preferred_companies')
    @classmethod
    def choices(cls, items, info: ValidationInfo):
        allowed = {'role_categories': ROLES, 'workplace': WORKPLACE, 'experience_levels': LEVELS,
                   'routes': ROUTES}.get(info.field_name)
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


def profile_from_legacy(c: Criteria) -> Profile:
    from .facts import job_families, metros
    places = unique(key for city in c.locations for key in metros(city) if key in PLACES)
    if c.remote_ok:
        places.append('remote_us' if c.remote_regions else 'remote_worldwide')
    modes = [key for key, label in zip(('on_site', 'hybrid'), WORKPLACE)
             if c.local_workplace is None or label in c.local_workplace]
    if c.remote_ok:
        modes.append('remote')
    wanted = unique(f for role in c.seed_titles + c.target_roles for f in job_families(role))
    levels = [key for label, key in zip(LEVELS, LEVEL_KEYS) if label in c.experience_levels]
    days = c.posted_within_days
    maximum = c.max_years_required
    return Profile(locations={'tiers': [unique(places)] if places else []},
                   work_modes=modes or list(Profile().work_modes),
                   levels={'keep': levels or list(LEVEL_KEYS)},
                   years={'experience': maximum, 'stretch': 0} if maximum is not None and maximum <= 40 else None,
                   families={'wanted': wanted},
                   pay={'minimum_annual_usd': min(500000, (c.salary_min or 0))},
                   excluded_companies=unique(c.excluded_companies)[:50],
                   posting_age=f'd{days}' if days in (3, 7, 14, 30, 60) else 'any')


def search_terms(profile: Profile) -> list[str]:
    """A single family like implementation and onboarding needs both title searches."""
    terms = []
    for key in profile.families.wanted + profile.families.nearby:
        family = FAMILIES[key]
        terms.extend(family.get('x-search_terms', family['x-title_words'][:1]))
    return unique(terms)


def with_profile(c: Criteria, profile: Profile) -> Criteria:
    keys = [k for tier in profile.locations.tiers for k in tier]
    cities = [] if 'anywhere' in keys else [PLACES[k]['title'] for k in keys if not k.startswith('remote_')]
    local = [label for key, label in zip(('on_site', 'hybrid'), WORKPLACE) if key in profile.work_modes]
    places = unique(alias for city in cities for alias in CITIES.get(city, [city])) if local else []
    terms = search_terms(profile)
    return c.model_copy(update=dict(
        rule_profile=profile, target_roles=c.target_roles or terms,
        seed_titles=unique(c.seed_titles + terms) if c.include_adjacent else c.target_roles,
        locations=places, local_workplace=local,
        remote_ok='remote' in profile.work_modes and (not keys or any(k.startswith('remote_') for k in keys)),
        remote_regions=[] if 'remote_worldwide' in keys else ['US'],
        posted_within_days=None if profile.posting_age == 'any' else int(profile.posting_age[1:]),
        salary_min=profile.pay.minimum_annual_usd, excluded_companies=profile.excluded_companies,
        experience_levels=[label for label, key in zip(LEVELS, LEVEL_KEYS) if key in profile.levels.keep],
        max_years_required=None, target_count=0))


def derive(s: Selections) -> Criteria:
    if s.include_adjacent:
        roles = unique([*(ROLES[r][0] for r in s.role_categories), *s.custom_roles])
        seeds = unique([*(title for r in s.role_categories for title in ROLES[r]), *s.custom_roles])
    else:
        roles = seeds = unique(s.role_categories + s.custom_roles)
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
    if s.experience_levels:
        guidance.append('Experience level: ' + ', '.join(s.experience_levels))
    if s.salary_min:
        guidance.append(f'Minimum annual base salary: USD ${s.salary_min:,}')
    criteria = Criteria(include_adjacent=s.include_adjacent, target_roles=roles, seed_titles=seeds, locations=places, remote_ok='Remote' in s.workplace,
                    auto_apply_only=s.auto_apply_only, remote_regions=s.remote_regions, local_workplace=local,
                    individual_contributor_only=s.individual_contributor_only,
                    excluded_title_terms=s.excluded_title_terms, salary_min=s.salary_min or None,
                    excluded_companies=s.excluded_companies, preferred_companies=s.preferred_companies, prefer_startups=s.prefer_startups,
                    experience_levels=s.experience_levels, selection_guidance=guidance,
                    posted_within_days=s.posted_within_days, preferred_posting_days=s.preferred_posting_days,
                    target_count=s.target_count, enabled_routes=s.routes,
                    **UI_LIMITS)
    return with_profile(criteria, s.rule_profile) if s.rule_profile else criteria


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
    salary = min(300000, ((c.salary_min or 0) + 9999) // 10000 * 10000)
    local = c.local_workplace if c.local_workplace is not None else ['On-site', 'Hybrid']
    return Selections(rule_profile=c.profile, role_categories=unique(categories), custom_roles=custom, cities=cities,
                      workplace=[*local, *(['Remote'] if c.remote_ok else [])],
                      remote_regions=unique(c.remote_regions), experience_levels=c.experience_levels,
                      individual_contributor_only=c.individual_contributor_only,
                      excluded_title_terms=unique(c.excluded_title_terms), excluded_companies=unique(c.excluded_companies),
                      preferred_companies=unique(c.preferred_companies),
                      auto_apply_only=c.auto_apply_only, prefer_startups=c.prefer_startups, salary_min=salary,
                      posted_within_days=c.posted_within_days, preferred_posting_days=c.preferred_posting_days,
                      target_count=c.target_count, routes=[r for r in c.enabled_routes if r in ROUTES])
