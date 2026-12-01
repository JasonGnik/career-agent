"""Conservative experience requirements with source quotes, not candidate facts.

Ambiguous alternatives carry uncertain=True. Callers must not use those rows as
numeric screening thresholds or promote them into numeric user preferences.
"""
import re

_YEARS = re.compile(r'(?i)\b(\d{1,2})(?:\s*[-–—]\s*\d{1,2})?(?:\s+or\s+more)?\s*\+?\s*years?\s+(?:(?:of\s+)?[^.;\n]{0,100}?experience\b|(?:of\s+)?(?:professional |hands-on )?(?:Python|Java|SQL|programming|development|software development)\b|in\s+(?:technical\s+)?(?:program management|project management|implementation|integration engineering|solutions consulting|process improvement|business analysis|customer success|software engineering)\b|(?:delivering|implementing|managing|leading|building)\s+(?:business|enterprise|customer|software|technical)\b)')
# A compact requirements bullet or a labeled minimum may omit the word "experience".
_BARE_YEARS = re.compile(
    r'(?i)^(?:(?:experience|minimum(?: experience)?|required(?: experience)?|requires?)\s*:?\s*)?'
    r'(\d{1,2})(?:\s*[-–—]\s*\d{1,2})?\s*\+?\s*years?(?:\s+(?:required|minimum))?[.!]?$')
_DEGREE = re.compile(r"(?i)\b(?:bachelor(?:['’]s)?|master(?:['’]s)?|doctorate|doctoral|ph\.?d\.?|associate(?:['’]s)?\s+degree|high school diploma)\b")
_OPTIONAL = re.compile(r'(?i)\b(?:preferred|ideally|nice[ -]to[ -]have|desired|a plus)\b')
_COMPANY = re.compile(r'(?i)\b(?:our (?:company|team|firm|organization)|we (?:have|bring|offer)|founded|been in business|industry leader with)\b')
_HEADING = re.compile(r'(?i)^(?:(?:additional|other)\s+)?(preferred|desired|nice[ -]to[ -]have|required|minimum|basic)(?:\s+(?:qualifications|requirements|skills|experience))?\s*:?(.*)$')
_OR = re.compile(r'(?i)\s+or\s+(?=(?:a |an )?(?:bachelor|master|doctor|ph\.?d|associate|high school|equivalent|\d))')


def _clean(line):
    return re.sub(r'^\s*(?:#{1,6}\s*|[-*•]\s+|\d+[.)]\s+)', '', line).replace('**', '').strip()


def experience_evidence(job):
    text = job.get('posting_text') or job.get('description', '')
    if not isinstance(text, str): return []
    rows, prior_group = [], []
    preferred_section = prior_degree = pending_or = False
    for raw in text.splitlines():
        quote, clean = raw.strip(), _clean(raw)
        if not clean: continue
        heading = _HEADING.match(clean)
        if heading and (not heading[2].strip() or ':' in clean):
            preferred_section = heading[1].lower() in ('preferred', 'desired', 'nice to have', 'nice-to-have')
            clean = heading[2].lstrip(':').strip()
            prior_group, prior_degree, pending_or = [], False, False
            if not clean: continue
        if clean.upper() == 'OR':
            pending_or = True
            continue
        # Preference qualifiers belong to their clause, not the whole line.
        for clause in re.split(r';|(?<=[a-z)])\.\s+(?=[A-Z])|\s+[—–-]\s+(?!(?:preferred|desired|a plus|ideally)\b)', clean, flags=re.I):
            for index, part in enumerate(_OR.split(clause)):
                part = part.strip()
                continuation = bool(index or pending_or or re.match(r'(?i)^OR\b', part))
                part = re.sub(r'(?i)^OR\s+', '', part)
                pending_or = False
                if preferred_section or _OPTIONAL.search(part):
                    prior_group, prior_degree = [], False
                    continue
                degree = bool(_DEGREE.search(part))
                matches = [] if _COMPANY.search(part) else list(_YEARS.finditer(part))
                if not matches and (bare := _BARE_YEARS.fullmatch(part)):
                    matches = [bare]
                group = [{'years': int(match[1]), 'quote': quote} for match in matches]
                if continuation and prior_group:
                    if degree and prior_degree and len(group) == 1 and len(prior_group) == 1:
                        old = prior_group[0]
                        selected = min([old, group[0]], key=lambda row: row['years'])
                        rows.remove(old)
                        rows.append(selected)
                        prior_group, prior_degree = [selected], True
                        continue
                    if re.search(r'(?i)\bequivalent\b', part) or group:
                        for row in prior_group + group: row['uncertain'] = True
                rows.extend(group)
                prior_group = group if group else ([] if not continuation else prior_group)
                prior_degree = degree if group else (prior_degree if continuation else False)
    result, seen = [], set()
    for row in rows:
        key = (row['years'], row['quote'], row.get('uncertain', False))
        if key not in seen:
            seen.add(key)
            result.append(row)
    return result
