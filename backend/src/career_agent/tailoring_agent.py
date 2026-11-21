"""Map requirements, propose anchored edits, then check and (once) repair rejected lines."""
from collections import Counter, defaultdict
import re
from typing import Literal

from pydantic import Field, ValidationError

from .claim_checker import HAIKU, Step, check_document, response_issue
from .models import StrictModel
from .postings import requirement_excerpt
from .packet_revision import Index, revise_wording
from .profile_model_import import source_span
from .rubrics.deterministic import literal, must_phrases
from .tailoring_keywords import extract_keywords, keyword_hits
from .writing_structured import IncompleteStructuredResponse

STATES = ('evidenced', 'undersold', 'lacks', 'unknown')


class Requirement(StrictModel):
    quote: str = Field(min_length=1, pattern=r'\S')
    priority: Literal['required', 'preferred']
    state: Literal['evidenced', 'undersold', 'lacks', 'unknown']
    fact_ids: list[str]
    base_indices: list[Index]
    reason: str = Field(min_length=1)


class RequirementMap(StrictModel):
    requirements: list[Requirement]


class ResumeEdit(StrictModel):
    source_fact_id: str = Field(description="Copy the target line’s source_fact_id before reordering.")
    old_index: Index
    after: str = Field(min_length=1, max_length=1300)
    fact_ids: list[str]


class RoleOrder(StrictModel):
    role: str
    indices: list[Index]


class ResumeProposal(StrictModel):
    edits: list[ResumeEdit]
    ordering: list[RoleOrder]


MAP = Step('map_requirements', RequirementMap,
    'Extract each distinct explicit hiring requirement, retaining alternatives. Quote exact posting text. '
    'Distinguish required from preferred. Compare only the supplied base lines and active profile facts. '
    'Evidenced: already visible in the base (cite its indices and their fact IDs). Undersold: facts verify it but the '
    'base omits or obscures it (cite IDs and any related base indices). Lacks requires positive evidence of '
    'absence or contradiction; otherwise use unknown. Explain each judgment briefly.',
    HAIKU, 4000)
WRITE = Step('propose_resume_edits', ResumeProposal,
    'Tailor the base resume to the posting. Improve clarity, proofread, and put the strongest supported example '
    'first within each role. For a stretch role, surface the verified undersold requirements early. Prioritize '
    'bullets with the strongest overlap and use stretch_evidence to identify finder-highlighted supporting facts. '
    'Finder hints never authorize strengthening. Return the complete permutation of editable bullet indices per role; preserve ties. '
    'Rewrite the bullets that best demonstrate the core requirements. Lead with the relevant work and trim '
    'incidental detail from long bullets. Keep the original wording of lines supporting required qualifications '
    'intact. You may append a grounded clarification. Preserve each complete original Skills entry, including '
    'its qualifiers. Append an employer term to the relevant skill when the allowed observations support it. '
    'Return only changed lines, each anchored to its original old_index AND source_fact_id before ordering, with all '
    'and only the fact IDs used. Preserve '
    'the target bullet’s main work, ownership verbs, duration, scope and every quantity. Do not replace it with a sibling accomplishment. Only undersold requirements authorize '
    'adding or strengthening a qualification, and only using the allowed IDs for that line. Summary/skills can '
    'summarize evidence across roles without transferring it. Do not introduce lines or change history. '
    'On revision, replace unsupported clauses with the closest evidenced wording. Address each rejected index '
    'once when a truthful edit is possible. For example, if only testing is supported, drop configuration.',
    None, 4000, 'structured_writing')


def fact_role(fact):
    """Use role links assigned at import/interview, including role-scoped STAR stories."""
    key = fact['key']
    if key.startswith(('experience.', 'stories.')):
        return 'experience.' + key.split('.', 2)[1]
    value = fact['value']
    if key.startswith('skill_evidence.') and isinstance(value, dict) and len(value.get('roles', [])) == 1:
        return value['roles'][0]
    return None


def evidence_words(text):
    # Allow reordering and additions while retaining named work, qualifiers,
    # negations and quantities on a line already supporting a required criterion.
    return Counter(w for w in re.findall(r'[\w+#]+(?:[.-][\w+#]+)*', text.casefold())
                   if w not in ('a', 'an', 'the'))


def requirement_map(call, posting, lines, facts):
    mapped = dict(status='disabled', requirements=[], counts=dict.fromkeys(STATES, 0))
    flags = []
    if not call:
        return mapped, flags
    context = dict(posting=posting, base_lines=lines, profile_facts=list(facts.values()))
    try:
        context['posting'] = [requirement_excerpt(part) for part in posting]
        items = MAP.run(call, context).requirements
    except (ValidationError, IncompleteStructuredResponse):
        mapped['status'] = 'incomplete'
        return mapped, ['The requirement map could not be verified.']
    mapped['status'] = 'complete'
    by_index = {line['old_index']: line for line in lines}
    for item in items:
        row = item.model_dump()
        span = next((span for part in posting if (span := source_span(part, item.quote))), None)
        if not span or any(r['quote'] == span for r in mapped['requirements']):
            flags.append('A duplicate or untraceable posting quote was excluded.')
            mapped['status'] = 'incomplete'
            continue
        row['quote'] = span
        if (not set(item.fact_ids) <= facts.keys() or not set(item.base_indices) <= by_index.keys()
                or (item.state != 'unknown' and not item.fact_ids)
                or (item.state == 'evidenced' and not any(
                    set(item.fact_ids).intersection(by_index[i]['fact_ids']) for i in item.base_indices))):
            row.update(state='unknown', fact_ids=[], base_indices=[], reason='Evidence references could not be verified.')
        mapped['requirements'].append(row)
        mapped['counts'][row['state']] += 1
    return mapped, flags


