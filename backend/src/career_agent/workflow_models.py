"""Small public contracts for dispatching research; no arbitrary agent/tool execution."""
from typing import Literal
from pydantic import Field
from .models import StrictModel


class ResearchRequest(StrictModel):
    job_id: str = Field(min_length=1, max_length=100)
    agents: list[Literal['company', 'recruiter']] = Field(default_factory=lambda: ['company', 'recruiter'], min_length=1, max_length=2)
    refresh: bool = False


class JourneyRequest(StrictModel):
    source: Literal['web', 'linkedin_browser'] = 'linkedin_browser'
    max_results: int = Field(default=1, ge=1, le=20)
    cover_letter: bool = True
    authorize_submission: bool = False
