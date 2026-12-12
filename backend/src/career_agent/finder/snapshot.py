"""Deterministic posting snapshot for the labeling card. Never invents facts."""
from __future__ import annotations

import re
from .criteria import OPTIONAL, stated_minimum_years
from .salary import amount as _amount

def parse_amount(value):
    return _amount(re.sub(r'[^\dk.]+', '', value, flags=re.I) or '0')

# Six-figure (or otherwise huge) amounts are not credible as hourly wages, and
# monthly figures this large are almost always a mislabeled annual range.
HOUR_IMPLAUSIBLE = 10_000
MONTH_IMPLAUSIBLE = 20_000
BULLET_LIMIT = 4
BULLET_CHARS = 160
CHICAGO = re.compile(r'\bchicago(?:land)?\b|\bgreater chicago\b|\billinois\b|\b[\s,;|]IL\b', re.I)
OTHER_PLACE = re.compile(
    r'\b(?:new york|nyc|boston|seattle|california|colorado|washington(?: dc)?|district of columbia|'
    r'maryland|massachusetts|minnesota|new jersey|cleveland|richmond|fairfax|baltimore|'
    r'los angeles|san francisco|austin|dallas|atlanta|denver|philadelphia|tempe|'
    r'framingham|lafayette)\b',
    re.I,
)
MONEY = r'(?:(?:USD|US\$)\s*)?(?:\$\s*)?(\d{1,3}(?:,\d{3})+|\d{2,6})(?:\.\d{2})?'
RANGE = re.compile(
    rf'(?P<left>{MONEY})\s*(?:[-–—]|to)\s*(?:(?:USD|US\$)\s*)?(?:\$\s*)?(?P<right>\d{{1,3}}(?:,\d{{3}})+|\d{{2,6}})(?:\.\d{{2}})?',
    re.I,
)
PERIOD = re.compile(
    r'(?<![/\w])(?:per\s+)?(?P<p>annual(?:ly)?|year(?:ly)?|yr|hourly|hour|hr|monthly|month|mo|weekly|(?<!/)week)(?![a-z])',
    re.I,
)
PERIOD_WORDS = {
    'annual': 'year', 'annually': 'year', 'year': 'year', 'yearly': 'year', 'yr': 'year',
    'hour': 'hour', 'hourly': 'hour', 'hr': 'hour',
    'month': 'month', 'monthly': 'month', 'mo': 'month',
    'week': 'week', 'weekly': 'week',
}
STORED_PAY = re.compile(
    rf'^(?P<currency>USD|US\$|CAD|EUR|GBP)?\s*(?:from\s+|up to\s+)?{RANGE.pattern}'
    rf'(?:\s+(?P<period>year|yearly|annual|annually|yr|hour|hourly|hr|month|monthly|mo|week|weekly))?$',
    re.I,
)
LEVEL = re.compile(
    r'\b(new[- ]grad(?:uate)?s?|early[- ]career|entry[- ]level|entry level|junior|'
    r'mid[- ]level|mid level|associate|senior|staff|principal)\b',
    re.I,
)
REPORT_LINE = re.compile(r'\breport(?:s|ing)?\s+to\b', re.I)
DEGREE = re.compile(
    r"\b((?:an?\s+)?(?:bachelor(?:['’]?s)?|master(?:['’]?s)?|associate(?:['’]?s)?|"
    r"doctoral|ph\.?d\.?|mba|b\.?\s*s\.?|b\.?\s*a\.?|m\.?\s*s\.?|m\.?\s*a\.?)"
    r"(?:\s+degree)?(?:\s*[-–—:]\s*|\s+in\s+)[^.;,\n]{0,80}|"
    r"(?:bachelor(?:['’]?s)?|master(?:['’]?s)?|ph\.?d\.?|mba|engineering)\s+degree"
    r"(?:[^. \n]|\s+(?:in|preferred|or|and)\b)[^. \n]{0,80})",
    re.I,
)
HEADING_LINE = re.compile(r'^\s*(?:#+\s+|(?:[-–—*_]{2,}\s*)+)?(?P<title>\S.{0,70}?\S)\s*[:.]?\s*$')
BULLET_LINE = re.compile(r'^\s*(?:[-*•●◦]|\d{1,2}[.)]|\[\s?[x ]?\])\s+(\S.*)$')

