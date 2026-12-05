"""Reorder resume evidence for one job, keeping each bullet with its original role."""

from collections import defaultdict
from dataclasses import dataclass

from .interview_gaps import experience_texts
from .profile_facts import comparable_value, resume_fact_snapshot, truthfulness_lookup
from .profile_projection import usable
from .rubrics.deterministic import measurements
from .tailoring_agent import fact_role, fallback_summary, run_agent
from .tailoring_keywords import extract_keywords, keyword_hits, mentions, same_skill
from .tailoring_render import resume_text


@dataclass
class Entry:
    section: str
    parts: list[dict]
    separator: str = ''
    group: str = ''
    bullet: bool = False

    @property
    def text(self):
        return self.separator.join(f['value'] for f in self.parts)


def _entries(rows):
    """Recover roles as units. Global keyword sorting could move a bullet to the wrong employer."""
    by_key = {}
    for row in rows:
        key = row['key']
        if isinstance(row['value'], str) and (key not in by_key or usable(row) or not usable(by_key[key])):
            by_key[key] = row
    entries = []

    def add(section, keys, separator='', group='', bullet=False):
        parts = [by_key[k] for k in keys if k in by_key]
        if parts:
            entries.append(Entry(section, parts, separator, group, bullet))

    add('Contact', ['identity.first_name', 'identity.last_name'], ' ')
    add('Contact', ['identity.email', 'identity.phone'], ' | ')
    for field in ('location', 'website', 'portfolio_url', 'github_url', 'linkedin_url'):
        add('Contact', ['identity.' + field])
    add('Summary', ['profile.headline'])
    add('Summary', ['profile.summary'])

    def groups(prefix):
        grouped = defaultdict(list)
        for key in by_key:
            if key.startswith(prefix + '.'):
                group, _, attribute = key[len(prefix) + 1:].partition('.')
                grouped[prefix + '.' + group].append(attribute)
        return grouped

    for role, fields in groups('experience').items():
        add('Experience', [role + '.title', role + '.company'], ' at ', role)
        add('Experience', [role + '.start', role + '.end'], ' – ', role)
        add('Experience', [role + '.location'], group=role)
        for field in fields:
            if field.startswith('bullet.'):
                add('Experience', [role + '.' + field], group=role, bullet=True)
    for key in by_key:
        if key.startswith('skills.'):
            add('Skills', [key])
    for school in groups('education'):
        for field in ('school', 'degree', 'dates'):
            add('Education', [school + '.' + field], group=school)
    for section in ('Certifications', 'Languages'):
        for key in by_key:
            if key.startswith(section.lower() + '.'):
                add(section, [key])
    return entries


def _read_entry(entry, evidence):
    claims, ids, flags = [], [], []
    for fact in entry.parts:
        # A correction can be a more specific version of the old wording. Only
        # an active observation of the selected value can establish the base.
        key = fact['key']
        selected = comparable_value(key, fact['value'])
        rows = [row for row in evidence(key) if comparable_value(key, row['value']) == selected]
        observed = [row['id'] for row in rows]
        ids.extend(observed)
        claims.append(dict(text=fact['value'], kind='source', fact_ids=observed, grounded=bool(observed)))
        if not observed:
            flags.append('A base resume fact has been removed, corrected, or has conflicting evidence.')
    return dict(text=entry.text, section=entry.section, claims=claims, fact_ids=ids,
                grounded=not flags, flags=list(dict.fromkeys(flags)))


def qualification_facts(rows, invalid_groups=()):
    return {f['id']: {k: f[k] for k in ('id', 'key', 'value', 'quote')} for f in rows
             if usable(f) and (f['key'].startswith(('experience.', 'skills.', 'profile.', 'education.',
                                                   'certifications.', 'languages.', 'stories.', 'skill_evidence.',
                                                   'application.work_authorization.', 'application.visa_sponsorship.'))
                or (f['key'].startswith('fact_gap.') and isinstance(f['value'], dict)
                    and f['value'].get('experienced') is True and f['value'].get('description')))
             and fact_role(f) not in invalid_groups}


