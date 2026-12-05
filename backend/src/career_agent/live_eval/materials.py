"""Import PR3 evidence, benchmark document writers, and judge coverage against cited observations."""
import json
from collections import Counter, defaultdict
from html import escape
from typing import Literal

from pydantic import Field, ValidationError

from ..config import readiness
from ..cover_letter import build_cover_letter
from ..grounded_writing import grounded_run
from ..models import StrictModel
from ..profile_facts import import_document, profile_facts
from ..profile_import import MAX_FILE_BYTES, _read_document
from ..relevance import qualifications
from ..providers import BudgetStop
from ..store import ident
from ..tailoring import tailor_resume
from ..tailoring_keywords import extract_keywords
from ..tailoring_render import resume_text
from ..writing_structured import IncompleteStructuredResponse
from .finder import SCOPE, judge


def save(path, data):
    temp = path.with_suffix(path.suffix + '.tmp')
    temp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    temp.replace(path)


def read_bytes(path):
    with path.open('rb') as stream:
        return stream.read(MAX_FILE_BYTES + 1)


def ingest(store, resume, samples, preferred=()):
    report = dict(document=None, fact_count=0, by_kind={}, errors=[], warnings=[], voice_samples=[])
    if resume:
        try:
            report['document'] = import_document(store, SCOPE, read_bytes(resume), resume.name, 'resume')
            dropped = report['document']['dropped_quotes']
            if dropped:
                report['warnings'].append(f'{len(dropped)} proposed observations failed import verification.')
            coverage = report['document'].get('coverage')
            if coverage and coverage['uncovered_lines']:
                report['warnings'].append(f'{len(coverage["uncovered_lines"])} candidate lines lack a quoted observation.')
        except (BudgetStop, IncompleteStructuredResponse):
            raise
        except (ValueError, OSError) as exc:
            report['errors'].append(f'Resume import failed: {exc}' if isinstance(exc, ValueError) else 'Resume could not be read')
    else:
        report['warnings'].append('Resume missing. Only finder evaluation is available.')
    facts = profile_facts(store, SCOPE)
    report.update(facts=facts, fact_count=len(facts), by_kind=dict(Counter(f['category'] for f in facts)))
    if resume and report['document'] and not qualifications(facts):
        report['warnings'].append('No supported qualification facts were recognized.')
    for sample in samples:
        try:
            content = _read_document(read_bytes(sample), sample.suffix, 'voice')
            report['voice_samples'].append({'file': sample.name, 'excerpt': content[:2000], 'preferred': sample.name in preferred})
        except (ValueError, OSError):
            report['warnings'].append(f'Voice sample could not be read: {sample.name}')
    return report


def cell(value):
    return escape(str(value if value is not None else '')).replace('|', '&#124;').replace('\n', '<br>')


def table(headers, rows):
    def row(values):
        return '| ' + ' | '.join(cell(v) for v in values) + ' |'
    return '\n'.join([row(headers), row(['---'] * len(headers)), *(row(r) for r in rows)])


def render_diff(resume):
    mapped = resume['requirement_map']
    counts = ', '.join(f'{state}: {n}' for state, n in mapped['counts'].items())
    requirements = table(['Posting quote', 'Priority', 'Base assessment', 'Reason', 'Fact IDs', 'Base indices'],
                         ([r['quote'], r['priority'], r['state'], r['reason'], ', '.join(r['fact_ids']),
                           r['base_indices']] for r in mapped['requirements']))
    rows = []
    for row in resume['diff']:
        for a in row['attempts']:
            claims = ' / '.join(f"{c['text']} ({c['verdict']}, {', '.join(c['fact_ids'])}): {c['reason']}"
                                for c in a['claims'])
            rows.append([row['old_index'], a['attempt'], a['after'], a['verdict'], a['reason'],
                         ', '.join(a['fact_ids']), claims])
    detail = table(['Base index', 'Attempt', 'Proposed line', 'Verdict', 'Reason', 'Cited IDs', 'Claim checks'], rows)
    final = table(['Change', 'Original line', 'Final line', 'Verdict', 'Claims', 'Fact IDs', 'Flags'],
                  ([r['status'], r['before'], r['after'], r['verdict'],
                    ' / '.join(c['text'] for c in r['claims']), ', '.join(r['fact_ids']),
                    ' '.join(r['flags'])] for r in resume['diff']))
    return (f"# Resume diff\n\n## Base requirement map ({mapped['status']})\n\n{counts}\n\n{requirements}"
            f'\n\n## Proposed rewrites\n\n{detail}\n\n## All final lines\n\n{final}\n\n'
            + '\n'.join(cell(f) for f in resume['flags']) + '\n')


