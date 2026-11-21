"""Apply owner feedback to stable sentence positions in a checked cover letter."""
from .cover_letter import EVIDENCE_FLAG, evidence_flag, length_flags, length_limits, posting_context, posting_evidence, voice_context
from .packet_revision import revise_wording
from .tailoring import qualification_facts


def _paragraphs(cover, changes):
    groups = [[] for _ in cover['paragraphs']]
    for i, row in enumerate(cover['sentences']):
        groups[row['paragraph_index']].append(changes.get(i, row['text']))
    return [' '.join(group) for group in groups]


def limit_reason(text, instructions):
    max_words, max_characters = length_limits(instructions)
    if max_words and len(text.split()) > max_words:
        return f'The revised letter exceeds its {max_words}-word limit.'
    if max_characters and len(text) > max_characters:
        return f'The revised letter exceeds its {max_characters}-character limit.'
    return ''


def revise_cover(call, packet, request, facts, cost, *, samples=()):
    cover = packet['cover_letter']
    job = packet['job']
    observations = qualification_facts(facts.values(), packet['resume'].get('withheld_roles', []))
    # Older packet versions only bundled the posting when the initial writer cited it.
    source = packet['evidence'].get('posting') or posting_evidence(dict(job, id=packet['job_id']))
    observations['posting'] = dict(id='posting', key=source['key'], value=source['value'], quote=source['quote'])
    indices = range(len(cover['sentences'])) if request.scope == 'document' else [request.target.index]
    instructions = cover.get('instructions', {})
    context = dict(paragraphs=cover['paragraphs'], instructions=instructions, posting=posting_context(job),
                   voice_samples=voice_context(samples), fit_tier=job.get('fit_tier') or 'fit',
                   stretch_evidence=[fid for fid in job.get('stretch_evidence') or [] if fid in observations])
    edits = revise_wording(call, packet, request, observations, cost, dict.fromkeys(indices, observations.keys()),
                           cover_context=context)
    if all(e['verdict'] == 'accepted' for e in edits):
        paragraphs = _paragraphs(cover, {e['index']: e['after'] for e in edits})
        reason = limit_reason('\n\n'.join(paragraphs), instructions)
        if reason:
            for e in edits:
                e.update(verdict='unsupported', reason=reason, after=e['before'])
    return edits


def refresh_paragraphs(cover):
    instructions = cover.get('instructions', {})
    old_flags = length_flags(cover['text'], instructions)
    cover['paragraphs'] = _paragraphs(cover, {})
    cover['text'] = '\n\n'.join(cover['paragraphs'])
    if reason := limit_reason(cover['text'], instructions):
        raise ValueError(reason)
    flags = [f for f in cover['flags'] if f not in old_flags]
    if 'evidence_paragraphs' in cover:
        flags = [f for f in flags if f != EVIDENCE_FLAG]
        flags.extend(evidence_flag(cover['sentences'], cover['evidence_paragraphs']))
    cover['flags'] = flags + length_flags(cover['text'], instructions)