def resume_order(job, specs, base, changes, proposed, requirements, keywords, *, sort_skills=True):
    """Move the strongest grounded bullet to the front of each role. Preserve the other slots."""
    order = dict(proposed)
    roles, skills = defaultdict(list), []
    for i, (spec, line) in enumerate(zip(specs, base)):
        if line['grounded'] and spec.bullet:
            roles[spec.group].append(i)
        elif line['grounded'] and spec.section == 'Skills':
            skills.append(i)
    supported = []
    mapped_terms = set()
    for r in requirements:
        terms = extract_keywords({'requirements': [r['quote']]})
        mapped_terms.update(terms)
        if r['state'] in ('evidenced', 'undersold'):
            supported.append((r, terms))
    # Every retained bullet is itself a grounded fact. Only literal, affirmative hits in
    # explicitly required text can supply additional evidence when the map omits a clause.
    unmapped = [term for term, weight in keywords.items() if weight == 4 and term not in mapped_terms]

    def bullet_score(i):
        line = changes.get(i, base[i])
        # A regular past-tense action can support the posted activity (e.g. tested / testing).
        n = sum(mentions(line['text'], term) or (term.endswith('ing') and len(term) >= 7
                and mentions(line['text'], term[:-3] + 'ed')) for term in unmapped)
        required, preferred, hits = n, 0, n
        first = len(supported)
        for n, (row, terms) in enumerate(supported):
            matched = keyword_hits(line['text'], terms)
            anchored = i in row['base_indices'] and set(base[i]['fact_ids']).intersection(row['fact_ids'])
            if matched or anchored or line.get('requirement_id') == row['id']:
                hits += len(matched)
                if row['priority'] == 'required':
                    required += 1
                    first = min(n, first)
                else:
                    preferred += 1
        return required, preferred, hits, -first

    for slots in roles.values():
        scores = {i: bullet_score(i) for i in slots}
        lead = max(slots, key=scores.get)
        ordered = [proposed.get(i, i) for i in slots]
        if not any(scores[lead][:2]):
            ordered = slots
        elif scores[ordered[0]] < scores[lead]:
            ordered = [lead, *(i for i in slots if i != lead)]
        order.update(zip(slots, ordered))
    if not sort_skills:
        return order
    names = {i: changes.get(i, base[i])['text'] for i in skills}
    named = extract_keywords(job, named_terms=names.values())

    def skill_weight(i):
        text = names[i]
        return named.get(text, 0), sum(keywords[k] for k in keyword_hits(text, keywords))

    order.update(zip(skills, sorted(skills, key=skill_weight, reverse=True)))
    return order


def guard_edits(base, changes, order):
    """Compare the actual export with its grounded base. Keep independent passing edits."""
    rejected = {}
    if not changes and all(i == j for i, j in order.items()):
        return rejected
    grounded = [line for line in base if line['grounded']]
    original = resume_text(grounded)
    items = ('history', 'duplicates', 'parser', 'brevity')
    before = measurements('resume', original, original)
    skills = [line['text'] for line in grounded if line['section'] == 'Skills']

    def losses(edits):
        indices = [order.get(slot, slot) for slot in range(len(base))]
        lines = [edits.get(i, base[i]) for i in indices if base[i]['grounded']]
        scores = measurements('resume', resume_text(lines), original)
        lost = [k for k in items if scores[k]['points'] < before[k]['points']]
        inventory = [line['text'] for line in lines if line['section'] == 'Skills']
        if any(not any(same_skill(entry, skill) for entry in inventory) for skill in skills):
            lost.append('skills')
        return lost

    if not losses(changes):
        return rejected
    if order and (lost := losses({})):
        order.clear()
        rejected['order'] = lost
    kept = {}
    for i, line in list(changes.items()):
        kept[i] = line
        if lost := losses(kept):
            del kept[i], changes[i]
            rejected[i] = lost
    return rejected


