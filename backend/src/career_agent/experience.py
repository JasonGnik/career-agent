"""Conservative experience requirements with source quotes, not candidate facts.

Ambiguous alternatives carry uncertain=True. Callers must not use those rows as
numeric screening thresholds or promote them into numeric user preferences.
"""
import re

NUMBERS = 'zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen'.split()
NUMBER = r'(?:\d{1,2}|' + '|'.join(NUMBERS) + ')'
_YEARS = re.compile(
    rf'(?<![\w.])({NUMBER})(?:\s*\(\d+\))?\s*\+?\s*(?:(?:[-–—]|to)\s*({NUMBER})\s*)?'
    r'(?:or more|plus|\+)?\s*(?:total\s+)?(?:years?|yrs?)\b\.?', re.I)
_CONTEXT = re.compile(
    r"^(?:['’]\s+\w|[)'’]?\s*(?:[^.;\n]{0,100}?\bexperience\b|of |in(?:[ ,]|$)|as |with |working |building |selling |"
    r"leading |managing |delivering |implementing |driving |supporting |developing |configuring[ ,]|"
    r"executing |shipping |engineering |architecting |"
    r"designing |running |owning |or (?:an? )?equivalent\b|required\b|minimum\b))", re.I)
_PREFIX = re.compile(r'(?:minimum(?: of)?|at least|requires?|required|experience|you have|you bring)[: ]*$', re.I)


def year_bands(part, *, for_finder=False):
    for match in _YEARS.finditer(part):
        before, after = part[:match.start()].strip(), part[match.end():].strip()
        if re.search(r'\b(?:after(?: every)?|for (?:nearly|over)|past|last|next|over the|celebrating(?: over)?|ago|in business for)\s*$', before, re.I):
            continue
        if re.match(r'(?:degree|of age|in business(?! development)|of tenure|of (?:service|employment|data|history)(?! \w))\b', after, re.I):
            continue
        if re.search(r'\b(?:on|with|over|than)\s*$', before, re.I) and re.match(
                r'of .{0,30}\b(?:growth|data|results|expertise)\b(?!.*\bexperience\b)', after, re.I):
            continue
        if re.search(r'\breport(?:s|ing)? to\b', before, re.I):
            continue
        short_requirement = (for_finder and (not before or OPTIONAL.search(before))
                             and re.fullmatch(r'[\w+/& -]{1,65}[).!]*', after)
                             and not re.match(r'(?:ago|later|old|to|for|since|until|from|might|will|'
                                              r'strong|and counting|running|serving|helping)\b', after, re.I))
        if not (_CONTEXT.match(after) or _PREFIX.search(before) or not (before or after) or short_requirement
                or re.search(r'worked .+ for$', before, re.I)):
            continue
        low, high = (int(n) if n.isdigit() else NUMBERS.index(n.lower())
                     for n in (match[1], match[2] or match[1]))
        yield low, high


_DEGREE = re.compile(r"(?i)\b(?:bachelor(?:['’]s)?|master(?:['’]s)?|doctorate|doctoral|ph\.?d\.?|associate(?:['’]s)?\s+degree|high school diploma)\b")
OPTIONAL = re.compile(
    r'(?i)\b(?:prefer(?:red|ably)?|ideal(?:ly)?|bonus|nice[ -]to[ -]have|desired|a plus|optional|not required)\b')
_COMPANY = re.compile(r'(?i)\b(?:our (?:company|team|firm|organization)|we (?:have|bring|offer)|founded|been in business|industry leader with)\b')
_HEADING = re.compile(
    r'^(?:(?:additional|other)\s+)?(preferred|desired|ideal|optional|nice[ -]to[ -]have|bonus|'
    r'required|minimum|basic|necessary|requirements|must[ -]haves?)\b'
    r'(?:\s+(?:qualifications|requirements|skills|experience))?\s*:?(.*)$', re.I)
_NEXT_REQUIREMENT = re.compile(
    r'(?:[,(]|\band\b|(?<!\d)[—–])\s*(?=(?:ideal(?:ly)?|preferably|bonus points)\b|'
    rf'(?:(?:with|and|at least|minimum of|preferred)\s+)*{_YEARS.pattern})', re.I)
_SPECIALTY = re.compile(
    r"\b(?:years?|yrs?)[’']?\s+(?:of )?experience in [^.;()]+, or [^.;()]+"
    r"(?<! is)(?<! are)(?<! highly) preferred[.!]?$", re.I)
