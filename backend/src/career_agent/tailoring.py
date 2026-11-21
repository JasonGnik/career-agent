"""Reorder resume evidence for one job, keeping each bullet with its original role."""

from collections import defaultdict
from dataclasses import dataclass

from .profile_facts import profile_facts, truthfulness_lookup
from .profile_projection import usable
from .tailoring_agent import fact_role, run_agent
from .tailoring_keywords import extract_keywords, keyword_hits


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
    by_key = {row['key']: row for row in rows if isinstance(row['value'], str)}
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
        rows = [row for row in evidence(fact['key']) if row['value'] == fact['value']]
        observed = [row['id'] for row in rows]
        ids.extend(observed)
        claims.append(dict(text=fact['value'], kind='source', fact_ids=observed, grounded=bool(observed)))
        if not observed:
            flags.append('A base resume fact has been removed, corrected, or has conflicting evidence.')
    return dict(text=entry.text, section=entry.section, claims=claims, fact_ids=ids,
                grounded=not flags, flags=list(dict.fromkeys(flags)))


def qualification_facts(rows, invalid_groups=()):
    return {f['id']: {k: f[k] for k in ('id', 'key', 'value', 'quote')} for f in rows
             if usable(f) and f['key'].startswith(('experience.', 'skills.', 'profile.', 'education.',
                                                   'certifications.', 'languages.', 'stories.', 'skill_evidence.',
                                                   'application.work_authorization.', 'application.visa_sponsorship.'))
             and fact_role(f) not in invalid_groups}


def tailor_resume(store, scope, job, *, resume_id=None, call=None):
    """Build a structured base, output, and reversible diff using one scoped fact snapshot."""
    rows = profile_facts(store, scope)
    if resume_id is None:
        resume_id = next((f['source_ref'] for f in rows if f['source_kind'] == 'resume'), None)
    if resume_id is None:
        source = [f for f in rows if usable(f)]
    else:
        source = [f for f in rows if f['source_kind'] == 'resume' and f['source_ref'] == resume_id]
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
    requirement_map, changes, attempts, order, flags = run_agent(call, job, base, specs, facts)
    reviewed = []
    for index, original in enumerate(base):
        line = changes.get(index, original)
        if attempts[index] and index not in changes:
            reason = attempts[index][-1]['reason']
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
                         section=line['section'], old_index=old, new_index=new, fact_ids=line['fact_ids'],
                         claims=line['claims'], keywords_hit=keyword_hits(line['text'], keywords),
                         grounded=line['grounded'], flags=line['flags'], attempts=attempts[old],
                         verdict=line.get('verdict', 'source' if line['grounded'] else 'withheld')))
        flags.extend(line['flags'])

    def coverage(lines):
        hits = {term for line in lines for term in keyword_hits(line['text'], keywords)}
        return sum(keywords[k] for k in hits) / max(1, sum(keywords.values()))

    values = [f['value'] for f in rows if usable(f) and isinstance(f['value'], str)
              and f['key'].startswith(('experience.', 'education.', 'profile.',
                                       'skills.', 'certifications.', 'languages.'))]
    return {'base_lines': base, 'lines': output, 'diff': diff, 'keywords': keywords,
            'summary': counts, 'requirement_map': requirement_map, 'withheld_roles': sorted(invalid_groups),
            'missing_keywords': [k for k in keywords if not any(keyword_hits(v, [k]) for v in values)],
            'coverage': {'before': coverage(base), 'after': coverage(output)},
            'flags': list(dict.fromkeys(flags))}
