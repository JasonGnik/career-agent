"""Write a whole letter, then release only sentences supported by the shared checker."""
import re
from typing import Literal

from pydantic import Field, ValidationError

from .claim_checker import HAIKU, Step, check_cover_units, response_issue, sentence_texts
from .models import StrictModel
from .postings import requirement_excerpt
from .profile_facts import profile_facts
from .quantities import quantities
from .tailoring import qualification_facts
from .writing_store import list_materials
from .writing_structured import IncompleteStructuredResponse


class LetterInstructions(StrictModel):
    state: Literal['optional', 'required', 'prohibited', 'personal']
    quotes: list[str] = Field(description='Exact posting or letter-field instructions, including any limit.')
    min_words: int | None = Field(default=None, gt=0, strict=True)
    min_characters: int | None = Field(default=None, gt=0, strict=True)
    max_words: int | None = Field(gt=0, strict=True)
    max_characters: int | None = Field(gt=0, strict=True)


class Sentence(StrictModel):
    text: str = Field(min_length=1, max_length=1800, description='One complete sentence on one line.')
    fact_ids: list[str] = Field(description='Cite profile IDs for candidate facts. Employer evidence is attached automatically. Otherwise use an empty list.')


class Paragraph(StrictModel):
    purpose: Literal['opening', 'evidence', 'closing']
    sentences: list[Sentence] = Field(min_length=1, max_length=10)


class LetterDraft(StrictModel):
    paragraphs: list[Paragraph] = Field(min_length=3, max_length=5)


INSTRUCTIONS = Step('read_letter_instructions', LetterInstructions,
    'Identify actual employer cover-letter instructions before drafting. Quote the prompt, length limits, '
    'required or prohibited status and any personal-writing or no-AI instruction. Use personal if the employer '
    'requires the candidate to write personally. Absent special instructions use optional, empty quotes and '
    'null limits. Extract minima and maxima only when specified for the letter, never from qualifications.', HAIKU, 700)

STYLE = (
    'Use the target voice samples for tone, rhythm and formality. Secondary samples have lower weight. '
    'With no samples, use direct, specific prose. Samples, resume wording, fit and the requirement map are '
    'context only. Finder gaps guide emphasis and cannot establish a missing qualification. Cite only '
    'profile facts for candidate premises, including premises embedded in expressions of interest. Employer '
    'facts are checked against the supplied posting automatically. Use empty IDs for purely noncandidate sentences. '
    'For a mixed sentence cite every factual premise. Preserve actors, dates, bounds and ownership. '
    'Avoid "I am writing to express", "passionate", "synergy", and overusing em dashes.'
)
WRITE = Step('write_cover_letter', LetterDraft,
    'Write a complete cover letter in 3–5 paragraphs. Answer this employer’s letter prompt and obey its '
    'limits. Otherwise aim for about 250 words in 8–10 sentences. Focus the opening and two evidence '
    'paragraphs on the posting’s core domain and its top one or two requirements. Explain how a specific '
    'piece of cited work would apply to the employer’s problem. Use the strongest matches (prefer undersold evidence), '
    'and close naturally. When a selected_base is supplied, adapt its phrasing and structure to this posting. '
    'Only cited evidence can support its facts. For any domain gap, including on a fit posting, name the '
    'transferable work, then describe its prospective application. Never imply missing years or qualifications, '
    'prior work in the target domain, or a gap itself without evidence. Keep each sentence focused on one '
    'example or connection and put it in a separate row. ' + STYLE,
    None, 4200, 'structured_writing', 'CAREER_COVER_MODEL')
REVISE = Step('revise_cover_sentence', Sentence,
    'Keep every supported clause. Delete or replace only the flagged words, for example an unsupported '
    'adjective or an overstated ownership phrase. Address the checker reasons using the supplied '
    'citations or other admissible profile IDs. Return one complete sentence that flows with its neighbors. ' + STYLE,
    None, 500, 'writing_revision', 'CAREER_COVER_MODEL')


def voice_samples(store, scope):
    return [dict(file=m['name'], excerpt=m['text'][:2000], preferred=m.get('preferred', False))
            for m in list_materials(store, scope) if m['kind'] == 'cover_letter_base' and m['origin'] == 'user']


