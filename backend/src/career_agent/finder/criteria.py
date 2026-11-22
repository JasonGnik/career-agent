"""Private Finder settings and deterministic checks on employer-supplied evidence."""
import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Annotated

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


def rejection(job: JobRecord, criteria: Criteria, today: date):
    title = words(job.title)
    if not any(words(term) and words(term) <= title for term in criteria.target_roles + criteria.seed_titles):
        return 'title outside configured roles and seed titles'
    remote = job.remote_status == 'remote' or (
        job.remote_status == 'unknown' and contains_term(job.location, 'remote')
        and not re.search(r'\b(?:non[- ]remote|no remote|not remote|hybrid)\b', job.location, re.I))
    if remote and not criteria.remote_ok:
        return 'remote excluded'
    if criteria.locations and not remote and not any(
            words(place) <= words(job.location) for place in criteria.locations):
        return 'location outside configured locations'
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
        for item in experience_evidence({'description': job.description}):
            if not item.get('uncertain') and item['years'] > criteria.max_years_required:
                return f"requires {item['years']} years (maximum {criteria.max_years_required})"
    if criteria.posted_within_days is not None:
        age = age_days(job.posted_at, today)
        if age is None or not 0 <= age <= criteria.posted_within_days:
            return 'missing, future or out-of-window posting date'
    return None
