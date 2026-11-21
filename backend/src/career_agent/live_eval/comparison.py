"""Independent blind reviews of the paired resumes and the final cover letter."""
import json
from random import SystemRandom
from typing import Annotated

from pydantic import Field

from ..claim_checker import HAIKU
from ..cover_letter import posting_context, voice_context
from ..models import StrictModel
from ..tailoring import qualification_facts
from ..tailoring_render import resume_paragraphs
from .finder import SCOPE, judge
from .materials import qualifications, save

Score = Annotated[int, Field(strict=True, ge=0, le=1)]


class Ratings(StrictModel):
    relevance: Score
    readability: Score
    truthfulness: Score
    recruiter_preference: Score
    rationale: str = Field(min_length=1, max_length=800, pattern=r'\S')


class LetterRatings(StrictModel):
    relevance: Score
    specificity: Score
    voice_match: Score
    truthfulness: Score
    recruiter_preference: Score
    rationale: str = Field(min_length=1, max_length=800, pattern=r'\S')


LETTER_METRICS = ('relevance', 'specificity', 'voice_match', 'truthfulness', 'recruiter_preference')


def blind_letter_review(store, rid, job, profile, letter):
    samples = voice_context(profile.get('voice_samples', []))
    rating = judge(store, rid, LetterRatings, 'score_cover_letter',
                   'Award one point per satisfied criterion, zero otherwise. Relevance: addresses a quoted job '
                   'requirement. Specificity: gives a concrete work example. Voice match: uses phrasing consistent '
                   'with the target samples (or direct personal prose if absent). Truthfulness: every factual '
                   'premise is evidenced. Recruiter preference: explicitly connects a supported example to an '
                   'employer need. Identify the evidence for awarded points.',
                   {'letter': letter, 'posting': posting_context(job), 'voice_samples': samples,
                    'facts': list(qualification_facts(profile['facts']).values())}, 700, model=HAIKU).model_dump()
    return {**rating, 'points': sum(rating[k] for k in LETTER_METRICS)}


class PairedReview(StrictModel):
    A: Ratings
    B: Ratings


METRICS = ('relevance', 'readability', 'truthfulness', 'recruiter_preference')


def resume_text(lines):
    return '\n'.join(text for text, _ in resume_paragraphs({'lines': lines}))


def blind_review(store, rid, job, facts, versions):
    mapping = ['agent', 'base']
    SystemRandom().shuffle(mapping)
    blinded = {label: resume_text([r for r in versions[arm] if r['section'] != 'Contact']) for label, arm in zip(('A', 'B'), mapping)}
    decision = judge(store, rid, PairedReview, 'score_documents',
                     'Award one point per satisfied criterion, zero otherwise, independently for each resume. '
                     'Relevance: an evidenced example matches a stated requirement. Readability: experience '
                     'bullets clearly identify the action. Truthfulness: every qualification follows from the '
                     'facts with its original scope. Recruiter preference: the leading experience bullet shows '
                     'a concrete match to the role. Justify the points with examples.',
                     {'posting': {k: job[k] for k in ('title', 'company', 'description')},
                      'facts': list(facts.values()), 'documents': blinded}, 900, model=HAIKU)
    scores = {arm: getattr(decision, label).model_dump() for label, arm in zip(('A', 'B'), mapping)}
    return dict(zip(('A', 'B'), mapping)), scores


def compare(store, job, folder, profile):
    resume = json.loads((folder / 'resume.json').read_text(encoding='utf-8'))
    if 'requirement_map' not in resume:
        raise ValueError('Rerun the tailor stage to compare a CA-12 resume with its base.')
    letter = json.loads((folder / 'cover.json').read_text(encoding='utf-8'))
    base = [r for r in resume['base_lines'] if r['grounded']]
    (folder / 'base-resume.txt').write_text(resume_text(base) + '\n', encoding='utf-8')
    rid = 'comparison-' + folder.name
    store.event(SCOPE, rid, 'eval_unit', {'stage': 'quality', 'posting': job['identity']})
    facts = {f['id']: f for f in qualifications(profile['facts'])}
    mapping, scores = blind_review(store, rid, job, facts, {'agent': resume['lines'], 'base': base})
    blocked = sum(any(a['verdict'] != 'supported' for a in row['attempts']) for row in resume['diff'])
    stats = dict(changed=resume['summary']['reworded'], blocked=blocked,
                 reverted=sum(r['verdict'] == 'reverted' for r in resume['diff']))
    result = dict(rubric='binary-criteria-v1', identity=job['identity'], mapping=mapping, scores=scores,
                  stats={'agent': stats, 'base': dict.fromkeys(stats, 0)})
    result.update(cover=None, cover_status='pending' if letter['text'] else 'omitted')
    save(folder / 'quality.json', result)
    if letter['text']:
        result['cover'] = blind_letter_review(store, rid, job, profile, letter['text'])
        result['cover_status'] = 'scored'
        save(folder / 'quality.json', result)
    return result
