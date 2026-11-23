"""Finder controls, their public vocabulary, and the translation to engine settings."""
from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator

from ..tavily_search import BASIC_CREDIT_USD
from .criteria import NOTE_LIMIT, Criteria, Term

ROLES = {
    'Forward Deployed Engineer': ['Forward Deployed Engineer', 'Forward Deployed Software Engineer', 'Deployment Engineer'],
    'Solutions Engineer': ['Solutions Engineer', 'Solution Engineer', 'Customer Solutions Engineer'],
    'Solutions Architect': ['Solutions Architect', 'Solution Architect', 'Customer Architect'],
    'Sales Engineer': ['Sales Engineer', 'Presales Engineer', 'Pre-Sales Engineer'],
    'Implementation Manager / Consultant': ['Implementation Manager', 'Implementation Consultant', 'Implementation Specialist'],
    'Customer Success / Technical Account Manager': ['Customer Success Manager', 'Technical Account Manager'],
    'Technical Project / Program Manager': ['Technical Project Manager', 'Technical Program Manager'],
    'Product Manager': ['Product Manager', 'Technical Product Manager'],
    'AI Engineer': ['AI Engineer', 'Machine Learning Engineer', 'Applied AI Engineer'],
    'Software Engineer': ['Software Engineer', 'Software Developer', 'Application Engineer'],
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
ROUTES = {'greenhouse_site_search': 'Greenhouse', 'ashby_site_search': 'Ashby'}

# Nominal fit, maximum stretch, and explicit title terms for this band.
LEVELS = {
    'Internship': (0, 1, ['intern', 'internship']),
    'Entry': (2, 3, ['junior', 'entry level']),
    'Associate': (3, 5, ['associate']),
    'Mid-Senior': (8, 12, ['senior', 'sr', 'staff', 'principal']),
    'Director': (12, None, ['director']),
    'Executive': (None, None, ['vice president', 'vp', 'head of', 'chief']),
}
# Hard phrases are deliberately narrow. Ambiguous or unstated evidence goes to the judge.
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
                experience_levels=list(LEVELS), preferences=list(PREFERENCES), posted_within=POSTED, routes=ROUTES)


class Selections(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)
    role_categories: list[Term] = Field(default_factory=list)
    custom_roles: list[Term] = Field(default_factory=list)
    cities: list[Term] = Field(default_factory=list)
    workplace: list[Term] = Field(default_factory=lambda: ['On-site', 'Hybrid'])
    remote_regions: list[Term] = Field(default_factory=lambda: ['US'])
    experience_levels: list[Term] = Field(default_factory=list)
    salary_min: int = Field(default=0, ge=0, le=300000, multiple_of=10000)
    posted_within_days: int | None = Field(default=None, ge=0)
    target_count: int = Field(default=20, ge=5, le=50)
    routes: list[Term] = Field(default_factory=lambda: list(ROUTES))
    preferences: list[Term] = Field(default_factory=list)
    note: str = ''
    per_branch_search_budget: int = Field(default=2, ge=0)
    backlog_cap: int = Field(default=40, gt=0)
    recency_bonus: float = Field(default=5, ge=0)
    tavily_credit_usd: float = Field(default=BASIC_CREDIT_USD, gt=0)

    @field_validator('role_categories', 'custom_roles', 'cities', 'workplace', 'remote_regions',
                     'experience_levels', 'routes', 'preferences')
    @classmethod
    def choices(cls, items, info: ValidationInfo):
        allowed = {'role_categories': ROLES, 'workplace': WORKPLACE, 'experience_levels': LEVELS,
                   'routes': ROUTES, 'preferences': PREFERENCES}.get(info.field_name)
        if allowed and any(item not in allowed for item in items):
            raise ValueError('Unknown selection for ' + info.field_name)
        if len(unique(items)) != len(items):
            raise ValueError('Use distinct selections')
        return items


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
    excluded, maximum = [], None
    if s.experience_levels:
        highest = max(list(LEVELS).index(level) for level in s.experience_levels)
        fit, maximum, _ = list(LEVELS.values())[highest]
        label = 'Experience level: ' + ', '.join(s.experience_levels)
        if fit is not None:
            stretch = 'no fixed stretch limit' if maximum is None else f'stretch ≤{maximum} yrs'
            label += f' (fit ≤{fit} yrs, {stretch})'
        guidance.append(label)
        excluded = [term for i, (level, (_, _, terms)) in enumerate(LEVELS.items())
                    if i > highest or (level == 'Internship' and level not in s.experience_levels) for term in terms]
    if s.salary_min:
        guidance.append(f'Minimum annual base salary: USD ${s.salary_min:,}')
    if s.preferences:
        guidance.append('Preferences: ' + ', '.join(s.preferences))
        guidance.extend(PREFERENCES[p][1] for p in s.preferences)
    # A migrated note may combine a full legacy note and several old free-text lists.
    if len(s.note) > NOTE_LIMIT:
        guidance.append('Candidate note (continued): ' + s.note[NOTE_LIMIT:])
    return Criteria(target_roles=roles, seed_titles=seeds, locations=places, remote_ok='Remote' in s.workplace,
                    remote_regions=s.remote_regions, local_workplace=local, max_years_required=maximum,
                    excluded_title_terms=excluded, salary_min=s.salary_min or None,
                    dealbreakers=unique(term for p in s.preferences for term in PREFERENCES[p][0]),
                    candidate_notes=s.note[:NOTE_LIMIT], selection_guidance=guidance, preference_checks=s.preferences,
                    posted_within_days=s.posted_within_days, target_count=s.target_count, enabled_routes=s.routes,
                    per_branch_search_budget=s.per_branch_search_budget, backlog_cap=s.backlog_cap,
                    recency_bonus=s.recency_bonus, tavily_credit_usd=s.tavily_credit_usd)