_ROUTE = r'bachelor|master|doctor|ph\.?d|associate|high school|\d'
_CREDENTIAL_OR = re.compile(rf'\s+or\s+(?=(?:an? )?(?:{_ROUTE}|equivalent))', re.I)
_LEVEL_OR = re.compile(rf'\s+or\s+(?=(?:an? )?(?:equivalent )?(?:{_ROUTE}))', re.I)


def _clean(line):
    return re.sub(r'^\s*(?:#{1,6}\s*|[-*•]\s+|\d+[.)]\s+)', '', line).replace('*', '').strip()


def experience_evidence(job, *, for_finder=False):
    """Finder measures the seniority band even if equivalent credentials can satisfy it."""
    text = job.get('posting_text') or job.get('description', '')
    if not isinstance(text, str): return []
    rows, prior_group = [], []
    alternatives = _LEVEL_OR if for_finder else _CREDENTIAL_OR
    section = None
    prior_degree = pending_or = False
    for raw in text.splitlines():
        quote, clean = raw.strip(), _clean(raw)
        if not clean: continue
        line_section = section
        heading = _HEADING.match(clean)
        if heading and (not heading[2].strip() or ':' in clean):
            line_section = 'preferred' if OPTIONAL.fullmatch(heading[1]) else 'required'
            clean = heading[2].lstrip(':').strip()
            prior_group, prior_degree, pending_or = [], False, False
            if not _YEARS.search(clean):
                section = line_section
                if not clean: continue
        if clean.upper() == 'OR':
            pending_or = True
            continue
        if not re.search(r'\b(?:years?|yrs?|or)\b', clean, re.I):
            prior_group, prior_degree, pending_or = [], False, False
            continue
        clean = re.sub(r'(?<=\d)\s+[-–—]\s+(?=\d+\+?\s*(?:yrs?|years?))', '-', clean)
        # Preference qualifiers belong to their clause, not the whole line.
        clean = re.sub(r'\byears of experience:\s*(\d+\+?)(?=\s*$)', r'\1 years of experience', clean, flags=re.I)
        if for_finder and (first := _YEARS.search(clean)):
            clean = clean[:first.end()] + _NEXT_REQUIREMENT.sub('; ', clean[first.end():])
        for clause in re.split(r';|(?<!yrs)(?<!yr)\.\s+(?=[A-Z])|\s+[—–-]\s+(?!(?:preferred|desired|a plus)\b)', clean, flags=re.I):
            clause = re.split(r'[,—–(-]\s*(?:ideally|preferably|bonus points)\b|'
                              r'(?:, |\bwith )[^,;\d]{0,65}(?:experience|certification|degree) (?:strongly )?(?:preferred|a plus)', clause, flags=re.I)[0]
            clause = re.sub(r'\((?!preferred|strongly preferred|a plus)[^()]{2,80}\b(?:preferred|a plus)\)', '', clause, flags=re.I)
            for index, part in enumerate(alternatives.split(clause)):
                part = part.strip()
                continuation = bool(index or pending_or or re.match(r'(?i)^OR\b', part))
                part = re.sub(r'(?i)^OR\s+', '', part)
                pending_or = False
                if for_finder and line_section == 'required' and _SPECIALTY.search(part):
                    part = re.sub(r' preferred[.!]?$', '', part, flags=re.I)
                preferred = line_section == 'preferred' or bool(OPTIONAL.search(part))
                if preferred and not for_finder:
                    prior_group, prior_degree = [], False
                    continue
                degree = bool(_DEGREE.search(part))
                group = []
                if not _COMPANY.search(part):
                    for low, high in year_bands(part, for_finder=for_finder):
                        item = {'years': low, 'quote': quote}
                        if for_finder:
                            item.update(upper=high, preferred=preferred)
                        group.append(item)
                if continuation and prior_group and not preferred and not prior_group[0].get('preferred'):
                    if degree and prior_degree and len(group) == 1 and len(prior_group) == 1:
                        old = prior_group[0]
                        selected = min([old, group[0]], key=lambda row: row['years'])
                        rows.remove(old)
                        rows.append(selected)
                        prior_group, prior_degree = [selected], True
                        continue
                    if group or (not for_finder and re.search(r'(?i)\bequivalent\b', part)):
                        for row in prior_group + group: row['uncertain'] = True
                rows.extend(group)
                prior_group = group if group else ([] if not continuation else prior_group)
                prior_degree = degree if group else (prior_degree if continuation else False)
    result, seen = [], set()
    for row in rows:
        key = (row['years'], row.get('upper'), row['quote'], row.get('uncertain', False), row.get('preferred'))
        if key not in seen:
            seen.add(key)
            result.append(row)
    return result