SECTION_KINDS = (
    ('preferred', re.compile(
        r'preferred (?:qualifications|requirements|competencies|background)|nice to have|'
        r'skills that are nice to have|bonus qualifications|preferred requirements', re.I)),
    ('duties', re.compile(
        r"what you(?:['’]ll| will) (?:do|be doing)|responsibilit|about the role|"
        r'^(?:(?:the )?role|your impact)\b|core responsibilities|key (?:responsibilit|duties)|day[- ]to[- ]day|'
        r"you(?:['’]re| are) excited about this opportunity|join to help us|what you(?:['’]ll| will) be doing",
        re.I)),
    ('pay', re.compile(r'salary|compensation|base pay|pay range|ote (?:range|compensation)', re.I)),
    ('required', re.compile(
        r"requirements?|qualifications|what (?:you(?:['’]ll| will)?|we) bring|who you are|"
        r'must have|minimum qualifications|basic qualifications|skills you must have|'
        r"what we(?:['’]re| are) (?:require|looking for)|what we require|"
        r'qualifications (?:and|&) experience|^(?:education|experience|skills)\b|'
        r"what we(?:['’]re| are) looking for", re.I)),
)
SKIP_HEADING = re.compile(
    r'about (?:us|the (?:team|company|business)|who we are)|who we are|benefits|'
    r'equal opportunity|notice to applicants|how to apply|our values|why (?:join|you)',
    re.I,
)
PAY_CONTEXT = re.compile(
    r'salary|compensation|base pay|ote|pay range|annual(?:ized)? base|hourly|'
    r'total compensation|base salary', re.I,
)
NOT_PAY = re.compile(
    r'\b(?:revenue|funding|series [a-g]\b|raised|valuation|billion|lifestyle spending|'
    r'deals? ranging|venture|equity round)\b|\d+(?:\.\d+)?\s*[mb]\b',
    re.I,
)


def build_snapshot(posting: dict) -> dict:
    description = posting.get('description') or ''
    salary = posting.get('salary')
    location = posting.get('location') or ''
    title = posting.get('title') or ''
    pay_text, pay_note = display_pay(salary, description, location)
    return {
        'company_about': next((body for _, heading, body in split_sections(description)
                               if body and re.match(r'^about (?:us|the company|the business)\b', heading, re.I)), None),
        'pay': pay_text,
        'pay_note': pay_note,
        'experience': experience_required(description, title, posting.get('experience_years_min')),
        'duties': duties(description),
        'required': requirement_bullets(description, 'required'),
        'preferred': requirement_bullets(description, 'preferred'),
        'education': education(description),
    }


