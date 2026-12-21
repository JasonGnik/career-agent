"""Posting evidence is independent of the account choosing a ceiling."""
import re
from dataclasses import dataclass

from .facts import site_level, years_required
from .rule_profile import LEVELS as LEVEL_KEYS

LEVELS = ('Internship', 'Entry', 'Associate', 'Mid-Senior', 'Director', 'Executive')
RANK = {level: i for i, level in enumerate(LEVELS)}


@dataclass(frozen=True)
class PostingLevel:
    level: str
    evidence: str
    people_manager: bool
    years: int | None


def posting_level(job):
    fields = job if isinstance(job, dict) else vars(job)
    tag = fields.get('site_seniority') or ''
    key = site_level(tag)
    level = dict(zip(LEVEL_KEYS, LEVELS)).get(key, 'Unknown')
    years = years_required(fields.get('description') or '', fields.get('experience_years_min'))
    evidence = [f'Site level: {tag}'] if key else []
    if not evidence and (matched := re.search(r'\bnew[- ]grad(?:uate)?\b', fields.get('title') or '', re.I)):
        evidence.append(matched[0])
    if years:
        low, high = years
        band = str(low) if low == high else f'{low}–{high}'
        evidence.append('1 year required' if band == '1' else f'{band} years required')
    return PostingLevel(level, ', '.join(evidence), False, years[0] if years else None)
