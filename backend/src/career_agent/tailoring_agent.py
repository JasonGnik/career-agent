"""Map requirements, propose anchored edits, then check and (once) repair rejected lines."""
from collections import Counter, defaultdict
from typing import Literal

from pydantic import Field, ValidationError

from .claim_checker import HAIKU, Step, check_document, check_line, response_issue, sentence_texts
from .interview_gaps import affirmed_term
from .models import StrictModel
from .postings import requirement_excerpt
from .packet_revision import Index, revise_wording
from .rubrics.deterministic import literal, must_phrases
from .tailoring_keywords import extract_keywords, keyword_hits, mentions, same_skill
from .writing_structured import IncompleteStructuredResponse

STATES = ('evidenced', 'undersold', 'lacks', 'unknown')


class BaseEvidence(StrictModel):
    old_index: Index
    phrase: str = Field(min_length=1, description='Exact phrase in this base line that supplies evidence.')
    posting_term: str = Field(min_length=1, description='Corresponding term copied from the requirement quote.')


class Requirement(StrictModel):
    quote: str = Field(min_length=1, pattern=r'\S')
    priority: Literal['required', 'preferred']
    state: Literal['evidenced', 'undersold', 'lacks', 'unknown']
    fact_ids: list[str]
    base_evidence: list[BaseEvidence]
    reason: str = Field(min_length=1)


class RequirementMap(StrictModel):
    requirements: list[Requirement]


class ResumeEdit(StrictModel):
    source_fact_id: str = Field(description="Copy the target line’s source_fact_id before reordering.")
    old_index: Index
    requirement_id: str = Field(min_length=1)
    posting_term: str = Field(min_length=1, description='Exact term from the targeted requirement used in after.')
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
    'Evidenced means visible in the base. Undersold means facts verify it but the base omits or obscures it. '
    'Cite supporting fact IDs. For each distinct piece of visible evidence, pair its shortest meaningful base '
    'phrase with the term it supports in this requirement. Copy both verbatim and give the original line index. '
    'Keep distinct activities, skills and qualifiers separate. Use an empty list for absent evidence. '
    'List requirements in posting order. Lacks requires positive evidence of absence or contradiction. '
    'Otherwise use unknown. Explain briefly.',
    HAIKU, 6000)
WRITE = Step('propose_resume_edits', ResumeProposal,
    'Consider every evidenced or undersold requirement, required ones first. Find the bullet whose cited fact '
    'already describes the same activity. When its wording hides the match, make the smallest substitution that '
    'names it clearly in the employer’s exact words. Preserve every other mapped qualification. Return at most one '
    'edit per original bullet, with old_index, source_fact_id, requirement_id, exact posting_term, after, and the '
    'allowed fact IDs that entail it. Omit a proposal when no truthful improvement is available. Keep every number, '
    'unit, ownership verb, scope and duration. Restate only cited work in this role. Never add a mechanism, outcome, '
    'causal link, audience, frequency, tool or new activity. A general skill cannot establish where it was used. '
    'Examples: (1) “Built dashboards for department heads” + “stakeholder reporting” → “Built stakeholder reporting '
    'dashboards for department heads”. Adding “increasing adoption” invents an outcome. '
    '(2) “Collected readings from the oven sensor” + “sensor data” → “Collected sensor data from the oven”. Adding “via an API” '
    'invents a mechanism. (3) “Recorded inspector feedback” + “feedback collection” does not establish interviewing '
    'inspectors or writing a playbook. (4) The skill “Postgres” can take the posted name “PostgreSQL”. “Analytics” '
    'cannot become “Analytics (sales forecasting)”. Rename a whole skill only to an equivalent name. '
    'Keep existing exact matches, including Power BI. Put must-have evidence first within each role. '
    'For an editable Summary, propose one or two short sentences highlighting a supported posting term. '
    'Cite the facts for each qualification. Retain the existing title and never attribute a general skill to a role. '
    'Return complete within-role permutations for any order changes. Preserve ties. '
    'On revision, address only rejected indices, once each, when a supported substitution is possible.',
    None, 4000, 'structured_writing')


def fact_role(fact):
    """Use role links assigned at import/interview, including role-scoped STAR stories."""
    key = fact['key']
    if key.startswith(('experience.', 'stories.')):
        return 'experience.' + key.split('.', 2)[1]
    value = fact['value']
    if key.startswith(('skill_evidence.', 'fact_gap.')) and isinstance(value, dict) and len(value.get('roles', [])) == 1:
        return value['roles'][0]
    return None