def run_agent(call, job, base, specs, facts):
    lines = []
    roles = defaultdict(list)
    posting = []
    for key in ('title', 'description', 'requirements'):
        value = job.get(key) or []
        posting.extend([value] if isinstance(value, str) else value)
    for i, (spec, line) in enumerate(zip(specs, base)):
        if not line['grounded'] or spec.section == 'Contact':
            continue
        editable = spec.bullet or (spec.section in ('Summary', 'Skills') and spec.parts[0]['key'] != 'profile.headline')
        lines.append(dict(old_index=i, text=line['text'], section=spec.section, role=spec.group,
                          fact_ids=line['fact_ids'], editable=editable))
        if spec.bullet:
            roles[spec.group].append(i)
    for line in lines:
        if line['editable']:
            line['source_fact_id'] = line['fact_ids'][0]
    mapped, flags = requirement_map(call, posting, lines, facts)
    changes, attempts, positions = {}, defaultdict(list), {}
    if not call or (mapped['status'] == 'incomplete' and not mapped['requirements']):
        return mapped, changes, attempts, positions, flags

    attribution = defaultdict(set)
    for line in lines:
        if line['role'] and line['section'] == 'Experience' and not line['editable']:
            attribution[line['role']].update(line['fact_ids'])
    allowed = {}
    undersold = [r for r in mapped['requirements'] if r['state'] == 'undersold']
    sibling_ids = {fid for line in lines if line['role'] and line['editable'] for fid in line['fact_ids']}
    for line in lines:
        if not line['editable']:
            continue
        extra = {fid for r in undersold for fid in r['fact_ids']
                 if (not r['base_indices'] or line['old_index'] in r['base_indices'] or not line['role'])
                 and (not line['role'] or (fact_role(facts[fid]) == line['role'] and fid not in sibling_ids))}
        allowed[line['old_index']] = set(line['fact_ids']) | extra | attribution[line['role']]
        line['allowed_fact_ids'] = sorted(allowed[line['old_index']])
    if not allowed:
        return mapped, changes, attempts, positions, flags

    relevant = set.union(*allowed.values()) | {fid for r in mapped['requirements'] for fid in r['fact_ids']}
    context = dict(posting=[job.get('title', ''), *[r['quote'] for r in mapped['requirements']]],
                   requirements=mapped['requirements'], base_lines=lines, facts=[facts[i] for i in sorted(relevant)])
    tier = job.get('fit_tier') or 'fit'
    context['fit_tier'] = tier
    if tier == 'stretch':
        undersold_ids = {fid for r in undersold for fid in r['fact_ids']}
        stretch_ids = undersold_ids.intersection(job.get('stretch_evidence') or [])
        context['stretch_evidence'] = sorted(stretch_ids)
    pending = set(allowed)
    previous_checks = {}
    required = [r for r in mapped['requirements'] if r['priority'] == 'required'
                and r['state'] in ('evidenced', 'undersold')]
    protected = {i for r in required for i in r['base_indices']}
    supporting_ids = {fid for r in required for fid in r['fact_ids']}
    protected.update(l['old_index'] for l in lines if supporting_ids.intersection(l['fact_ids']))
    terms = extract_keywords(job)
    phrases = must_phrases([dict(id=f'must.{n}', title=r['quote'], posting_quote=r['quote'])
                            for n, r in enumerate(required)])
    for attempt in (1, 2):
        try:
            proposal = WRITE.run(call, context, retry_invalid=attempt == 1)
        except (ValidationError, IncompleteStructuredResponse) as exc:
            flags.append(f'Invalid resume proposal ({response_issue(exc)}). Original wording retained for pending edits.')
            break
        if attempt == 1:
            order_counts = Counter(o.role for o in proposal.ordering)
            for order in proposal.ordering:
                slots = roles.get(order.role)
                if slots and order_counts[order.role] == 1 and sorted(order.indices) == slots:
                    positions.update(zip(slots, order.indices))
                else:
                    flags.append('An invalid within-role ordering was ignored.')
        counts = Counter(e.old_index for e in proposal.edits)
        retry, units, checked_edits = set(), {}, {}
        for edit in proposal.edits:
            i = edit.old_index
            if i not in pending:
                reason = f'Edit to immutable, unknown or unrequested line {i} was ignored.'
                flags.append(reason)
                if attempt == 1 and i < len(base) and edit.after != base[i]['text']:
                    attempts[i].append({**edit.model_dump(), 'attempt': attempt, 'claims': [],
                                        'verdict': 'unsupported', 'reason': reason})
                continue
            if counts[i] > 1:
                checked = dict(verdict='unsupported', claims=[], reason='Multiple edits targeted this line.')
            elif edit.source_fact_id != base[i]['fact_ids'][0]:
                checked = dict(verdict='unsupported', claims=[], reason='Source fact does not match the target index.')
            elif edit.after == base[i]['text']:
                continue
            elif ((specs[i].section == 'Skills' and not literal(base[i]['text']).search(edit.after))
                  or (i in protected and not evidence_words(base[i]['text']) <= evidence_words(edit.after))
                  or any(p.search(base[i]['text']) and not p.search(edit.after) for _, p in phrases)
                  or set(keyword_hits(base[i]['text'], terms)) - set(keyword_hits(edit.after, terms))):
                checked = dict(verdict='reverted', claims=[],
                               reason='Keep the original skill or mapped requirement evidence intact.')
            else:
                additions = [dict(quote=r['quote'], fact_ids=sorted(set(r['fact_ids']) & set(edit.fact_ids)))
                             for r in undersold if set(r['fact_ids']).intersection(edit.fact_ids)]
                policy = dict(original=base[i]['text'], role=specs[i].group, authorized_additions=additions)
                key = (i, edit.after, tuple(sorted(edit.fact_ids)))
                if key in previous_checks:
                    checked_edits[i] = previous_checks[key]
                    continue
                units[i] = dict(line=edit.after, cited_ids=edit.fact_ids, allowed_ids=allowed[i], edit_policy=policy)
                continue
            checked_edits[i] = checked
        for i, checked in check_document(call, units, facts).items():
            key = (i, units[i]['line'], tuple(sorted(units[i]['cited_ids'])))
            previous_checks[key] = checked_edits[i] = checked
        for edit in proposal.edits:
            i = edit.old_index
            if i not in checked_edits:
                continue
            checked = checked_edits.pop(i)
            attempts[i].append({**edit.model_dump(), 'attempt': attempt, **checked})
            if checked['verdict'] == 'supported':
                changes[i] = {**base[i], 'text': edit.after, 'claims': checked['claims'],
                              'fact_ids': sorted({fid for c in checked['claims'] for fid in c['fact_ids']}),
                              'verdict': 'supported'}
            else:
                retry.add(i)
        if not retry:
            break
        pending = retry
        eligible = set.union(*(allowed[i] for i in retry))
        context = {**context, 'base_lines': [l for l in lines if l['old_index'] in retry],
                   'facts': [facts[fid] for fid in sorted(eligible)],
                   'rejected_edits': [{k: attempts[i][-1][k] for k in ('old_index', 'after', 'reason')}
                                      for i in sorted(retry)]}
    if tier == 'stretch':
        # Rank the retained wording. A reverted claim cannot promote its bullet.
        def overlap(i):
            ids = set(changes.get(i, base[i])['fact_ids'])
            matches = [ids.intersection(r['fact_ids']) for r in undersold]
            return sum(bool(m) for m in matches), sum(bool(m & stretch_ids) for m in matches)

        for slots in roles.values():
            ordered = [positions.get(i, i) for i in slots]
            positions.update(zip(slots, sorted(ordered, key=overlap, reverse=True)))
    return mapped, changes, attempts, positions, flags


