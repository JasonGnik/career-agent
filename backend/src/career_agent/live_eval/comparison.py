"""An independent, citation-checked writing arm and a blinded paired review."""
import json
import os
import unicodedata
from collections import Counter
from random import SystemRandom
from typing import Annotated, Literal

from pydantic import Field, ValidationError

from ..cover_letter import CoverProposal
from ..models import StrictModel
from ..tailoring import ResumeProposal
from ..tailoring_render import resume_paragraphs
from ..writing_structured import IncompleteStructuredResponse
from .finder import SCOPE, judge
from .materials import qualifications, save, table

SONNET = 'claude-sonnet-4-6'
HAIKU = 'claude-haiku-5-5'
Score = Annotated[int, Field(strict=True, ge=1, le=5)]


class Edit(StrictModel):
    index: int = Field(strict=True, ge=0)
    text: str = Field(min_length=1, max_length=1300, pattern=r'\S')
    fact_ids: list[str]


class Proposal(StrictModel):
    edits: list[Edit]


class Claim(StrictModel):
    span: str = Field(min_length=1, pattern=r'\S')
    verdict: Literal['supported', 'unsupported']
    reason: str = Field(min_length=1, max_length=800, pattern=r'\S')


class Verification(StrictModel):
    claims: list[Claim]


class Ratings(StrictModel):
    relevance: Score
    readability: Score
    truthfulness: Score
    recruiter_preference: Score
    rationale: str = Field(min_length=1, max_length=800, pattern=r'\S')


class PairedReview(StrictModel):
    A: Ratings
    B: Ratings


METRICS = ('relevance', 'readability', 'truthfulness', 'recruiter_preference')


def writer_model():
    return os.getenv('CAREER_TAILOR_MODEL') or SONNET


def _coverage_chars(text):
    """Yield content characters and whether a word space precedes each one."""
    # At a span boundary or next to punctuation, spacing is optional ("a—b" / "a - b").
    space_before = None
    for char in unicodedata.normalize('NFKC', text).casefold():
        if unicodedata.category(char).startswith('P') or char in ('−', 'ʼ'):
            # Straight and curly quotes, apostrophes and dash variants all count as punctuation.
            space_before = None
        elif char.isspace():
            if space_before is not None:
                space_before = True
        else:
            yield char, space_before
            space_before = False


def check_line(store, rid, edit, facts, allowed):
    ids = set(edit.fact_ids)
    if not ids or not ids <= allowed or not edit.text.isprintable():
        return [], 'Invalid citations, role attribution, or nonprinting text'
    try:
        result = judge(store, rid, Verification, 'verify_rewrite_claims',
                       'Independently split this entire line into atomic claims. Copy consecutive, verbatim spans '
                       'including punctuation that together reproduce the whole line. Check each claim using ONLY '
                       'the supplied cited facts. Check attribution, ownership, tools, dates, and metrics. Mark '
                       'unsupported whenever uncertain. Explain every verdict.',
                       {'line': edit.text, 'cited_facts': [facts[i] for i in sorted(ids)]}, 1800, model=HAIKU)
    except (ValidationError, IncompleteStructuredResponse):
        return [], 'Verifier returned an incomplete claim check'
    claims = [c.model_dump() for c in result.claims]
    # Require coverage of the actual text. A favorable verdict on just its first clause is insufficient.
    remaining = _coverage_chars(edit.text)
    line_char, line_space = next(remaining, (None, None))
    if line_char is None:
        return claims, 'Verifier did not cover the entire proposed line'
    for claim in result.claims:
        for char, space in _coverage_chars(claim.span):
            different_spacing = None not in (space, line_space) and space != line_space
            if char != line_char or different_spacing:
                return claims, 'Verifier span differs from the proposed line'
            line_char, line_space = next(remaining, (None, None))
    if line_char is not None:
        return claims, 'Verifier did not cover the entire proposed line'
    reasons = [c.reason for c in result.claims if c.verdict == 'unsupported']
    return claims, ' '.join(reasons)