def apply_posting_details(posting, preferred_locations=()):
    """Compact source excerpts for review, including explicit posting logistics."""
    description = posting.get('description') or ''
    snapshot = build_snapshot({**posting, 'location': posting.get('location_source') or posting.get('location')})
    sections = split_sections(description)
    intro = sections[0][2] if sections and not sections[0][1] else ''
    about = snapshot['company_about']
    if not about and posting.get('company'):
        company = re.escape(posting['company'])
        about = next((part for part in re.split(r'\n\s*\n', intro)
                      if re.match(rf'(?:at )?{company}\b', part, re.I)), '')
    if about:
        snapshot['company_about'] = short_excerpt(' '.join(re.split(r'(?<=[.!?])\s+', tidy(about))[:2]))
    overview = next((body for kind, _, body in sections if kind == 'duties' and body
                     and not BULLET_LINE.match(body) and not extract_bullets(body)), '')
    if overview:
        sentences_in_overview = re.split(r'(?<=[.!?])\s+', tidy(overview))
        snapshot['role_overview'] = short_excerpt(next((sentence for sentence in sentences_in_overview
                                                        if re.match(r'you will |in this role,', sentence, re.I)),
                                                       sentences_in_overview[0]))
    duties_for_review = [bullet for kind, _, body in sections if kind == 'duties' for bullet in extract_bullets(body)]
    specific_duties = [bullet for bullet in duties_for_review
                       if not re.match(r'work (?:as a|with a team)\b', bullet, re.I)]
    snapshot['duties'] = [short_excerpt(row, 110) for row in
                          (specific_duties or snapshot['duties'])[:3]]
    requirements = [bullet for kind, _, body in sections if kind == 'required' for bullet in extract_bullets(body)
                    if not re.search(r'\b(?:highly preferred|a plus|not (?:a requirement|required))\b', bullet, re.I)]
    if requirements:
        essential = [bullet for bullet in requirements if re.match(r'must\b', bullet, re.I)]
        first = [bullet for bullet in requirements if bullet not in essential][:3 if essential else 4]
        snapshot['required'] = [short_excerpt(row, 110) for row in (*first, *essential[:1])]
    location = posting.get('location') or ''
    location = '; '.join(dict.fromkeys(part.strip() for part in location.split(';')
                                        if part.strip() and not any(
                                            other.strip().endswith(', ' + part.strip())
                                            for other in location.split(';'))))
    logistics = next((m[1] for line in description.splitlines()
                      if (m := re.match(r'^location:\s*(.+)', tidy(line), re.I))), '')
    mode = re.search(r'\b(hybrid in office|hybrid|on[- ]?site|remote)\b', logistics, re.I)
    if not mode and not logistics:
        mode = re.search(r'\b(hybrid|on[- ]?site|remote)\b', location, re.I)
    arrangement = mode[0].capitalize() if mode else {
        'hybrid': 'Hybrid', 'onsite': 'On-site', 'remote': 'Remote',
    }.get(posting.get('remote_status'), '')
    trip_pattern = r'\b((?:up to )?\d{1,3}\s*%)\s*(?:of (?:your |the )?time )?(?:domestic |international )?travel\b'
    trips = {m[1] for m in re.finditer(trip_pattern, logistics or description, re.I)}
    if len(trips) == 1:
        amount, = trips
        arrangement = ' · '.join(filter(None, (arrangement, f'{amount} travel')))
    snapshot['work_arrangement'] = arrangement if arrangement.casefold() != location.casefold() else ''
    if preferred_locations and ';' in location:
        places = location.split('; ')
        for target in preferred_locations:
            city = target.partition(',')[0].strip().casefold()
            lead = next((place for place in places if place.partition(',')[0].casefold() == city), None)
            if lead:
                places.remove(lead)
                location = '; '.join([lead, *places])
                break
    return location, snapshot


def short_excerpt(text, limit=240):
    return text if len(text) <= limit else text[:limit - 1].rsplit(' ', 1)[0] + '…'


def display_pay(salary, description, location=''):
    stored = parse_stored(salary)
    extracted = extract_pay(description, location)
    if stored:
        low, high, period, currency = stored
        if period and not plausible(low, period):
            desc_period = extracted[2] if extracted and amounts_match(stored, extracted) else None
            if desc_period and plausible(low, desc_period):
                return format_pay(low, high, desc_period, currency), None
            # Same dollars in the posting, but no trustworthy unit — do not show "hour"/"month".
            note = 'Period not clearly stated'
            if extracted and extracted[2] is None and amounts_match(stored, extracted):
                label = 'base pay' if re.search(r'base pay', description, re.I) else None
                return format_pay(low, high, None, currency, qualifier=label), note
            return format_pay(low, high, None, currency), note
        if period:
            return format_pay(low, high, period, currency), None
        # Stored range with no unit: use a verified unit from the posting if present.
        if extracted and extracted[2] and amounts_match(stored, extracted) and plausible(low, extracted[2]):
            return format_pay(low, high, extracted[2], currency), None
        return format_pay(low, high, None, currency), None
    if extracted:
        low, high, period, currency, note = (*extracted[:4], extracted[4] if len(extracted) > 4 else None)
        if note:
            return ('Pay not listed for Chicago' if 'chicago' in note.lower() else 'Pay not listed'), note
        return format_pay(low, high, period, currency), None
    return 'Pay not listed', None


