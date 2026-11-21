"""Import PR3 evidence, run the PR4 writers, and judge coverage against cited observations."""
import json
from collections import Counter, defaultdict
from html import escape
from typing import Literal

from pydantic import Field, ValidationError

from ..cover_letter import CoverProposal, build_cover_letter
from ..models import StrictModel
from ..packet_writing import packet_writers
from ..profile_facts import import_document, profile_facts
from ..profile_import import MAX_FILE_BYTES, _read_document
from ..relevance import qualifications
from ..providers import BudgetStop
from ..store import ident
from ..tailoring import ResumeProposal, tailor_resume
from ..tailoring_keywords import extract_keywords
from ..tailoring_render import resume_paragraphs
from ..writing_structured import IncompleteStructuredResponse
from .finder import SCOPE, judge


def save(path, data):
    temp = path.with_suffix(path.suffix + '.tmp')
    temp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    temp.replace(path)


def read_bytes(path):
    with path.open('rb') as stream:
        return stream.read(MAX_FILE_BYTES + 1)


def ingest(store, resume, samples):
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
            report['voice_samples'].append({'file': sample.name, 'excerpt': content[:2000]})
        except (ValueError, OSError):
            report['warnings'].append(f'Voice sample could not be read: {sample.name}')
    return report


def cell(value):
    return escape(str(value if value is not None else '')).replace('|', '&#124;').replace('\n', '<br>')


def table(headers, rows):
    def row(values):
        return '| ' + ' | '.join(cell(v) for v in values) + ' |'
    return '\n'.join([row(headers), row(['---'] * len(headers)), *(row(r) for r in rows)])


def render_diff(resume, raw):
    entries = {r['old_index']: r for r in resume['diff'] if r['old_index'] is not None}
    edits = raw.get('edits', []) if isinstance(raw, dict) else []
    valid = True
    try:
        ResumeProposal.model_validate(raw)
    except ValueError:
        valid = False
    rows = []
    for edit in edits if isinstance(edits, list) else []:
        edit = edit if isinstance(edit, dict) else {'after': edit}
        index = edit.get('old_index')
        line = entries.get(index, {}) if type(index) is int else {}
        flags = line.get('flags', [])
        if not valid:
            flags = ['Invalid proposal format. All proposed edits were rejected.']
        elif not line:
            flags = ['Unknown original line index.']
        verdict = 'Blocked' if flags or not line.get('grounded') else 'Allowed'
        rows.append([index, line.get('before'), edit.get('after'), line.get('after'), verdict, ' '.join(flags)])
    detail = table(['Base index', 'Original line', 'Proposed rewrite', 'Final line', 'Verdict', 'Reason / flags'], rows)
    final = table(['Change', 'Original line', 'Final line', 'Flags'],
                  ((r['status'], r['before'], r['after'], ' '.join(r['flags'])) for r in resume['diff']))
    return (f'# Resume diff\n\n## Proposed rewrites ({len(rows)})\n\n{detail}\n\n'
            f'## All final lines\n\n{final}\n\n' + '\n'.join(cell(f) for f in resume['flags']) + '\n')


def cover_diff(letter, base, raw):
    rows = []
    try:
        edits = CoverProposal.model_validate(raw).edits
        indices = {e.sentence_index for e in edits}
        valid = len(indices) == len(edits) and all(i < len(base) for i in indices)
    except ValueError:
        valid = False
    proposed = raw.get('edits') if isinstance(raw, dict) else None
    for edit in proposed if isinstance(proposed, list) else []:
        edit = edit if isinstance(edit, dict) else {'text': edit}
        i = edit.get('sentence_index')
        anchored = type(i) is int and 0 <= i < len(base)
        final = letter['sentences'][i] if anchored else {}
        flags = final.get('flags', []) if valid else ['Invalid proposal or sentence index.']
        rows.append([i, base[i]['text'] if anchored else '', edit.get('text'), final.get('text'),
                     'Blocked' if flags else 'Allowed', ' '.join(flags)])
    return '\n## Cover letter proposals\n\n' + table(
        ['Sentence', 'Original', 'Proposed', 'Final', 'Verdict', 'Reason / flags'], rows) + '\n'


def write_materials(store, job, folder, profile):
    rid = f'writing-{folder.name}-{ident()}'
    identity = job['identity']
    with packet_writers(store, SCOPE, job, profile['document']['id'], True, run_id=rid,
                        verifier_model='claude-haiku-5-5') as (rw, cw):
        if not rw.propose or not cw.propose:
            raise ValueError('Live packet writers unavailable')
        # PR4 returns grounded fallback text after verifier errors. Preserve the fallback and
        # stop this benchmark before the next section can send another paid request.
        stopped = []

        def checked(verify):
            def call(context):
                try:
                    return verify(context)
                except Exception as exc:
                    stopped.append(exc)
                    raise
            return call

        def propose_resume(context):
            nonlocal proposal
            proposal = rw.propose(context)
            return proposal

        proposal = None
        store.event(SCOPE, rid, 'eval_unit', {'stage': 'tailor', 'posting': identity})
        resume = tailor_resume(store, SCOPE, job, resume_id=profile['document']['id'],
                               propose=propose_resume, verify=checked(rw.verify))
        save(folder / 'resume.json', {'proposal': proposal, **resume})
        (folder / 'resume.txt').write_text('\n'.join(t for t, _ in resume_paragraphs(resume)) + '\n', encoding='utf-8')
        (folder / 'diff.md').write_text(render_diff(resume, proposal), encoding='utf-8')
        if stopped:
            raise stopped[0]

        base_sentences, cover_proposal = [], None

        def propose_cover(context):
            nonlocal base_sentences, cover_proposal
            base_sentences = context['sentences']
            cover_proposal = cw.propose({**context, 'voice_only_examples': profile['voice_samples'],
                                         'style_guidance': 'Use only the tone and rhythm of the samples. '
                                                           'They supply no candidate evidence.'})
            return cover_proposal

        store.event(SCOPE, rid, 'eval_unit', {'stage': 'cover', 'posting': identity})
        letter = build_cover_letter(store, SCOPE, job, resume, propose=propose_cover, verify=checked(cw.verify))
        save(folder / 'cover.json', {**letter, 'proposal': cover_proposal, 'base_sentences': base_sentences})
        (folder / 'cover.txt').write_text(letter['text'] + '\n', encoding='utf-8')
        with (folder / 'diff.md').open('a', encoding='utf-8') as stream:
            stream.write(cover_diff(letter, base_sentences, cover_proposal))
        if stopped:
            raise stopped[0]
    return {'folder': folder.name, 'identity': identity, 'changes': resume['summary'],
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
