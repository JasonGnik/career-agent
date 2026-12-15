"""One posting decision for discovery, review and delivery."""
from dataclasses import dataclass, field, replace
from datetime import date

from .constraints import RESTRICTION, _workplace, constraints
from .criteria import Criteria, JobRecord, exclusion, level_conflict, level_rejection
from .fit import fit_score
from .levels import posting_level
from .preferences import FinderPreferences
from .roles import role_match


@dataclass(frozen=True)
class Decision:
    decision: str
    score: int
    reason: str
    matches: tuple[str, ...] = ()
    workplace: dict | None = field(default=None, hash=False, compare=False)

    def card(self) -> dict:
        card = dict(decision=self.decision, overall=self.score, rank_score=self.score,
                    rank_reason=self.reason, match_reason=self.reason, matched_criteria=list(self.matches),
                    eligibility_unverified=self.decision == 'maybe')
        if self.workplace:
            card.update(self.workplace)
        return card


WORKPLACE_FIELDS = ('location', 'source_location', 'country_codes', 'remote_status')


def source_alias(job: JobRecord, primary_description: str) -> dict:
    alias = {key: getattr(job, key) for key in ('company', 'title', 'url', 'provider_id', 'board', *WORKPLACE_FIELDS)}
    alias['country_codes'] = list(job.country_codes)
    if job.posting_flag:
        alias['posting_flag'] = True
    if job.description != primary_description:
        alias['description'] = job.description
    return alias


def decide(job: JobRecord, criteria: Criteria, today: date, preferences: FinderPreferences,
           skills: tuple[str, ...] = ()) -> Decision:
    best = _decide(job, criteria, today, preferences, skills)
    if not job.source_aliases:
        return best
    selected = {key: getattr(job, key) for key in WORKPLACE_FIELDS}
    for alias in job.source_aliases:
        if best.decision == 'keep':
            break
        # Legacy identity-only aliases lack enough evidence to change eligibility.
        if not isinstance(alias, dict) or not all(key in alias for key in WORKPLACE_FIELDS):
            continue
        workplace = {key: alias[key] for key in WORKPLACE_FIELDS}
        description = alias.get('description', job.description)
        # A bare location tag cannot override an explicit residency requirement.
        if RESTRICTION.search(job.description) and not RESTRICTION.search(description):
            (allowed, _), _ = _workplace(replace(job, **workplace), criteria)
            if allowed is False:
                continue
        workplace.update(title=alias.get('title', job.title), description=description,
                         posting_flag=job.posting_flag or alias.get('posting_flag', False))
        result = _decide(replace(job, **workplace), criteria, today, preferences, skills)
        if result.decision == 'keep' or (result.decision == 'maybe' and best.decision == 'cut'):
            best, selected = result, workplace
    return replace(best, workplace=selected)


def _decide(job: JobRecord, criteria: Criteria, today: date, preferences: FinderPreferences,
            skills: tuple[str, ...]) -> Decision:
    def cut(reason: str) -> Decision:
        return Decision('cut', 0, 'Cut: ' + ' '.join(reason.split()))

    if reason := exclusion(job, criteria, today):
        return cut(reason)
    matches, unknowns = [], []
    if criteria.target_roles:
        matched, evidence = role_match(job.title, job.description, criteria.seed_titles or criteria.target_roles)
        if matched is False:
            return cut(evidence)
        (matches if matched else unknowns).append(evidence)
    if reason := level_rejection(job, criteria):
        return cut(reason)
    if (criteria.experience_levels or criteria.experience_years is not None) and not level_conflict(job, criteria):
        level = posting_level(job)
        if level.evidence:
            matches.append(level.evidence)
        else:
            unknowns.append('level unstated')
    for met, evidence in constraints(job, criteria, preferences):
        if met is False:
            return cut(evidence)
        (matches if met else unknowns).append(evidence)
    if not job.description.strip():
        unknowns.append('description missing')
    confirmed = tuple(dict.fromkeys(' '.join(v.split()) for v in matches if v.strip()))
    uncertain = tuple(dict.fromkeys(' '.join(v.split()) for v in unknowns if v.strip()))
    score = fit_score(job, criteria, confirmed, uncertain, skills)
    if uncertain:
        return Decision('maybe', score, 'Maybe: ' + ' · '.join(uncertain[:2]), confirmed)
    reason = ' · '.join(confirmed[:3]) or 'Meets all selected filters'
    return Decision('keep', score, 'Keep: ' + reason, confirmed)


def from_posting(posting: dict) -> JobRecord:
    data = dict.fromkeys(('company', 'title', 'location', 'url', 'description', 'route', 'board'), '')
    data.update({k: v for k, v in posting.items() if k in JobRecord.__dataclass_fields__ and v is not None})
    data.setdefault('posted_at', None)
    return JobRecord(**data)