def parse_stored(salary):
    if not salary or not isinstance(salary, str):
        return None
    text = ' '.join(salary.strip().split())
    match = STORED_PAY.match(text)
    if not match:
        # Looser: currency then range then leftover period word.
        found = RANGE.search(text)
        if not found:
            return None
        low, high = parse_amount(found['left']), parse_amount(found['right'])
        currency = 'USD' if re.search(r'USD|US\$|\$', text) else None
        period = None
        if (pm := PERIOD.search(text[found.end():] + ' ' + text[:found.start()])):
            period = PERIOD_WORDS[pm['p'].lower()]
        return low, high, period, currency
    low, high = parse_amount(match['left']), parse_amount(match['right'])
    currency = (match.group('currency') or 'USD').replace('US$', 'USD')
    raw = match.group('period')
    period = PERIOD_WORDS[raw.lower()] if raw else None
    return low, high, period, currency


def plausible(value, period):
    if period == 'hour':
        return value < HOUR_IMPLAUSIBLE
    if period in ('month', 'week'):
        return value < MONTH_IMPLAUSIBLE
    return True


def amounts_match(stored, extracted):
    return abs(stored[0] - extracted[0]) < 1 and abs(stored[1] - extracted[1]) < 1


def extract_pay(description, location=''):
    """Return (low, high, period, currency) or a sentinel note-tuple for no Chicago range."""
    hits = []
    for match in RANGE.finditer(description):
        low, high = parse_amount(match['left']), parse_amount(match['right'])
        if low > high:
            low, high = high, low
        start, end = match.start(), match.end()
        window = description[max(0, start - 180):min(len(description), end + 80)]
        if NOT_PAY.search(window) and not PAY_CONTEXT.search(window):
            continue
        if low < 20 or high > 800_000:
            continue
        # Small amounts need an explicit wage cue so a "$1,200 stipend" is ignored.
        if high < 15_000 and not PAY_CONTEXT.search(window):
            continue
        if high >= 15_000 and not (PAY_CONTEXT.search(window) or re.search(r'USD|\$', window)):
            continue
        period = None
        near = description[max(0, start - 80):min(len(description), end + 40)]
        if pm := PERIOD.search(near):
            period = PERIOD_WORDS[pm['p'].lower()]
            if not plausible(low, period):
                period = None
        # Attribute a city only from text *before* the amount so a pay table
        # does not give the previous row the next row's location.
        line_start = description.rfind('\n', 0, start) + 1
        before = description[max(0, start - 140):start]
        same_line = description[line_start:start]
        chicago = bool(CHICAGO.search(same_line) or CHICAGO.search(before))
        other = bool(OTHER_PLACE.search(same_line) or OTHER_PLACE.search(before)) and not chicago
        hits.append((low, high, period, 'USD', chicago, other, start))
    if not hits:
        return None
    chicago_hits = [h for h in hits if h[4]]
    job_is_chicago = bool(CHICAGO.search(location or ''))
    if chicago_hits:
        pick = choose_hit(chicago_hits)
        return pick[0], pick[1], pick[2], pick[3]
    other_only = [h for h in hits if h[5]]
    general = [h for h in hits if not h[5]]
    if job_is_chicago and other_only and not general:
        return (None, None, None, None, 'no Chicago range')
    pick = choose_hit(general or hits)
    return pick[0], pick[1], pick[2], pick[3]


def choose_hit(hits):
    # Prefer a hit with a stated period, then the first in document order.
    hits = sorted(hits, key=lambda h: (h[2] is None, h[6]))
    return hits[0]