def tailor_resume(store, scope, job, *, resume_id=None, call=None, run_id=None):
    """Build a structured base, output, and reversible diff using one scoped fact snapshot."""
    rows, source = resume_fact_snapshot(store, scope, resume_id)
    specs = _entries(source)
    # PR2 migrated contacts alone. They cannot reconstruct the rest of an old resume.
    if not any(spec.section != 'Contact' for spec in specs):
        raise ValueError('Import a resume with recognizable qualifications before tailoring it.')

    by_key, cache = defaultdict(list), {}
    for row in rows:
        by_key[row['key']].append(row)

    def evidence(key):
        if key not in cache:
            cache[key] = truthfulness_lookup(store, scope, key, facts=by_key[key]) or []
        return cache[key]

    keywords = extract_keywords(job)
    base = [_read_entry(spec, evidence) for spec in specs]
    # A role with a disputed employer/title cannot safely label its other lines.
    # The same applies to an education entry whose school is no longer supported.
    invalid_groups = {spec.group for spec, line in zip(specs, base)
                      if spec.group and not line['grounded'] and
                      any(f['key'].endswith(('.title', '.company', '.school')) for f in spec.parts)}
    for group in {spec.group for spec in specs if spec.group}:
        anchors = ('title', 'company') if group.startswith('experience.') else ('school',)
        if not all(evidence(group + '.' + field) for field in anchors):
            invalid_groups.add(group)
    for spec, line in zip(specs, base):
        if spec.group in invalid_groups and line['grounded']:
            line.update(grounded=False, flags=['The employer, title or school for this entry needs review.'])

    facts = qualification_facts(rows, invalid_groups)
    requirement_map, changes, attempts, proposed, flags = run_agent(call, job, base, specs, facts)
    fallback_summary(call, job, base, requirement_map, facts, changes, attempts)
    rejected = {}
    while True:
        order = resume_order(job, specs, base, changes, proposed, requirement_map['requirements'], keywords,
                             sort_skills=bool(call))
        removed = guard_edits(base, changes, order)
        rejected.update(removed)
        if not removed or 'order' in removed:
            break
        # The guard removed at least one rewrite. Rank the surviving evidence again.
    if 'order' in rejected:
        flags.append('Kept base ordering to preserve ' + ', '.join(rejected['order']) + '.')
    gate = None
    gate_reverts = set()
    if call and run_id is not None:
        # The grader also supports cover letters, whose writer imports this module.
        from .rubrics.resume_gate import select_resume
        indices = [order.get(i, i) for i in range(len(base))]
        proposed = [changes.get(i, base[i]) for i in indices if base[i]['grounded']]
        original = [line for line in base if line['grounded']]
        gate = select_resume(store, scope, run_id, job, list(facts.values()),
                             resume_text(original), resume_text(proposed))
        if gate['selected'] == 'base':
            gate_reverts = set(changes)
            changes.clear()
            order.clear()
            flags.insert(0, gate['message'])
    reviewed = []
    for index, original in enumerate(base):
        line = changes.get(index, original)
        if attempts[index] and index not in changes:
            reason = ('Rubric guard preserved ' + ', '.join(rejected[index]) + '.' if index in rejected
                      else attempts[index][-1]['reason'])
            if index in gate_reverts:
                reason = 'The document did not pass the resume rubric gate.'
            line = {**original, 'flags': [*original['flags'], 'Kept the original wording. ' + reason],
                    'verdict': 'reverted'}
        reviewed.append(line)
    indices = [order.get(index, index) for index in range(len(base))]
    display = [(i, reviewed[i]) for i in indices if reviewed[i]['grounded']]
    output = [line for _, line in display]
    if not any(line['section'] != 'Contact' for line in output):
        raise ValueError('Import a resume with supported qualifications before tailoring it.')
    positions = {old: i for i, (old, _) in enumerate(display)}
    diff = []
    counts = dict.fromkeys(('unchanged', 'reworded', 'reordered', 'dropped', 'added'), 0)
    for old, line in enumerate(reviewed):
        new = positions.get(old)
        if new is None:
            status = 'dropped'
        elif line['text'] != base[old]['text']:
            status = 'reworded'
        else:
            status = 'unchanged' if new == old else 'reordered'
        counts[status] += 1
        diff.append(dict(status=status, before=base[old]['text'], after=output[new]['text'] if new is not None else None,
                         **({'revert_reason': 'rubric_gate'} if old in gate_reverts else {}),
                         **({'guard_reverted': rejected[old]} if old in rejected else {}),
                         section=line['section'], old_index=old, new_index=new, fact_ids=line['fact_ids'],
                         claims=line['claims'], keywords_hit=keyword_hits(line['text'], keywords),
                         grounded=line['grounded'], flags=line['flags'], attempts=attempts[old],
                         verdict=line.get('verdict', 'source' if line['grounded'] else 'withheld')))
        flags.extend(line['flags'])

    def coverage(lines):
        hits = {term for line in lines for term in keyword_hits(line['text'], keywords)}
        return sum(keywords[k] for k in hits) / max(1, sum(keywords.values()))

    values = list(experience_texts(rows))
    return {**({'gate': gate} if gate is not None else {}), 'base_lines': base, 'lines': output, 'diff': diff, 'keywords': keywords,
            'summary': counts, 'requirement_map': requirement_map, 'withheld_roles': sorted(invalid_groups),
            'missing_keywords': [k for k in keywords if not any(keyword_hits(v, [k]) for v in values)],
            'coverage': {'before': coverage(base), 'after': coverage(output)},
            'flags': list(dict.fromkeys(flags))}