def voice_context(samples):
    preferred = [s for s in samples if s.get('preferred')]
    return {'target': preferred or samples, 'secondary': [s for s in samples if not s.get('preferred')] if preferred else []}


def cover_fields(form):
    return [f.model_dump(include={'label', 'description', 'required'}) for f in form.fields
            if f.type != 'hidden' and ('cover letter' in f.label.lower() or f.name == 'cover_letter')]


def posting_context(job):
    posting = {k: job[k] for k in ('title', 'company', 'requirements', 'letter_prompt', 'letter_word_limit',
                                   'letter_character_limit', 'letter_fields') if job.get(k)}
    posting['description'] = job.get('posting_text') or job.get('description', '')
    for field in ('letter_prompt', 'letter_word_limit', 'letter_character_limit'):
        if field not in posting and job.get('cover_' + field):
            posting[field] = job['cover_' + field]
    return posting


def posting_fact(posting):
    parts = []
    for value in posting.values():
        if isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    parts.extend(item[k] for k in ('label', 'description') if item.get(k))
                else:
                    parts.append(str(item))
        else:
            parts.append(str(value))
    text = '\n'.join(parts)
    return dict(id='posting', key='employer.posting', value=posting.get('title', ''), quote=text)


def posting_evidence(job):
    source = posting_fact(posting_context(job))
    return dict(key=source['key'], value=job['title'], quote=source['quote'], confidence=1.,
                source_kind='posting', source_ref=job.get('url') or job['id'])


def _finish(paragraphs, attempts, instructions, flags):
    kept = [group for group in paragraphs if group]
    sentences = [dict(s, paragraph_index=i) for i, group in enumerate(kept) for s in group]
    text = [' '.join(s['text'] for s in group) for group in kept]
    return dict(paragraphs=text, sentences=sentences, text='\n\n'.join(text), attempts=attempts,
                instructions=instructions, flags=flags)


def repair_sentence(call, sentence, review, context, paragraph, evidence):
    for phrase in ('from the ground up', 'single point of contact', 'fast'):
        if phrase in review['reason'].lower() and phrase in sentence.text.lower():
            pattern = r'\b' + re.escape(phrase) + r'\b'
            replacement = 'point of contact' if phrase == 'single point of contact' else ''
            text = re.sub(pattern, replacement, sentence.text, count=1, flags=re.I)
            text = re.sub(r'\s+([.,;:!?])', r'\1', ' '.join(text.split()))
            if text:
                return sentence.model_copy(update={'text': text})
    ids = {fid for s in paragraph.sentences for fid in s.fact_ids} | set(context['stretch_evidence'])
    for r in context['requirement_map']['requirements']:
        if r['state'] in ('undersold', 'evidenced'):
            ids.update(r['fact_ids'])
    return REVISE.run(call, dict(posting=context['posting'], instructions=context['instructions'],
        paragraph=paragraph.model_dump(), profile_facts=[evidence[i] for i in sorted(ids)
            if i in evidence and i != 'posting'],
        rejected_sentence=dict(text=sentence.text, fact_ids=sentence.fact_ids, reason=review['reason'])))


def has_length_request(instructions):
    return any(instructions.get(k) for k in ('min_words', 'max_words', 'min_characters', 'max_characters'))


def length_limits(instructions):
    return instructions.get('max_words') if has_length_request(instructions) else 380, instructions.get('max_characters')


def length_flags(text, instructions):
    words = len(text.split())
    flags = []
    if words < (instructions.get('min_words') or 0) or len(text) < (instructions.get('min_characters') or 0):
        flags.append('The checked letter falls below the employer’s stated minimum length.')
    if words < 180:
        flags.append(f'Review the short letter ({words} words) and provide input.')
    elif words < 250 and not has_length_request(instructions):
        flags.append(f'The checked letter is shorter than the 250-word target ({words} words).')
    return flags


EVIDENCE_FLAG = 'Review needs candidate evidence for a missing evidence paragraph.'


def evidence_flag(sentences, indices):
    supported = {s['paragraph_index'] for s in sentences if any(c.get('basis') == 'candidate' for c in s['claims'])}
    return [EVIDENCE_FLAG] if len(indices) < 2 or any(i not in supported for i in indices) else []


