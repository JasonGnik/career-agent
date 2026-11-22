"""Private Finder settings and deterministic checks on employer-supplied evidence."""
import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from ..employer_boards import words
from ..experience import experience_evidence
from ..filters import contains_term
from ..tavily_search import BASIC_CREDIT_USD
from .yaml_config import read_mapping

Term = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class Criteria(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False, hide_input_in_errors=True)
    target_roles: list[Term] = Field(min_length=1)
    seed_titles: list[Term] = Field(min_length=1)
    locations: list[Term] = Field(default_factory=list)
    remote_ok: bool = True
    max_years_required: int | None = Field(default=None, ge=0)
    must_have_keywords: list[Term] = Field(default_factory=list)
    dealbreakers: list[Term] = Field(default_factory=list)
    target_count: int = Field(default=20, gt=0)
    per_branch_search_budget: int = Field(default=1, ge=0)
    posted_within_days: int | None = Field(default=None, ge=0)
    backlog_cap: int = Field(default=40, gt=0)
    recency_bonus: float = Field(default=5, ge=0)
    tavily_credit_usd: float = Field(default=BASIC_CREDIT_USD, gt=0)
    enabled_routes: list[Term] = Field(min_length=1)

    @field_validator('enabled_routes', 'seed_titles')
    @classmethod
    def distinct(cls, items):
        if len({item.casefold() for item in items}) != len(items):
            raise ValueError('Use distinct entries')
        return items

    @classmethod
    def load(cls, path: Path):
        return cls.model_validate(read_mapping(path.read_text(encoding='utf-8')))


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


def age_days(posted_at, today: date):
    if not posted_at:
        return None
    try:
        value = datetime.fromisoformat(posted_at)
    except (TypeError, ValueError):
        return None
    if value.tzinfo:
        value = value.astimezone(timezone.utc)
    return (today - value.date()).days


class CriterionCheck(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, str_strip_whitespace=True)
    criterion: str = Field(min_length=1, max_length=256)
    met: bool | None
    note: str = Field(min_length=1, max_length=240)
    source: Literal['rules', 'model']


def is_remote(job):
    return job.remote_status == 'remote' or (
        job.remote_status == 'unknown' and contains_term(job.location, 'remote')
        and not re.search(r'\b(?:non[- ]remote|no remote|not remote|hybrid)\b', job.location, re.I))


def location_match(job, criteria):
    if is_remote(job):
        return criteria.remote_ok
    return not criteria.locations or any(words(place) <= words(job.location) for place in criteria.locations)


def required_years(job):
    evidence = experience_evidence({'description': job.description})
    return max((item['years'] for item in evidence if not item.get('uncertain')), default=None)


def rule_checks(job, criteria, today):
    """Observations frozen at discovery. Missing evidence stays unknown."""
    checks = []
    def add(label, met, note):
        checks.append(CriterionCheck(criterion=label, met=met, note=note[:240], source='rules'))

    known_location = job.location.strip().casefold() not in ('', 'unknown') or is_remote(job)
    add('Location and remote work', location_match(job, criteria) if known_location else None,
        'Remote' if is_remote(job) else job.location or 'Location not stated')
    if criteria.max_years_required is not None:
        years = required_years(job)
        add(f'Up to {criteria.max_years_required} years required',
            None if years is None else years <= criteria.max_years_required,
            'No definite minimum stated' if years is None else f'{years} years required')
    text = f'{job.company} {job.location} {job.title} {job.description}'
    for term in criteria.dealbreakers:
        hit = contains_term(text, term)
        add(f'Exclude {term}', not hit, 'Found in posting' if hit else 'No mention in posting')
    if criteria.posted_within_days is not None:
        age = age_days(job.posted_at, today)
        add(f'Posted within {criteria.posted_within_days} days',
            None if age is None else 0 <= age <= criteria.posted_within_days,
            f'Posted {job.posted_at[:10]}' if age is not None else 'Posting date unknown')
    return checks


def rejection(job: JobRecord, criteria: Criteria, today: date):
    title = words(job.title)
    if not any(words(term) and words(term) <= title for term in criteria.target_roles + criteria.seed_titles):
        return 'title outside configured roles and seed titles'
    if not location_match(job, criteria):
        return 'remote excluded' if is_remote(job) else 'location outside configured locations'
    text = f'{job.title}\n{job.description}'
    if not job.description.strip():
        return 'missing employer description'
    for term in criteria.dealbreakers:
        if contains_term(f'{job.company}\n{job.location}\n{text}', term):
            return f'dealbreaker: {term}'
    for term in criteria.must_have_keywords:
        if not contains_term(text, term):
            return f'missing required keyword: {term}'
    if criteria.max_years_required is not None:
        years = required_years(job)
        if years is not None and years > criteria.max_years_required:
            return f'requires {years} years (maximum {criteria.max_years_required})'
    if criteria.posted_within_days is not None:
        age = age_days(job.posted_at, today)
        if age is None or not 0 <= age <= criteria.posted_within_days:
            return 'missing, future or out-of-window posting date'
    return None