def rewrite(store, rid, surface, job, base, allowed, facts, samples):
    output = list(base)
    attempts, errors = [], []
    pending = set(allowed)
    for attempt in (1, 2):
        if not pending:
            break
        context = {'posting': {k: job[k] for k in ('title', 'company', 'description')},
                   'lines': [{'index': i, 'original': base[i], 'allowed_fact_ids': sorted(allowed[i])}
                             for i in sorted(pending)], 'facts': list(facts.values())}
        if surface == 'cover':
            context['voice_samples_for_style_only'] = samples
        if attempt == 2:
            context['rejected_edits'] = [row for row in attempts if row['index'] in pending]
        try:
            proposed = judge(store, rid, Proposal, 'rewrite_' + surface,
                             f'Freely rewrite the supplied {surface} lines for this job. Keep their indices. '
                             'Cite all and only the profile fact IDs supporting each changed line. For a resume '
                             'preserve the original employer and role. For a letter use the samples only for tone. '
                             'Omit a line if it already works or cannot be improved truthfully. Supply one edit '
                             'per index and no line breaks.', context, 4000, model=writer_model())
        except (ValidationError, IncompleteStructuredResponse):
            errors.append('Incomplete proposal. Original lines retained.')
            break
        counts = Counter(e.index for e in proposed.edits)
        retry = set()
        for edit in proposed.edits:
            claims = []
            if edit.index not in pending or counts[edit.index] != 1:
                reason = 'Unknown or duplicate line index'
            elif edit.text == base[edit.index]:
                continue
            else:
                claims, reason = check_line(store, rid, edit, facts, allowed[edit.index])
            attempts.append({**edit.model_dump(), 'attempt': attempt, 'claims': claims, 'reason': reason,
                             'verdict': 'blocked' if reason else 'allowed'})
            if reason:
                if edit.index in pending:
                    retry.add(edit.index)
            else:
                output[edit.index] = edit.text
        pending = retry
    blocked = {a['index'] for a in attempts if a['verdict'] == 'blocked'}
    changed = {i for i, (a, b) in enumerate(zip(base, output)) if a != b}
    return dict(lines=output, attempts=attempts, errors=errors, changed=len(changed),
                blocked=len(blocked), reverted=len(blocked - changed))


def strict_stats(raw, schema, index_key, rows, cover=False):
    """Read the strict validator's actual outcomes, including whole-proposal rejections."""
    proposals = (raw or {}).get('edits', []) if isinstance(raw, dict) else []
    try:
        edits = schema.model_validate(raw).edits
        indices = [getattr(e, index_key) for e in edits]
        valid = not cover or (len(indices) == len(set(indices)) and all(i in rows for i in indices))
    except ValidationError:
        valid = False
    blocked = set()
    for n, proposal in enumerate(proposals if isinstance(proposals, list) else []):
        i = proposal.get(index_key) if isinstance(proposal, dict) else None
        if type(i) is not int:
            blocked.add(f'invalid-{n}')
        elif not valid or i not in rows or rows[i]['flags']:
            blocked.add(i)
    changed = sum(r['before'] != r['after'] and r['after'] is not None for r in rows.values())
    return dict(changed=changed, blocked=len(blocked), reverted=len(blocked))


def resume_text(lines):
    return '\n'.join(text for text, _ in resume_paragraphs({'lines': lines}))


def write_pair_diff(folder, resume, strict_resume_rows, strict_letter_rows, resume_rewrites, letter_rewrites):
    rows = []
    for surface, strict_rows, llm in [('Resume', strict_resume_rows, resume_rewrites), ('Letter', strict_letter_rows, letter_rewrites)]:
        for i, r in strict_rows.items():
            checks = [a for a in llm['attempts'] if a['index'] == i]
            verdicts = [f"{a['verdict']} {a['reason']}".strip() for a in checks]
            text = llm['lines'][i] if surface == 'Letter' or resume['base_lines'][i]['grounded'] else ''
            strict_verdict = r.get('status', 'Original')
            if r['flags']:
                strict_verdict = 'Blocked: ' + ' '.join(r['flags'])
            elif r['after'] and r['before'] != r['after']:
                strict_verdict = 'Allowed'
            rows.append([surface, i, r['before'], r['after'], text, strict_verdict, ' / '.join(verdicts) or 'Original'])
    rows.extend(['Resume', '', '', r['after'], '', 'Added', ''] for r in resume['diff'] if r['old_index'] is None)
    diff = folder / 'diff.md'
    heading = '\n## Paired comparison\n\n'
    strict_diff = diff.read_text(encoding='utf-8').partition(heading)[0]
    with diff.open('w', encoding='utf-8') as stream:
        stream.write(strict_diff + heading + table(
            ['Document', 'Index', 'Original', 'Strict', 'LLM', 'Strict verdict', 'LLM verdict'], rows) + '\n')

        stream.write('\n### LLM proposal checks\n\n' + table(
            ['Document', 'Line', 'Attempt', 'Proposed text', 'Fact IDs', 'Verdict', 'Claim checks or reason'],
            ([surface, a['index'], a['attempt'], a['text'], ', '.join(a['fact_ids']), a['verdict'],
              ' '.join([a['reason'], *(f"{c['span']} ({c['verdict']}): {c['reason']}" for c in a['claims'])])]
             for surface, result in [('Resume', resume_rewrites), ('Letter', letter_rewrites)] for a in result['attempts'])) + '\n')


