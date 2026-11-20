"""Compact specialist deliverables; every factual item carries posting/page evidence."""
from typing import Literal
from pydantic import Field, model_validator
from .models import StrictModel


def known_employer(value):
    """A missing extraction result must not become an employer research query."""
    return isinstance(value, str) and bool(value.strip()) and value.strip().casefold() != 'unknown'


class Citation(StrictModel):
    source_id: str = Field(min_length=1, max_length=100)
    evidence_id: str | None = Field(default=None, max_length=40, description='Preferred: copy an evidence_id returned by read_sources; the server inserts its exact source text.')
    quote: str | None = Field(default=None, min_length=8, max_length=600, description='Legacy alternative: exact source substring. Supply either evidence_id or quote, never both.')

    @model_validator(mode='after')
    def one_evidence_selector(self):
        if bool(self.evidence_id) == (self.quote is not None):
            raise ValueError('Supply exactly one evidence_id or exact quote')
        return self


class Finding(StrictModel):
    repair_id: str | None = Field(default=None, max_length=220, description='When correcting a rejected item, copy its repair_id from the tool result even if the claim changes.')
    category: Literal['company', 'product', 'team', 'role_context', 'hiring']
    claim: str = Field(min_length=5, max_length=600)
    citations: list[Citation] = Field(min_length=1, max_length=3)


class RecruiterContact(StrictModel):
    repair_id: str | None = Field(default=None, max_length=220, description='When correcting a rejected contact, copy its repair_id from the tool result even if the name changes.')
    name: str = Field(min_length=3, max_length=120)
    role: str = Field(min_length=3, max_length=180, description='Exact professional title from cited evidence only; put explanations and conflicting titles in unknowns.')
    company: str = Field(min_length=2, max_length=180)
    profile_url: str = Field(min_length=10, max_length=2000)
    relationship: Literal['employer_recruiter', 'hiring_manager', 'agency_for_role']
    citations: list[Citation] = Field(min_length=1, max_length=4)


class ResearchSubmission(StrictModel):
    findings: list[Finding] = Field(default_factory=list, max_length=5)
    contacts: list[RecruiterContact] = Field(default_factory=list, max_length=3)
    unknowns: list[str] = Field(default_factory=list, max_length=8)


class SourceRead(StrictModel):
    source_ids: list[str] = Field(min_length=1, max_length=5)


class ResearchMemory(StrictModel):
    kind: Literal['agent_knowledge', 'procedure']
    text: str = Field(min_length=5, max_length=1000)
    citation: Citation