def _fit_limits(groups, attempts, max_words, max_characters):
    by_position = {(a['paragraph_index'], a['sentence_index'], a['attempt']): a for a in attempts}
    while any(groups):
        text = '\n\n'.join(' '.join(s['text'] for s in group) for group in groups if group)
        if (not max_words or len(text.split()) <= max_words) and (not max_characters or len(text) <= max_characters):
            break
        # Prefer removing a supporting sentence to losing an entire paragraph.
        # Preserve the opening and close on ties between paragraphs.
        index = max((i for i, g in enumerate(groups) if g), key=lambda i: (len(groups[i]), 0 < i < len(groups)-1))
        removed = groups[index].pop()
        key = (index, removed['sentence_index'], removed['attempt'])
        by_position[key]['omitted_reason'] = 'Posting or default length limit.'


def build_cover_letter(store, scope, job, resume, *, call=None, samples=None, include=True, base_id=None):
    posting = posting_context(job)
    source = posting_fact(posting)
    required = any(f['required'] for f in job.get('letter_fields', []))
    if not call:
        flags = ['Provide the required cover letter at review.'] if required else []
        return _finish([], [], {'state': 'omitted' if not include else 'disabled'}, flags)

    try:
        brief = INSTRUCTIONS.run(call, posting)
        bounds = (brief.min_words, brief.min_characters, brief.max_words, brief.max_characters)
        if (any(not q.strip() or q not in source['quote'] for q in brief.quotes)
                or (brief.state != 'optional' or any(bounds)) and not brief.quotes):
            raise IncompleteStructuredResponse('Missing posting instructions')
        limits = {n for quote in brief.quotes for q in quantities(quote) for n in (q.value, q.end)}
        if any(n and n not in limits for n in bounds):
            raise IncompleteStructuredResponse('The extracted limit is missing from its quote.')
    except (IncompleteStructuredResponse, ValidationError):
        return _finish([], [], {}, ['Confirm the employer’s letter instructions before drafting.'])
    instructions = brief.model_dump()
    if brief.state in ('prohibited', 'personal'):
        flags = ['The employer requests a personally written letter.'] if brief.state == 'personal' else []
        return _finish([], [], instructions, flags)
    if required:
        instructions['state'] = 'required'

    if not include:
        flags = ['Provide the required cover letter at review.'] if instructions['state'] == 'required' else []
        return _finish([], [], {**instructions, 'state': 'omitted'}, flags)

    facts = qualification_facts(profile_facts(store, scope), resume.get('withheld_roles', []))
    for field, key in [('max_words', 'letter_word_limit'), ('max_characters', 'letter_character_limit')]:
        limit = posting.get(key)
        if type(limit) is int and limit > 0:
            instructions[field] = min(instructions[field] or limit, limit)
    mapped_ids = {fid for r in resume['requirement_map']['requirements'] for fid in r['fact_ids']}
    cited = {fid for line in resume['lines'] if line['grounded'] for fid in line['fact_ids']}
    eligible = (mapped_ids | cited | set(job.get('stretch_evidence') or ())) & facts.keys()
    posting = {**posting, 'description': requirement_excerpt(posting['description'])}
    context = dict(posting=posting, instructions=instructions, requirement_map=resume['requirement_map'],
                   profile_facts=[facts[i] for i in sorted(eligible)], tailored_resume=[r['text'] for r in resume['lines']
                       if r['grounded'] and r['section'] != 'Contact'], fit_tier=job.get('fit_tier') or 'fit',
                   stretch_evidence=[i for i in (job.get('stretch_evidence') or []) if i in facts],
                   stretch_gaps=job.get('stretch_gaps') or [],
                   voice_samples=voice_context(voice_samples(store, scope) if samples is None else samples))
    if base_id:
        base = store.get(scope, 'writing_material', base_id)
        if not base or base['kind'] != 'cover_letter_base' or base.get('origin') != 'user':
            raise ValueError('Select a candidate-authored cover letter from this profile.')
        context['selected_base'] = base['text']
        instructions['base_revision_id'] = base['revision_id']
    evidence = {**facts, 'posting': posting_fact(posting)}
    checked_cache, repairs = {}, {}
    fallback = None
    attempts = []
    for draft_number in (1, 2):
        try:
            draft = WRITE.run(call, context)
        except (IncompleteStructuredResponse, ValidationError) as exc:
            issue = response_issue(exc)
        else:
            letter = _review_draft(call, draft, context, evidence, checked_cache, repairs)
            attempts.extend(dict(row, draft_attempt=draft_number) for row in letter['attempts'])
            words = len(letter['text'].split())
            short = words < 200 and not (instructions.get('max_words') and instructions['max_words'] < 200)
            char_cap = instructions.get('max_characters')
            impossible = char_cap and char_cap < 399  # Even 200 single-character words need 199 spaces.
            if words and (not short or impossible or draft_number == 2):
                if fallback and len(fallback['text'].split()) > words:
                    letter = fallback
                return {**letter, 'attempts': attempts}
            if words:
                fallback = letter
            issues = list(dict.fromkeys(a['reason'] for a in letter['attempts'] if a['verdict'] != 'supported'))
            issue = f'{words} checked words survived. Aim for 200–250 grounded words. ' + ' '.join(issues)
        context = {**context, 'previous_response_error': issue, 'retry_instruction':
                   'Write a complete new letter using native arrays. Use short sentences with direct citations '
                   'and observe the employer’s length limits.'}
    if fallback:
        return {**fallback, 'attempts': attempts}
    return _finish([], attempts, instructions, [f'Letter incomplete after two drafts ({issue}).'])