def revert_reasons(resume):
    """Retain the last actionable reason and line identity even when a writer omits its revision."""
    def reason(row):
        if row.get('revert_reason'):
            return row['revert_reason']
        if row.get('guard_reverted'):
            return 'Rubric guard preserved ' + ', '.join(row['guard_reverted']) + '.'
        return next((a['reason'] for a in reversed(row['attempts']) if a.get('reason')), 'No checked replacement.')

    return [dict(old_index=row['old_index'], fact_ids=row['fact_ids'], reason=reason(row))
            for row in resume['diff'] if row.get('verdict') == 'reverted']


def write_materials(store, job, folder, profile, *, run_id=None):
    rid = run_id or f'writing-{folder.name}-{ident()}'
    identity = job['identity']
    if not readiness(require_search=False, model_key='CAREER_TAILOR_MODEL')['ready']:
        raise ValueError('Live benchmark writers unavailable')
    with grounded_run(store, SCOPE, job, profile['document']['id'], rid, result_type='writing_benchmark',
                      summary='Generated proposals for grounding checks') as call:
        store.event(SCOPE, rid, 'eval_unit', {'stage': 'tailor', 'posting': identity})
        resume = tailor_resume(store, SCOPE, job, resume_id=profile['document']['id'], call=call, run_id=rid)
        save(folder / 'gate.json', resume['gate'])
        save(folder / 'resume.json', resume)
        base = [line for line in resume['base_lines'] if line['grounded']]
        (folder / 'base-resume.txt').write_text(resume_text(base) + '\n', encoding='utf-8')
        (folder / 'resume.txt').write_text(resume_text(resume['lines']) + '\n', encoding='utf-8')
        (folder / 'diff.md').write_text(render_diff(resume), encoding='utf-8')

        store.event(SCOPE, rid, 'eval_unit', {'stage': 'cover', 'posting': identity})
        letter = build_cover_letter(store, SCOPE, job, resume, call=call, samples=profile['voice_samples'])
        save(folder / 'cover.json', letter)
        (folder / 'cover.txt').write_text(letter['text'] + '\n', encoding='utf-8')
        with (folder / 'diff.md').open('a', encoding='utf-8') as stream:
            stream.write('\n## Cover letter checks\n\n' + table(
                ['Draft', 'Paragraph', 'Sentence', 'Attempt', 'Text', 'Verdict', 'Reason', 'Fact IDs'],
                ([a.get('draft_attempt', 1), a['paragraph_index'] + 1, a['sentence_index'] + 1, a['attempt'], a['text'], a['verdict'],
                  a.get('omitted_reason') or a['reason'], ', '.join(a['fact_ids'])] for a in letter['attempts'])) + '\n')
    cost = store.run_cost(SCOPE, rid)
    store.event(SCOPE, rid, 'application_cost', dict(posting=identity, stages=cost['stages'], usd=cost['estimated_usd'],
                                                         held_usd=cost['reserved_usd']))
    return {'reverts': revert_reasons(resume), 'cost_usd': cost['estimated_usd'], 'stages': cost['stages'], 'folder': folder.name, 'identity': identity, 'changes': resume['summary'],
            'resume_flags': resume['flags'], 'cover_flags': letter['flags']}


