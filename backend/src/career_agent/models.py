from typing import Literal
from pydantic import BaseModel, Field, ConfigDict, field_validator, model_validator

from .discovery_targets import DEFAULT_BOARD_LIMIT, EARLY_CAREER_ROLES, MAX_BOARD_LIMIT


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Preferences(StrictModel):
    target_roles: str = Field(default=', '.join(EARLY_CAREER_ROLES), min_length=1, max_length=300)
    location: str = Field(default="Chicago", max_length=200)
    locations: list[str] | None = Field(default=None, max_length=10)
    industry_options: list[str] | None = Field(default=None, max_length=15)
    search_note: str = Field(default="", max_length=2000)
    remote: Literal["preferred", "required", "any"] = "preferred"
    constraints: str = Field(default="", max_length=2000)
    weekly_target: int = Field(default=100, ge=1, le=500)
    search_days: int = Field(default=5, ge=1, le=7)
    timezone: Literal["America/Chicago"] = "America/Chicago"
    candidate_level: str = Field(default='', max_length=1000)
    exclude_levels: list[str] = Field(default_factory=list, max_length=20)
    keywords: str = Field(default="", max_length=1000)
    excluded_keywords: str = Field(default="", max_length=1000)
    experience_levels: list[Literal["internship", "entry", "associate", "mid_senior", "director", "executive"]] = Field(default_factory=list, max_length=6)
    employment_types: list[Literal["full_time", "part_time", "contract", "temporary", "internship"]] = Field(default_factory=list, max_length=5)
    workplace_types: list[Literal["remote", "hybrid", "onsite"]] = Field(default_factory=list, max_length=3)
    radius_miles: int | None = Field(default=None, ge=1, le=200)
    posted_within_days: Literal[1, 7, 30] | None = None
    salary_min: int | None = Field(default=None, ge=0, le=10000000)
    salary_currency: Literal["USD", "CAD", "GBP", "EUR"] = "USD"
    companies: str = Field(default="", max_length=1000)
    excluded_companies: str = Field(default="", max_length=1000)
    industries: str = Field(default="", max_length=1000)
    unknown_policy: Literal["include_flagged", "exclude"] = "include_flagged"
    source_domains: list[str] = Field(default_factory=list, max_length=10)
    boards: list[str] = Field(default_factory=list, max_length=3)
    max_boards_per_run: int = Field(default=DEFAULT_BOARD_LIMIT, ge=0, le=MAX_BOARD_LIMIT, strict=True)
    salary_target: int | None = Field(default=None, ge=0, le=10000000)
    discovery_target: Literal[5, 10, 20] = 5
    # None preserves legacy saved filters and immutable historical snapshots.
    # An explicit list is the new single source of preference importance.
    must_have: list[Literal['location', 'workplace_types', 'experience_levels',
        'employment_types', 'posted_within_days', 'keywords', 'companies',
        'industries', 'constraints']] | None = Field(default=None, max_length=9)

    @field_validator('locations', 'industry_options')
    @classmethod
    def clean_choices(cls, value):
        if value is None: return None
        result, seen = [], set()
        for item in value:
            item = item.strip()
            if not item or len(item) > 200:
                raise ValueError('Each choice must contain 1–200 characters')
            if item.casefold() not in seen:
                result.append(item); seen.add(item.casefold())
        return result

    @field_validator('target_roles')
    @classmethod
    def clean_roles(cls, value):
        roles = list(dict.fromkeys(r.strip() for r in value.split(',') if r.strip()))
        if not roles:
            raise ValueError('Choose at least one kind of work')
        return ', '.join(roles)

    @model_validator(mode='after')
    def coherent_preferences(self):
        if self.locations is not None:
            self.location = self.locations[0] if self.locations else ''
        if self.industry_options is not None:
            self.industries = ', '.join(self.industry_options)
        if self.salary_target is not None and self.salary_min is not None and self.salary_min > self.salary_target:
            raise ValueError('Your minimum pay cannot exceed your desired pay')
        if self.must_have is not None:
            self.must_have = list(dict.fromkeys(self.must_have))
            self.remote = ('required' if self.workplace_types == ['remote'] and 'workplace_types' in self.must_have
                           else 'preferred' if 'remote' in self.workplace_types else 'any')
        return self


class MemoryInput(StrictModel):
    kind: Literal["experience", "preference", "procedure", "agent_knowledge"]
    text: str = Field(min_length=3, max_length=2000)
    source_id: str = Field(min_length=1, max_length=100)
    excerpt: str = Field(min_length=3, max_length=2000)


class Feedback(StrictModel):
    decision: Literal["saved", "dismissed", "strong_match", "stretch", "poor_fit", "comment"]
    reason: str = Field(default="", max_length=1000)
    reason_code: Literal["none", "too_senior", "wrong_role", "location", "pay", "other"] = "none"
    remember: bool = False


class RunRequest(StrictModel):
    max_results: int = Field(default=3, ge=1, le=20)
    mode: Literal["anthropic"] = "anthropic"
    source: Literal["web", "greenhouse"] = "web"


class Assessment(StrictModel):
    job_id: str
    category: Literal["direct", "adjacent", "stretch", "uncertain"]
    explanation: str = Field(min_length=1, max_length=2500)
    evidence_ids: list[str] = Field(default_factory=list, max_length=20)
    gaps: list[str] = Field(default_factory=list, max_length=10)
    constraint_status: Literal["clear", "conflict", "unknown"] = "unknown"


class Assessments(StrictModel):
    items: list[Assessment] = Field(max_length=10)


class QualityReview(StrictModel):
    relevance: int = Field(strict=True, ge=0, le=1, description="1 if the output addresses the requested target; otherwise 0.")
    grounding: int = Field(strict=True, ge=0, le=1, description="1 if every material claim has supporting source evidence; otherwise 0.")
    notes: str = Field(default="", max_length=2000)


class DiscoveredJob(StrictModel):
    title: str = Field(min_length=1, max_length=300)
    company: str = Field(min_length=1, max_length=200)
    location: str = Field(default="Unknown", max_length=300)
    description: str = Field(min_length=1, max_length=6000)
    url: str = Field(max_length=2000)
    remote_status: Literal["remote", "hybrid", "onsite", "unknown"] = "unknown"
    source_posted_at: str | None = None
    employment_type: str | None = None
    experience_level: str | None = None
    salary_min: int | None = None
    salary_max: int | None = None
    salary_currency: str | None = None
    salary_period: str | None = None

    @field_validator('salary_period')
    @classmethod
    def canonical_pay_period(cls, value):
        if value and value.strip().casefold() in {'year', 'yearly', 'annually', 'annual', 'per year', 'per_year', 'yr'}:
            return 'annual'
        return value


class DiscoveredJobs(StrictModel):
    jobs: list[DiscoveredJob] = Field(max_length=10)


class RoleAlignment(StrictModel):
    relationship: Literal["direct", "adjacent", "unclear"]
    rationale: str = Field(min_length=10, max_length=500)
    evidence_quote: str = Field(min_length=10, max_length=500)


class DiscoveryResult(DiscoveredJob):
    role_alignment: RoleAlignment | None = None
    source_id: str = Field(min_length=1, max_length=100)
    reason: str = Field(min_length=1, max_length=500)
    evidence_quote: str = Field(min_length=10, max_length=500)
    unknowns: list[str] = Field(default_factory=list, max_length=8)


class DiscoverySubmission(StrictModel):
    jobs: list[DiscoveryResult] = Field(max_length=10)
    summary: str = Field(default="", max_length=2000)


class ReadPostings(StrictModel):
    source_ids: list[str] = Field(min_length=1, max_length=10)
