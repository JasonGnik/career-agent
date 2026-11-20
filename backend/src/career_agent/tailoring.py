"""Reorder resume evidence for one job, keeping each bullet with its original role."""

from collections import defaultdict
from dataclasses import dataclass

from pydantic import Field

from .models import StrictModel
from .profile_facts import profile_facts, truthfulness_lookup
from .profile_projection import usable
from .tailoring_grounding import ground_qualification, role_attribution_facts, wording_options
from .tailoring_keywords import extract_keywords, keyword_hits
from .tailoring_verifier import verify_qualification
from .tailoring_vocabulary import term_supported

SECTIONS = ('Contact', 'Summary', 'Experience', 'Skills', 'Education', 'Certifications', 'Languages')


class ResumeEdit(StrictModel):
    old_index: int = Field(strict=True, ge=0)
    after: str = Field(min_length=1, max_length=1300)


class ResumeProposal(StrictModel):
    edits: list[ResumeEdit] = Field(max_length=3)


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
        checked = ground_qualification(fact['value'], rows)
        claims.extend(checked['claims'])
        ids.extend(checked['fact_ids'])
        if not checked['grounded']:
            flags.append('A base resume fact has been removed, corrected, or has conflicting evidence.')
    return dict(text=entry.text, section=entry.section, claims=claims, fact_ids=ids,
                grounded=not flags, flags=list(dict.fromkeys(flags)))


def rejected_rewrite_flags(reasons):
    """Say what the reviewer is looking at (the base line) and name the unsupported claim."""
    reasons = reasons or ['The rewrite could not be checked against its evidence.']
    return ['Kept the original wording. The suggested rewrite was not used: ' + reasons[0], *reasons[1:]]


def _apply_proposals(propose, base, specs, evidence, keywords, verify):
    """Accept at most one anchored edit per supported bullet, regardless of model-provided content."""
    if propose is None:
        return {}, []
    # A model only needs editable text and keyword hints. Contact details stay local.
    attributions = {i: role_attribution_facts(spec.parts[0]['key'], evidence)
                    for i, (spec, line) in enumerate(zip(specs, base)) if spec.bullet and line['grounded']}
    context = {'keywords': list(keywords), 'base_lines': [
        {'old_index': i, 'text': line['text'] if spec.bullet and line['grounded'] else '',
         'section': spec.section, 'editable': spec.bullet and line['grounded'],
         'role': {f['key'].rsplit('.', 1)[-1]: f['value'] for f in attributions.get(i, [])},
         'alternatives': list(dict.fromkeys(wording_options(spec.parts[0])))
                         if spec.bullet and line['grounded'] else []}
        for i, (spec, line) in enumerate(zip(specs, base))
    ]}
    response = propose(context)
    try:
        edits = ResumeProposal.model_validate(response).edits
    except ValueError:
        return {}, ['The rewrite proposal had an invalid format. The base wording was retained.']
    changes, flags, seen = {}, [], set()
    for edit in edits:
        index, text = edit.old_index, edit.after
        if index >= len(base):
            flags.append('A rewrite could not be matched to a base resume line.')
            continue
        spec, line = specs[index], base[index]
        if index in seen:
            changes[index] = {**line, 'flags': ['Multiple rewrites targeted this line.']}
            continue
        seen.add(index)
        if not spec.bullet or not line['grounded']:
            changes[index] = {**line, 'flags': [*line['flags'], 'Only grounded role bullets may be reworded.']}
            continue
        # A key can have observations from several sources. Anchor this edit to
        # the actual value on the chosen resume, even if two observations share a key.
        rows = [f for f in evidence(spec.parts[0]['key']) if f['id'] in line['fact_ids']]
        role = attributions[index]
        checked = ground_qualification(text, rows, role_facts=role)
        if checked['grounded'] and set(keyword_hits(line['text'], keywords)) - set(keyword_hits(text, keywords)):
            changes[index] = {**line, 'flags': ['The proposed rewrite loses a supported job keyword.']}
            continue
        if text != line['text']:
            checked = verify_qualification(checked, text, [*rows, *role], verify)
        changes[index] = ({**line, **checked, 'text': text} if checked['grounded']
                          else {**line, 'flags': rejected_rewrite_flags(checked['flags'])})
    return changes, flags