class Requirements(StrictModel):
    quotes: list[str]


class Requirement(StrictModel):
    requirement_quote: str = Field(min_length=3, max_length=900)
    category: Literal['A', 'B', 'C']
    reason: str = Field(min_length=1, max_length=800)
    fact_id: str | None
    fact_quote: str | None
    resume_quote: str | None


class Coverage(StrictModel):
    requirements: list[Requirement]


def coverage(store, job, folder, facts):
    resume = json.loads((folder / 'resume.json').read_text(encoding='utf-8'))
    lines = [line['text'] for line in resume['lines'] if line['section'] != 'Contact']
    rid = 'gap-' + folder.name
    store.event(SCOPE, rid, 'eval_unit', {'stage': 'gap', 'posting': job['identity']})
    extracted = judge(store, rid, Requirements, 'extract_requirements',
                      'List every distinct explicit hiring qualification or requirement, required or preferred. '
                      'Copy a short contiguous verbatim quote for each. Keyword hints help locate requirements. '
                      'Exclude responsibilities, benefits and generic company descriptions.',
                      {'posting_text': job['description'], 'keyword_hints': extract_keywords(job)}, 3000)
    quotes, rejected = [], []
    for q in extracted.quotes:
        if len(q.strip()) < 3 or q not in job['description'] or q in quotes:
            rejected.append(q)
        else:
            quotes.append(q)
    save(folder / 'requirements.json', {'quotes': quotes, 'invalid_or_duplicate_quotes': rejected})

    # Freeze the denominator before the reviewer sees candidate evidence. A missing or
    # duplicate judgment remains visible even when the model supplies a plausible subset.
    judgments = defaultdict(list)
    judge_error = None
    if quotes:
        try:
            result = judge(store, rid, Coverage, 'assess_requirements',
                           'Evaluate every supplied requirement exactly once, copying its requirement quote. '
                           'A = no supporting profile observation, B = supported but absent or undersold in the '
                           'final resume, C = clearly covered by the final resume. For B/C copy a supporting '
                           'fact ID and an exact quote from its source quote. For C also quote the supporting '
                           'resume text. Use null for unused citations. Explain each judgment briefly.',
                           {'requirements': quotes, 'qualification_facts': facts, 'final_resume_lines': lines}, 4000)
            for requirement in result.requirements:
                judgments[requirement.requirement_quote].append(requirement.model_dump())
        except (IncompleteStructuredResponse, ValidationError) as exc:
            judge_error = type(exc).__name__
    by_id = {f['id']: f for f in facts}
    counts = dict.fromkeys(('A', 'B', 'C', 'unverified'), 0)
    rows = []
    for q in quotes:
        matches = judgments.pop(q, [])
        r = matches[0] if len(matches) == 1 else {'requirement_quote': q}
        problem = None
        if len(matches) != 1:
            problem = 'Missing or duplicate judgment'
        elif r['category'] in ('B', 'C') and (r['fact_id'] not in by_id or not (r['fact_quote'] or '').strip()
                                              or r['fact_quote'] not in by_id[r['fact_id']]['quote']):
            problem = 'Missing supporting fact ID or verbatim fact quote'
        elif r['category'] == 'C' and (not (r['resume_quote'] or '').strip()
                                      or not any(r['resume_quote'] in line for line in lines)):
            problem = 'Missing verbatim final resume quote'
        elif r['category'] == 'A' and (r['fact_id'] or r['fact_quote'] or r['resume_quote']):
            problem = 'Unsupported classification contains a citation'
        counts['unverified' if problem else r['category']] += 1
        rows.append({**r, 'citation_error': problem})
    return {'identity': job['identity'], 'requirements': rows, 'counts': counts,
            'unrequested_judgments': dict(judgments), 'judge_error': judge_error}