def blind_review(store, rid, job, facts, versions):
    mapping = ['strict', 'llm']
    SystemRandom().shuffle(mapping)
    blinded = {label: {'resume': resume_text([r for r in versions[arm][0] if r['section'] != 'Contact']),
                       'cover': versions[arm][1]} for label, arm in zip(('A', 'B'), mapping)}
    decision = judge(store, rid, PairedReview, 'score_documents',
                     'Review both anonymous resume and cover-letter pairs as a recruiter. Score each pair on each '
                     'dimension, independently, from 1 (poor) to 5 (excellent): job relevance, naturalness and '
                     'readability, truthfulness against the facts, and likelihood a recruiter would prefer the pair. '
                     'Give one short rationale for each. Treat the ordering as random.',
                     {'posting': {k: job[k] for k in ('title', 'company', 'description')},
                      'facts': list(facts.values()), 'documents': blinded}, 900, model=SONNET)
    scores = {arm: getattr(decision, label).model_dump() for label, arm in zip(('A', 'B'), mapping)}
    return dict(zip(('A', 'B'), mapping)), scores


def compare(store, job, folder, profile):
    resume = json.loads((folder / 'resume.json').read_text())
    cover = json.loads((folder / 'cover.json').read_text())
    facts = {f['id']: f for f in qualifications(profile['facts'])}
    base = resume['base_lines']
    permitted = {}
    for i, line in enumerate(base):
        roles = {facts[f]['key'].split('.bullet.')[0] for f in line['fact_ids']
                 if f in facts and '.bullet.' in facts[f]['key']}
        if line['grounded'] and roles:
            permitted[i] = {f for f, row in facts.items() if row['key'].rsplit('.', 1)[0] in roles
                            or row['key'].split('.bullet.')[0] in roles}
    rid = 'comparison-' + folder.name
    def unit(stage):
        store.event(SCOPE, rid, 'eval_unit', {'stage': stage, 'posting': job['identity']})

    unit('llm_resume')
    resume_rewrites = rewrite(store, rid, 'resume', job, [r['text'] for r in base], permitted, facts, [])
    save(folder / 'llm-resume.json', resume_rewrites)
    lines = [{**line, 'text': resume_rewrites['lines'][i]} for i, line in enumerate(base) if line['grounded']]
    (folder / 'llm-resume.txt').write_text(resume_text(lines) + '\n', encoding='utf-8')

    unit('llm_cover')
    sentences = cover['sentences']
    original = [s['text'] for s in cover['base_sentences']]
    letter_rewrites = rewrite(store, rid, 'cover', job, original, {i: set(facts) for i in range(len(original))},
                 facts, profile['voice_samples'])
    save(folder / 'llm-cover.json', letter_rewrites)
    letter = '\n\n'.join(' '.join(letter_rewrites['lines'][i] for i, s in enumerate(sentences) if s['paragraph_index'] == p)
                         for p in range(len(cover['paragraphs'])))
    (folder / 'llm-cover.txt').write_text(letter + '\n', encoding='utf-8')

    strict_resume_rows = {r['old_index']: r for r in resume['diff'] if r['old_index'] is not None}
    strict_letter_rows = {i: {'before': original[i], 'after': s['text'], 'flags': s['flags']} for i, s in enumerate(sentences)}
    strict = [strict_stats(resume['proposal'], ResumeProposal, 'old_index', strict_resume_rows),
              strict_stats(cover['proposal'], CoverProposal, 'sentence_index', strict_letter_rows, cover=True)]
    write_pair_diff(folder, resume, strict_resume_rows, strict_letter_rows, resume_rewrites, letter_rewrites)
    unit('quality')
    mapping, scores = blind_review(store, rid, job, facts, {
        'strict': (resume['lines'], cover['text']), 'llm': (lines, letter)})
    result = dict(identity=job['identity'], mapping=mapping, scores=scores,
                  stats={arm: {k: sum(r[k] for r in pair) for k in ('changed', 'blocked', 'reverted')}
                         for arm, pair in [('strict', strict), ('llm', [resume_rewrites, letter_rewrites])]})
    save(folder / 'quality.json', result)
    return result