def tailor_resume(store, scope, job, *, resume_id=None, propose=None, verify=None):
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

    changes, flags = _apply_proposals(propose, base, specs, evidence, keywords, verify)
    # Separate sort buckets for each role's header and bullets protect attribution.
    buckets = defaultdict(list)
    reviewed = []
    for index, (spec, original) in enumerate(zip(specs, base)):
        line = changes.get(index, original)
        reviewed.append(line)
        if line['grounded']:
            buckets[spec.section, spec.group, spec.bullet].append((index, line))

    base_skills = {f['key'] for spec in specs if spec.section == 'Skills' for f in spec.parts}
    for key in by_key:
        if key.startswith('skills.') and key not in base_skills:
            found = evidence(key)
            if found and isinstance(found[0]['value'], str) and keyword_hits(found[0]['value'], keywords):
                skill = _read_entry(Entry('Skills', [found[0]]), evidence)
                if skill['grounded']:
                    buckets['Skills', '', False].append((None, skill))

    def score(pair):
        return sum(keywords[k] for k in keyword_hits(pair[1]['text'], keywords))

    display = []
    for (section, _, bullet), pairs in sorted(buckets.items(), key=lambda b: SECTIONS.index(b[0][0])):
        if section == 'Skills' or bullet:
            pairs.sort(key=score, reverse=True)
        if bullet and len(pairs) > 3 and score(pairs[0]):
            pairs = [pair for i, pair in enumerate(pairs) if i < 3 or score(pair)]
        display.extend(pairs)

    output = [line for _, line in display]
    if not any(line['section'] != 'Contact' for line in output):
        raise ValueError('Import a resume with supported qualifications before tailoring it.')
    positions = {old: i for i, (old, _) in enumerate(display) if old is not None}
    diff = []
    counts = dict.fromkeys(('unchanged', 'reworded', 'reordered', 'dropped', 'added'), 0)

    def add_diff(status, line, old=None, new=None):
        counts[status] += 1
        diff.append(dict(status=status, before=base[old]['text'] if old is not None else None,
                         after=output[new]['text'] if new is not None else None, section=line['section'],
                         old_index=old, new_index=new, fact_ids=line['fact_ids'], claims=line['claims'],
                         keywords_hit=keyword_hits(line['text'], keywords), grounded=line['grounded'],
                         flags=line['flags']))
        flags.extend(line['flags'])

    for old, line in enumerate(reviewed):
        new = positions.get(old)
        if new is None:
            status = 'dropped'
        elif line['text'] != base[old]['text']:
            status = 'reworded'
        else:
            status = 'unchanged' if new == old else 'reordered'
        add_diff(status, line, old, new)
    for new, (old, line) in enumerate(display):
        if old is None:
            add_diff('added', line, new=new)

    def coverage(lines):
        hits = {term for line in lines for term in keyword_hits(line['text'], keywords)}
        return sum(keywords[k] for k in hits) / max(1, sum(keywords.values()))

    values = [f['value'] for f in rows if usable(f) and isinstance(f['value'], str)
              and f['key'].startswith(('experience.', 'education.', 'profile.',
                                       'skills.', 'certifications.', 'languages.'))]
    return {'base_lines': base, 'lines': output, 'diff': diff, 'keywords': keywords,
            'summary': counts, 'missing_keywords': [k for k in keywords if not any(term_supported(v, k) for v in values)],
            'coverage': {'before': coverage(base), 'after': coverage(output)},
            'flags': list(dict.fromkeys(flags))}