def format_pay(low, high, period, currency='USD', qualifier=None):
    def money(value):
        number = int(value) if float(value) == int(value) else value
        if isinstance(number, int):
            return f'${number:,}'
        return f'${number:,.2f}'
    band = money(low) if low == high else f'{money(low)}–{money(high)}'
    prefix = 'USD ' if currency and currency.upper() not in ('USD', 'US$') else ''
    unit = {'year': ' per year', 'hour': ' per hour', 'month': ' per month', 'week': ' per week'}.get(period, '')
    suffix = f' {qualifier}' if qualifier and not unit else ''
    return prefix + band + unit + suffix


def experience_required(description, title='', experience_years_min=None):
    text = re.sub(r'\byrs?\.?(?=\s|$)', 'years', description or '', flags=re.I)
    years = stated_minimum_years(text)
    if years is None and experience_years_min is not None:
        if not any(OPTIONAL.search(line) for line in re.split(r'\n|(?<=[.;!?])\s+', text)
                   if re.search(r'\byears?\b', line, re.I)):
            years = experience_years_min
    level = level_word(title, text)
    if years is None and not level:
        return 'Experience not listed'
    parts = []
    if years is not None:
        parts.append(f'At least {years} year' + ('' if years == 1 else 's'))
    if level:
        parts.append(level)
    return ' · '.join(parts)


def level_word(title, description):
    def normalize(word):
        word = re.sub(r'[-_]', ' ', word.lower())
        word = re.sub(r'\s+', ' ', word).strip()
        aliases = {'new grads': 'new grad', 'new graduate': 'new grad', 'new graduates': 'new grad',
                   'entry level': 'entry-level', 'mid level': 'mid-level', 'early career': 'early career'}
        return aliases.get(word, word)

    if match := LEVEL.search(title or ''):
        return normalize(match.group(1))
    for match in LEVEL.finditer(description or ''):
        line_start = description.rfind('\n', 0, match.start()) + 1
        line_end = description.find('\n', match.end())
        line = description[line_start:line_end if line_end != -1 else None]
        if REPORT_LINE.search(line) or OPTIONAL.search(line):
            continue
        word = normalize(match.group(1))
        # "Staff our booth" or "help staff use AI" is not a seniority level.
        after = (description[match.end():match.end() + 16] or '')
        before = (description[max(0, match.start() - 16):match.start()] or '')
        if word in {'staff', 'senior', 'principal', 'associate'} and not re.search(
                r'^(?:[-\s]+)?(?:level|role|position|engineer|manager|consultant|analyst|coordinator)\b',
                after, re.I):
            if not re.search(r'\b(?:an?|the|this)\s+$', before, re.I):
                continue
        return word
    return None


def duties(description):
    sections = split_sections(description)
    blocks = [body for kind, _, body in sections if kind == 'duties']
    bullets = []
    for body in blocks:
        bullets.extend(extract_bullets(body))
        if len(bullets) >= BULLET_LIMIT:
            break
    if len(bullets) < 2:
        # Fall back to role-summary sentences when a heading has no list.
        for body in blocks:
            bullets.extend(sentences(body))
            if len(bullets) >= BULLET_LIMIT:
                break
    if len(bullets) < 2:
        intro = sections[0][2] if sections and sections[0][0] is None else (description or '')
        # Skip long company-mission openers when later duty-like sentences exist.
        bullets.extend(sentences(intro, duty_like=True))
    return unique_short(bullets)[:BULLET_LIMIT]


def requirement_bullets(description, kind):
    bullets = []
    for section_kind, heading, body in split_sections(description):
        if section_kind != kind:
            continue
        if kind == 'required' and re.search(r'^(?:education)\b', heading, re.I):
            continue
        bullets.extend(extract_bullets(body))
    return unique_short(bullets)[:BULLET_LIMIT]


