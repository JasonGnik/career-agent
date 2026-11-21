"""Index source lines for targeted retries and positional bullet attribution."""
import re
from dataclasses import dataclass

from .profile_import import BULLET_MARKER, DATE, HEADINGS, INSTRUCTION, PERIOD, TITLE, _company_title, _slug


DATE_ON_LINE = re.compile(rf'\b{DATE}\b', re.I)
SKILL_LABEL = re.compile(r'\b(?:(?:(?:technical|professional|core|key|additional|top) )?skills'
                         r'(?:\s*(?:&|and)\s*interests)?|technologies|tech stack|technical proficiencies|'
                         r'core competencies|tools(?: and technologies)?)(?:\s*[:|–—]\s*|\s+-\s+)', re.I)
SCHOOL = re.compile(r'\b(?:university|college|polytechnic|academy|institute)\b', re.I)
DEGREE = re.compile(r"^(?:bachelor|master|doctor|associate|B\.?[AS]\.?\b|M\.?[AS]\.?\b|Ph\.?D\b)", re.I)
EXTRA_SECTIONS = {'technologies': 'skills', 'tech stack': 'skills', 'technical proficiencies': 'skills',
                  'key skills': 'skills', 'skills & interests': 'skills', 'skills and interests': 'skills',
                  'professional skills': 'skills', 'core skills': 'skills', 'additional skills': 'skills',
                  'tools and technologies': 'skills', 'tools': 'skills'}


@dataclass(frozen=True)
class Candidate:
    line: int  # One-based physical line where this observation begins.
    kind: str
    text: str
    header: str
    role_header: str = ''
    section: str | None = None


def _section(line):
    skill = SKILL_LABEL.match(line)
    if skill:
        return 'skills', bool(line[skill.end():].strip())
    label, colon, content = line.strip('#* ').partition(':')
    heading = label.strip().casefold()
    section = HEADINGS.get(heading) or EXTRA_SECTIONS.get(heading)
    return section, bool(colon and content.strip())


def _date_header(lines, i, boundaries, previous_header):
    """Include adjacent name/title lines when the date occupies its own layout row."""
    start = i
    prefix = lines[i][:DATE_ON_LINE.search(lines[i]).start()].strip(' |–—,-')
    if not (TITLE.search(prefix) and re.search(r' at |[|,@–—]', prefix, re.I)):
        # PDF paragraph spacing can leave blank lines inside a printed role heading.
        j = i - 1
        while j >= 0 and not lines[j]:
            j -= 1
        prior_start = j - previous_header.count('\n')
        if previous_header and prior_start >= 0 and '\n'.join(lines[prior_start:j + 1]) == previous_header:
            return prior_start
        for j in range(i - 1, max(-1, i - 3), -1):
            line = lines[j]
            if (j in boundaries or not line or BULLET_MARKER.match(line) or INSTRUCTION.search(line)
                    or len(line) > 180 or line.endswith(('.', '!', '?'))):
                break
            start = j
            if ' at ' in line or '|' in line:
                break
    return start


def _has_header_date(line):
    match = DATE_ON_LINE.search(line)
    if not match:
        return False
    # A year in a wrapped accomplishment is still part of that bullet.
    prefix = line[:match.start()].strip()
    return (not prefix or prefix[-1] in '|–—-(' or bool(TITLE.search(prefix))
            or bool(PERIOD.search(line) and not line.endswith(('.', '!', '?'))))