def verbatim_span(text, phrase):
    """Match whole terms, preserving source spelling while accepting wrapped posting text."""
    words = phrase.split()
    if words:
        return next((m[0] for m in literal(phrase).finditer(text) if m[0].split() == words), None)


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
        span = next((span for part in posting if (span := verbatim_span(part, item.quote))), None)
        if not span or any(r['quote'] == span for r in mapped['requirements']):
            flags.append('A duplicate or untraceable posting quote was excluded.')
            mapped['status'] = 'incomplete'
            continue
        anchors = [e for e in item.base_evidence if e.old_index in by_index
                   and verbatim_span(by_index[e.old_index]['text'], e.phrase) and verbatim_span(span, e.posting_term)
                   and (item.state != 'evidenced' or set(item.fact_ids).intersection(by_index[e.old_index]['fact_ids']))]
        if len(anchors) != len(item.base_evidence):
            flags.append('An unverified base evidence phrase or posting term was excluded.')
            mapped['status'] = 'incomplete'
        row.update(quote=span, base_evidence=[e.model_dump() for e in anchors],
                   base_indices=list(dict.fromkeys(e.old_index for e in anchors)))
        if (not set(item.fact_ids) <= facts.keys()
                or (item.state != 'unknown' and not item.fact_ids)
                or (not anchors and (item.state == 'evidenced' or item.base_evidence))):
            row.update(state='unknown', fact_ids=[], base_evidence=[], base_indices=[],
                       reason='Evidence references could not be verified.')
        mapped['requirements'].append(row)
        mapped['counts'][row['state']] += 1
    full_posting = '\n'.join(posting)
    mapped['requirements'].sort(key=lambda r: full_posting.index(r['quote']))
    for n, row in enumerate(mapped['requirements'], 1):
        row['id'] = f'req.{n}'
    return mapped, flags


def retained_evidence(line, requirements, keywords):
    """Each pair is an independent obligation: keep the source phrase or its mapped term."""
    pairs = set()
    for req in requirements:
        anchors = {(' '.join(e['phrase'].split()), ' '.join(e['posting_term'].split())) for e in req['base_evidence']
                   if e['old_index'] == line['old_index']}
        pairs.update(anchors)
        # Preserve independent literal qualifications even if the mapper grouped them.
        quote = req['quote']
        words = keyword_hits(line['text'], extract_keywords({'requirements': [quote]}))
        patterns = must_phrases([dict(id='must.1', title=quote, posting_quote=quote)])
        words.extend(m[0] for _, pattern in patterns if (m := pattern.search(line['text'])) and mentions(line['text'], m[0]))
        paired = {phrase.casefold() for phrase, _ in anchors}
        pairs.update((w, w) for w in words if w.casefold() not in paired)
    # Other literal posting terms survive unless a mapped phrase they belong to supplies an alternative.
    sources = [source for source, _ in pairs]
    pairs.update((w, w) for w in keyword_hits(line['text'], keywords)
                 if not any(mentions(source, w) for source in sources))
    return sorted(pairs)


def edit_issue(edit, original, requirement, allowed, evidence):
    if (not requirement or not (allowed & set(edit.fact_ids) & set(requirement['fact_ids']))
            or (requirement['base_indices'] and edit.old_index not in requirement['base_indices']
                and not set(original['fact_ids']).intersection(requirement['fact_ids']))):
        return 'Cite a mapped evidenced or undersold requirement and its supporting fact for this line.'
    term = ' '.join(edit.posting_term.split())
    if (not verbatim_span(requirement['quote'], edit.posting_term) or not extract_keywords({'requirements': [term]})
            or not mentions(edit.after, term)):
        return 'Copy the exact term from the targeted requirement and use it in the proposed line.'
    if original['section'] == 'Skills' and (
            edit.after != term or not same_skill(original['text'], term)
            or not set(edit.fact_ids) <= set(original['fact_ids'])):
        return 'Use an equivalent whole skill name supported by this skill entry.'
    for phrase, posted in evidence:
        if not (mentions(edit.after, phrase) or mentions(edit.after, posted)):
            return f'Preserve the mapped evidence “{phrase}” or its posting term “{posted}”.'
    return ''


def summary_issue(edit, original, keywords, facts):
    """Keep new qualification vocabulary traceable even when a tool is absent from the posting."""
    if len(edit.after) > 300 or len(list(sentence_texts(edit.after))) > 2:
        return 'Keep the summary to one or two short sentences.'
    sources = [facts[fid]['value'] for fid in edit.fact_ids if fid in facts]
    texts = [v if isinstance(v, str) else v.get('description', '') for v in sources if isinstance(v, (str, dict))]
    texts.extend(affirmed_term(v) for v in sources if isinstance(v, dict))
    vocabulary = set(keywords) | extract_keywords({'requirements': [edit.after]}).keys()
    for term in keyword_hits(edit.after, sorted(vocabulary - {'use', 'uses', 'used'})):
        if not mentions(original, term) and not any(mentions(text, term) for text in texts):
            return f'The cited facts do not support the summary term “{term}”.'
    return ''


def _summary_slot(base):
    # The body follows the headline when both exist in the displayed resume.
    return next((i for i in reversed(range(len(base))) if base[i]['section'] == 'Summary' and base[i]['grounded']), None)