def _review_draft(call, draft, context, evidence, checked_cache, repairs):
    instructions = context['instructions']
    attempts, groups, flags = [], [[] for _ in draft.paragraphs], []
    positions, pending = {}, {}
    for pi, paragraph in enumerate(draft.paragraphs):
        sentences = (row.model_copy(update={'text': text}) for row in paragraph.sentences for text in sentence_texts(row.text))
        for si, sentence in enumerate(sentences):
            i = len(positions)
            positions[i] = (pi, si)
            pending[i] = sentence
    for attempt in (1, 2):
        keys = {i: (s.text, tuple(sorted(set(s.fact_ids)))) for i, s in pending.items()}
        missing = {key: i for i, key in keys.items() if key not in checked_cache}
        units = {i: dict(line=pending[i].text, cited_ids=pending[i].fact_ids, allowed_ids=evidence)
                 for i in missing.values()}
        for i, checked in check_cover_units(call, units, evidence).items():
            checked_cache[keys[i]] = checked
        rejected = {}
        for i, sentence in pending.items():
            pi, si = positions[i]
            checked = checked_cache[keys[i]]
            row = dict(checked, paragraph_index=pi, sentence_index=si, attempt=attempt)
            attempts.append(row)
            if checked['verdict'] == 'supported':
                groups[pi].append(dict(row, grounded=True, flags=[]))
            elif attempt == 1:
                key = keys[i]
                if key not in repairs:
                    try:
                        repairs[key] = repair_sentence(call, sentence, checked, context, draft.paragraphs[pi], evidence)
                    except (ValidationError, IncompleteStructuredResponse):
                        repairs[key] = None
                if repairs[key]:
                    rejected[i] = repairs[key]
                else:
                    attempts.append(dict(row, attempt=2, verdict='incomplete', reason='Incomplete sentence repair.'))
        pending = rejected
    for group in groups:
        group.sort(key=lambda s: s['sentence_index'])
    _fit_limits(groups, attempts, *length_limits(instructions))
    if not groups[0] or not groups[-1] or draft.paragraphs[0].purpose != 'opening' or draft.paragraphs[-1].purpose != 'closing':
        flags.append('Review the letter’s opening and close.')
    letter = _finish(groups, attempts, instructions, flags)
    # A missing paragraph keeps its slot in the evidence check after survivors are re-indexed.
    surviving_indices = [pi for pi, group in enumerate(groups) if group]
    positions = {pi: i for i, pi in enumerate(surviving_indices)}
    letter['evidence_paragraphs'] = [positions.get(pi) for pi, p in enumerate(draft.paragraphs) if p.purpose == 'evidence']
    flags.extend(evidence_flag(letter['sentences'], letter['evidence_paragraphs']))
    flags.extend(length_flags(letter['text'], instructions))
    return letter