def candidate_lines(text):
    lines = text.split('\n')
    sections = [_section(line) for line in lines]
    boundaries = {i for i, (section, _) in enumerate(sections) if section}
    entries = []
    section, heading, role_header, school = None, '', '', ''
    for i, line in enumerate(lines):
        new_section, inline = sections[i]
        if new_section:
            section, heading, role_header, school = new_section, line, '', ''
            if not inline:
                continue
        if not line or INSTRUCTION.search(line):
            continue
        bullet = BULLET_MARKER.match(line)
        context = heading
        role = ''
        in_roles = section in (None, 'experience', 'other')
        if section in ('skills', 'education'):
            kind = section
            if kind == 'education':
                context = school or heading
                if SCHOOL.search(line):
                    school = line
        elif bullet:
            kind, context, role = 'bullet', role_header or heading, role_header
        elif section is None and (SCHOOL.search(line) and not TITLE.search(line) or DEGREE.match(line)):
            kind, context = 'education', school
            if SCHOOL.search(line):
                school = line
        elif in_roles and _has_header_date(line):
            start = _date_header(lines, i, boundaries, role_header)
            boundaries.update(range(start, i + 1))
            context = '\n'.join(lines[start:i]) or heading
            role_header = '\n'.join(lines[start:i + 1])
            kind, role = 'date', role_header
            if SKILL_LABEL.search(line):  # Skills in a second column on the role's date line.
                kind, role = 'skills', ''
        else:
            # Undated role headings also occur in founder/project sections.
            if in_roles and TITLE.search(line) and (' at ' in line or '|' in line):
                role_header = line
                boundaries.add(i)
            elif (in_roles and i and TITLE.search(line) and len(line.split()) <= 8 and lines[i - 1]
                  and i - 1 not in boundaries and not lines[i - 1].endswith('.') and not line.endswith('.')):
                role_header = '\n'.join(lines[i - 1:i + 1])
                boundaries.update((i - 1, i))
            continue
        entries.append((i, kind, context if context != line else '', role, section))
        boundaries.add(i)

    candidates = []
    for i, kind, header, role, section in entries:
        end = i + 1
        if kind == 'bullet':
            while (end < len(lines) and end not in boundaries and lines[end]
                   and not INSTRUCTION.search(lines[end])):
                end += 1
        candidates.append(Candidate(i + 1, kind, '\n'.join(lines[i:end]), header, role, section))
    return candidates


def _role_for(header, facts, source_kind):
    if not header:
        return None
    # Prefer already grounded roles, including headings with tabular spacing and no separators.
    names = {}
    for fact in facts:
        if fact['category'] == 'experience':
            _, group, field = fact['key'].split('.', 2)
            subjects = names.setdefault(group, {})
            if field in ('company', 'title'):
                subjects[field] = fact['value']
    flat = ' '.join(header.split())
    header_slug = re.sub(r'[^\w]+', '-', flat.casefold()).strip('-')
    matches = []
    for group, subjects in names.items():
        if all(_contains_words(flat, subjects[field]) if field in subjects else f'-{slug}-' in f'-{header_slug}-'
               for field, slug in zip(('company', 'title'), group.split('~'))):
            matches.append(group)
    # Compare anchored roles with explicit header layouts. Conflicting ownership
    # stays uncovered so the next call sees the bullet and its actual header.
    lines = [line for line in header.splitlines() if line]
    dates = PERIOD.search(lines[-1])
    parsed = None
    if dates:
        pair = _company_title(lines, len(lines) - 1, dates, source_kind, None)
        if pair and pair[0].strip() and pair[1].strip():
            parsed = f'{_slug(pair[0])}~{_slug(pair[1])}'
    elif len(lines) == 1 and ' at ' in flat:
        title, company = flat.split(' at ', 1)
        if title and company:
            parsed = f'{_slug(company)}~{_slug(title)}'
    if parsed and (not matches or parsed in matches):
        return parsed
    return matches[0] if not parsed and len(matches) == 1 else None


def roles_at_headers(candidates, facts, source_kind):
    return {header: _role_for(header, facts, source_kind)
            for header in {c.role_header for c in candidates if c.role_header}}


def _contains_words(body, evidence):
    pattern = (r'(?<!\w)' if evidence[0].isalnum() else '') + re.escape(evidence)
    return bool(re.search(pattern + (r'(?!\w)' if evidence[-1].isalnum() else ''), body))


def cited_on(candidate, quote):
    # Short values such as R or C must be cited as words. Normalize only whitespace.
    body = ' '.join(candidate.text.split())
    evidence = ' '.join(quote.split())
    return bool(evidence and (body in evidence or _contains_words(body, evidence)))


def uncovered_lines(candidates, facts, roles):
    missing = []
    for c in candidates:
        # A marked certification or summary can be covered by its own quoted fact.
        # Within a role only an experience bullet can account for a marked line.
        experience_bullet = c.kind == 'bullet' and (c.role_header or c.section == 'experience')
        category = 'experience' if c.kind == 'date' or experience_bullet else c.kind
        role = roles.get(c.role_header)
        covered = any((category == 'bullet' or f['category'] == category)
                      and (not role or f['key'].startswith(f'experience.{role}.'))
                      and (not experience_bullet or '.bullet.' in f['key']) and cited_on(c, f['quote'])
                      for f in facts)
        if not covered:
            missing.append(c)
    return missing


def excerpts(candidates):
    return [{'line': c.line, 'text': c.text, **({'header': c.header} if c.header else {})} for c in candidates]