def migrate(c: Criteria) -> Selections:
    """Project old settings into editable choices. Keep unrepresented free text visible in the note."""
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
        bounded = {level: limit for level, (_, limit, _) in LEVELS.items() if limit is not None}
        if c.max_years_required <= max(bounded.values()):
            nearest = min(bounded, key=lambda level: (abs(bounded[level] - c.max_years_required), -bounded[level]))
            levels = [nearest]
    hits = {t.casefold() for t in c.dealbreakers}
    preferences = [p for p, (terms, _) in PREFERENCES.items() if any(term.casefold() in hits for term in (p, *terms))]
    mapped = {term.casefold() for p in preferences for term in (p, *PREFERENCES[p][0])}
    notes = [c.candidate_notes] if c.candidate_notes else []
    for label, values in [('Must have', c.must_have_keywords), ('Exclude titles containing', c.excluded_title_terms),
                          ('Avoid', [t for t in c.dealbreakers if t.casefold() not in mapped])]:
        if values:
            notes.append(label + ': ' + ', '.join(values))
    if c.max_years_required is not None and (not levels or LEVELS[levels[0]][1] != c.max_years_required):
        notes.append(f'Maximum required experience: {c.max_years_required} years.')
    salary = min(300000, ((c.salary_min or 0) + 9999) // 10000 * 10000)
    if c.salary_min and salary != c.salary_min:
        notes.append(f'Previous exact salary floor: USD ${c.salary_min:,}.')
    return Selections(role_categories=unique(categories), custom_roles=custom, cities=cities,
                      workplace=['On-site', 'Hybrid', *(['Remote'] if c.remote_ok else [])],
                      remote_regions=unique(c.remote_regions), experience_levels=levels, preferences=preferences,
                      salary_min=salary, posted_within_days=c.posted_within_days,
                      target_count=max(5, min(50, c.target_count)), routes=[r for r in c.enabled_routes if r in ROUTES],
                      note=' '.join(' '.join(line.splitlines()) for line in notes), per_branch_search_budget=c.per_branch_search_budget, backlog_cap=c.backlog_cap,
                      recency_bonus=c.recency_bonus, tavily_credit_usd=c.tavily_credit_usd)