def education(description):
    preferred, required = [], []
    for kind, heading, body in split_sections(description):
        pool = preferred if kind == 'preferred' or OPTIONAL.search(heading) else required
        for line in [heading, body, *body.splitlines()]:
            if (match := DEGREE.search(re.sub(r'[*_`]+', '', line))):
                text = tidy(match.group(1))
                if len(text) < 8:
                    continue
                (preferred if kind == 'preferred' or OPTIONAL.search(line) else required).append(text)
    for text in required or preferred:
        return text
    # Last resort: first degree mention anywhere, if it isn't clearly "not required".
    if match := DEGREE.search(re.sub(r'[*_`]+', '', description or '')):
        line = match.group(0)
        if re.search(r'\bno\s+(?:degree|bachelor|master)', line, re.I):
            return None
        return tidy(match.group(1))
    return None


def split_sections(description):
    lines = (description or '').replace('\r\n', '\n').split('\n')
    sections = []
    current_kind, current_heading, bucket = None, '', []

    def flush():
        nonlocal bucket, current_kind, current_heading
        body = '\n'.join(bucket).strip()
        if current_heading or body:
            sections.append((current_kind, current_heading, body))
        bucket = []

    for raw in lines:
        stripped = raw.strip()
        if re.fullmatch(r'[-–—*_]{3,}', stripped):
            continue
        heading = heading_text(stripped)
        if heading and (kind := classify_heading(heading)):
            flush()
            current_kind, current_heading = kind, heading
            continue
        if heading and SKIP_HEADING.search(heading) and len(heading) <= 60:
            flush()
            current_kind, current_heading = 'skip', heading
            continue
        bucket.append(raw)
    flush()
    return sections


def heading_text(line):
    cleaned = re.sub(r'[*_`#]+', '', line).strip().strip(':').strip()
    cleaned = re.sub(r'^[-–—]+\s*|\s*[-–—]+$', '', cleaned).strip()
    if not cleaned or len(cleaned) > 70:
        return None
    if re.search(r'[.!?]$', cleaned) and len(cleaned) > 40:
        return None
    if BULLET_LINE.match(line):
        return None
    # "Experience with Kubernetes" is a bullet-like requirement, not a heading.
    if re.match(r'experience (?:with|in|working)\b', cleaned, re.I) and len(cleaned) > 24:
        return None
    return cleaned


def classify_heading(heading):
    if SKIP_HEADING.search(heading):
        return 'skip'
    for kind, pattern in SECTION_KINDS:
        if pattern.search(heading):
            return kind
    return None


def extract_bullets(body):
    found = []
    for line in (body or '').splitlines():
        if match := BULLET_LINE.match(line):
            text = tidy(match.group(1))
            if len(text) >= 20:
                found.append(text)
    return found


def sentences(body, duty_like=False):
    text = tidy(re.sub(r'\s+', ' ', body or ''))
    parts = [p.strip() for p in re.split(r'(?<=[.!?])\s+', text) if len(p.strip()) >= 40]
    if duty_like:
        parts = [p for p in parts if re.search(
            r"\b(?:you(?:['’]ll| will)|work|lead|build|implement|own|help|partner|design|"
            r'deploy|manage|train|guide|drive|support|collaborate|embed)\b', p, re.I)]
    return parts


def tidy(text):
    text = re.sub(r'[*_`]+', '', text)
    text = re.sub(r'\s+', ' ', text).strip(' -–—•*,;:|')
    return text


def unique_short(items):
    seen, result = set(), []
    for item in items:
        text = shorten(tidy(item), BULLET_CHARS)
        key = text.casefold()
        if text and key not in seen:
            seen.add(key)
            result.append(text)
    return result


def shorten(text, limit):
    if len(text) <= limit:
        return text
    clipped = text[:limit].rsplit(' ', 1)[0].rstrip(',;: ')
    return clipped + '…'


def years_for_job(job):
    """Helper for tests that already have a job-shaped record."""
    return experience_required(job.description, getattr(job, 'title', ''), getattr(job, 'experience_years_min', None))