def fallback_summary(call, job, base, mapped, facts, changes, attempts):
    """Append only whole displayed skills to a grounded, short summary, then check the new line."""
    i = _summary_slot(base)
    if not call or i is None or i in changes or (mapped['status'] == 'incomplete' and not mapped['requirements']):
        return
    original = base[i]['text']
    if len(list(sentence_texts(original))) != 1:
        return
    skills = {line['text']: line for line in base if line['grounded'] and line['section'] == 'Skills'}
    weights = extract_keywords(job, named_terms=skills)
    # Mapped states take precedence over literal overlap in a mixed or negative clause.
    ranked = {name: 1 for name, weight in weights.items() if weight == 4}
    for name in skills:
        rows = [r for r in mapped['requirements'] if mentions(r['quote'], name)]
        if rows:
            ranked[name] = max((2 if r['priority'] == 'required' else 1 for r in rows
                                if r['state'] in ('evidenced', 'undersold')), default=0)
    names = [name for name in sorted(ranked, key=ranked.get, reverse=True)
             if ranked[name] and not mentions(original, name)][:2]
    if not names:
        return
    after = original.rstrip('.!?') + '. Skills include ' + ' and '.join(names) + '.'
    if len(after) > 300 or any(a['after'] == after for a in attempts[i]):
        return
    ids = sorted({fid for line in [base[i], *(skills[name] for name in names)] for fid in line['fact_ids']})
    checked = check_line(call, after, ids, facts, ids)
    attempts[i].append(dict(old_index=i, source_fact_id=base[i]['fact_ids'][0], source='displayed_skills',
                            after=after, fact_ids=ids, attempt=len(attempts[i]) + 1, **checked))
    if checked['verdict'] == 'supported':
        changes[i] = {**base[i], 'text': after, 'fact_ids': ids, 'claims': checked['claims'], 'verdict': 'supported'}


def run_agent(call, job, base, specs, facts):
    lines = []
    roles = defaultdict(list)
    posting = []
    for key in ('title', 'description', 'requirements'):
        value = job.get(key) or []
        posting.extend([value] if isinstance(value, str) else value)
    summary_slot = _summary_slot(base)
    for i, (spec, line) in enumerate(zip(specs, base)):
        if not line['grounded'] or spec.section == 'Contact':
            continue
        editable = spec.bullet or spec.section == 'Skills' or i == summary_slot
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
        if line['section'] == 'Summary':
            allowed[line['old_index']].update(fid for r in mapped['requirements'] if r['state'] in ('undersold', 'evidenced')
                                              for fid in r['fact_ids'])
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
        context['stretch_evidence'] = sorted(undersold_ids.intersection(job.get('stretch_evidence') or []))
    pending = set(allowed)
    previous_checks = {}
    supported = {r['id']: r for r in mapped['requirements'] if r['state'] in ('evidenced', 'undersold')}
    keywords = extract_keywords(job)
    evidence = {l['old_index']: retained_evidence(l, supported.values(), keywords) for l in lines if l['editable']}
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
            elif reason := edit_issue(edit, base[i], supported.get(edit.requirement_id), allowed[i], evidence[i]):
                checked = dict(verdict='unsupported', claims=[], reason=reason)
            elif base[i]['section'] == 'Summary' and (reason := summary_issue(edit, base[i]['text'], keywords, facts)):
                checked = dict(verdict='unsupported', claims=[], reason=reason)
            else:
                target = supported[edit.requirement_id]
                additions = ([dict(quote=target['quote'], fact_ids=sorted(set(target['fact_ids']) & set(edit.fact_ids)))]
                             if target['state'] == 'undersold' else [])
                policy = dict(original=base[i]['text'], role=specs[i].group, authorized_additions=additions)
                key = (i, edit.requirement_id, edit.after, tuple(sorted(edit.fact_ids)))
                if key in previous_checks:
                    checked_edits[i] = previous_checks[key]
                    continue
                units[i] = dict(line=edit.after, cited_ids=edit.fact_ids, allowed_ids=allowed[i], edit_policy=policy)
                continue
            checked_edits[i] = checked
        checked_edits.update(check_document(call, units, facts))
        for edit in proposal.edits:
            i = edit.old_index
            if i not in checked_edits:
                continue
            checked = checked_edits.pop(i)
            if i in units:
                previous_checks[i, edit.requirement_id, edit.after, tuple(sorted(edit.fact_ids))] = checked
            cited = {fid for c in checked['claims'] for fid in c['fact_ids']}
            if checked['verdict'] == 'supported' and not cited.intersection(supported[edit.requirement_id]['fact_ids']):
                checked = {**checked, 'verdict': 'unsupported', 'reason': 'Checked claims did not cite the mapped evidence.'}
            attempts[i].append({**edit.model_dump(), 'attempt': attempt, **checked})
            if checked['verdict'] == 'supported':
                changes[i] = {**base[i], 'text': edit.after, 'claims': checked['claims'],
                              'fact_ids': sorted(cited),
                              'verdict': 'supported', 'requirement_id': edit.requirement_id, 'posting_term': edit.posting_term}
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
