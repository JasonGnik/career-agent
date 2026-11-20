"""Review-only material versions and bounded, source-linked document edits."""
from typing import Literal
from pydantic import Field, field_validator, model_validator
from .models import StrictModel


class MaterialInput(StrictModel):
    kind: Literal['resume_variant', 'cover_letter_base']
    name: str = Field(min_length=1, max_length=120)
    text: str = Field(min_length=20, max_length=40000)
    role_family: str = Field(default='', max_length=200)
    material_id: str | None = Field(default=None, max_length=100)
    expected_version: int | None = Field(default=None, ge=1)

    @field_validator('name', 'text')
    @classmethod
    def substantive_text(cls, value, info):
        if len(value.strip()) < (20 if info.field_name == 'text' else 1):
            raise ValueError('Provide substantive material content and a name')
        return value


class WritingRequest(StrictModel):
    job_id: str = Field(min_length=1, max_length=100)
    resume_variant_id: str | None = Field(default=None, max_length=100)
    cover_letter_base_id: str | None = Field(default=None, max_length=100)
    include_cover_letter: bool = True


class WritingCitation(StrictModel):
    source_id: str = Field(min_length=1, max_length=150)
    quote: str | None = Field(default=None, min_length=8, max_length=2000, description='Legacy alternative to evidence_id: exact contextual phrase, normally at least 40 characters. Support the whole claim, not an isolated metric.')
    evidence_id: str | None = Field(default=None, max_length=40, description='Preferred: select a contextual excerpt ID from the input source; the server inserts its original quote. Cite all excerpts needed for the complete claim.')

    @model_validator(mode='after')
    def one_evidence_selector(self):
        if bool(self.evidence_id) == (self.quote is not None):
            raise ValueError('Supply exactly one evidence_id or exact quote')
        return self


class TextEdit(StrictModel):
    before: str = Field(min_length=8, max_length=2500)
    after: str = Field(max_length=2500)
    reason: str = Field(min_length=5, max_length=350)
    citations: list[WritingCitation] = Field(min_length=1, max_length=4)


class CoverParagraph(StrictModel):
    text: str = Field(min_length=8, max_length=1500)
    basis: Literal['candidate', 'company']
    citations: list[WritingCitation] = Field(min_length=1, max_length=4)


class DraftSubmission(StrictModel):
    resume_edits: list[TextEdit] = Field(default_factory=list, max_length=6)
    cover_letter_edits: list[TextEdit] = Field(default_factory=list, max_length=5)
    cover_letter_paragraphs: list[CoverParagraph] = Field(default_factory=list, max_length=4)
    summary: str = Field(min_length=5, max_length=500)
    unknowns: list[str] = Field(default_factory=list, max_length=8, description='Only concrete missing information needed for this application. Do not characterize projects as short-lived, deny broadly transferable experience, or invent permission requirements.')

    @field_validator('summary', mode='before')
    @classmethod
    def bound_review_summary(cls, value):
        # Commentary length must not spend a repair turn or discard valid drafts.
        # The unmodified tool arguments remain in the run trace.
        return value[:500] if isinstance(value, str) else value


class WritingMemory(StrictModel):
    text: str = Field(min_length=5, max_length=500)
    citation: WritingCitation