def _feedback_policy(resume, line, change, facts):
    """Bind a displayed line to its original role even after a wording change or reorder."""
    original = resume['base_lines'][change['old_index']] if change['old_index'] is not None else line
    ids = set(original['fact_ids']) | set(line['fact_ids'])
    anchors = [facts[fid] for fid in original['fact_ids'] if fid in facts]
    role = next((fact_role(f) for f in anchors if fact_role(f)), None)
    qualification = (any('.bullet.' in f['key'] for f in anchors) or
                     any(f['key'] == 'profile.summary' or f['key'].startswith('skills.') for f in anchors))
    additions = []
    if qualification:
        sibling_ids = {fid for other in resume['base_lines'] if other is not original for fid in other['fact_ids']}
        for row in (resume.get('requirement_map') or {}).get('requirements', []):
            eligible = [fid for fid in row['fact_ids'] if fid in facts and
                        (role is None or (fact_role(facts[fid]) == role and fid not in sibling_ids
                         and (not row.get('base_indices') or change['old_index'] in row['base_indices'])))]
            if row['state'] == 'undersold' and eligible:
                additions.append(dict(quote=row['quote'], fact_ids=eligible))
                ids.update(eligible)
        if role:
            ids.update(fid for fid, f in facts.items() if f['key'] in (role + '.title', role + '.company'))
    return ids & facts.keys(), dict(original=line['text'], role=role, authorized_additions=additions)


def revise_resume(call, packet, request, facts, cost):
    resume = packet['resume']
    changes = {d['new_index']: d for d in resume['diff']}
    indices = range(len(resume['lines'])) if request.scope == 'document' else [request.target.index]
    allowed, policies = {}, {}
    for i in indices:
        allowed[i], policies[i] = _feedback_policy(resume, resume['lines'][i], changes[i], facts)
    return revise_wording(call, packet, request, facts, cost, allowed, policies=policies)
