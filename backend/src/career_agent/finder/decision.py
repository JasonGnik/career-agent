"""One posting decision for discovery, review and delivery."""
from dataclasses import dataclass
from datetime import date

from .constraints import constraints
from .criteria import Criteria, JobRecord, exclusion, level_rejection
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

    def card(self) -> dict:
        return dict(decision=self.decision, overall=self.score, rank_score=self.score,
                    rank_reason=self.reason, match_reason=self.reason, matched_criteria=list(self.matches))


def decide(job: JobRecord, criteria: Criteria, today: date, preferences: FinderPreferences,
           skills: tuple[str, ...] = ()) -> Decision:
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
    if criteria.experience_levels or criteria.experience_years is not None:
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
