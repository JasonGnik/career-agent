"""Posting evidence is independent of the account choosing a ceiling."""
import re
from dataclasses import dataclass
from functools import lru_cache

from ..experience import OPTIONAL, experience_evidence

LEVELS = {'Internship': 1, 'Entry': 2, 'Associate': 3, 'Mid-Senior': 12, 'Director': None, 'Executive': None}
RANK = {level: i for i, level in enumerate(LEVELS)}


def highest(levels):
    return max((level for level in levels if level in LEVELS), key=RANK.get, default=None)


@dataclass(frozen=True)
class PostingLevel:
    level: str
    evidence: str
    people_manager: bool
    years: int | None


PEOPLE_TITLE = re.compile(
    r'\b(?:group (?:\w+ ){0,3}manager|manager of|manager[, ]+engineering|'
    r'(?:engineering|regional|general|district|area|store|branch|department|people|team|plant|site|shift)'
    r' (?:operations |sales |service )?manager|manager (?:ii+|iv|vi*|ix|x|[2-9]|\d{2,})|supervisor|team lead|head of|'
    r'director|vice[- ]president|[es]?vp|chief (?:\w+ ){1,3}officer|ceo|cto|cfo|coo|cio|cmo)\b', re.I)
TITLE = {
    'Executive': re.compile(r'\b(?:chief|[es]?vp|vice[- ]president|president|ceo|cto|cfo|coo|cio|cmo)\b', re.I),
    'Director': re.compile(r'\b(?:director|head of)\b', re.I),
    'Mid-Senior': re.compile(r'\b(?:senior|sr|staff|principal|lead(?! generation)|mid[- ]level|mid[- ]senior|iii|iv)\b', re.I),
    'Associate': re.compile(r'\bassociate\b', re.I),
    'Entry': re.compile(r'\b(?:entry[- ]level|junior|jr|new[- ]grad(?:uate)?s?|early[- ]career)\b', re.I),
    'Internship': re.compile(r'\bintern(?:ships?)?\b', re.I),
}
PEOPLE = re.compile(
    r'\b(?:direct reports?|team[- ]management|people[- ](?:manage(?:ment|r)|leadership)|personnel management|staff supervision|'
    r'supervisory (?:experience|responsibilities)|player[- ]coach|(?:develop|build) a team of|'
    r'(?:productivity|performance) of \w+ on (?:their|your) team|'
    r'(?:lead|manage|supervise)s? the [\w-]+ staff|coach and develop \d+(?:[–-]\d+)? [\w-]+ \w+|'
    r'manag(?:es?|ing) (?:cross-functional|project) teams?|supervision to (?:a number of|the team)|'
    r'supervision, hiring and training staff|supervise and provide leadership to|'
    r'(?:manage|lead|supervise) (?:a |the )?(?:[\w-]+ ){0,3}team of \d+|'
    r'(?:conduct|perform|deliver) (?:annual )?performance reviews|'
    r'(?:manag(?:e[sd]?|ing)|lead(?:s|ing)?|supervis(?:e[sd]?|ing|ion of)|oversee(?:s|ing)?) '
    r'(?:(?:and |& )(?:mentor|develop|coach|train|inspire)(?:ing)? )?'
    r'(?:projects, )?(?:(?:a|an|the|our|your|my|that|one|two|three|four|five|six|seven|eight|nine|ten|\d+) )?'
    r'(?:(?:small|large|growing|dedicated|remote|regional|global(?:ly)?|distributed|technical|field|'
    r'engineering|sales|customer|experience|revenue|generating|high-performing|product|software|implementation) ){0,3}'
    r'(?:teams?(?![’\x27]s| (?:meetings?|projects?|workflows?|priorities|calendar|performance))|'
    r'staff|employees|coaches|engineers|associates|analysts|managers|personnel|people))\b', re.I)
NEGATED = re.compile(r"\b(?:no|zero|without|not|never|doesn['’]t|won['’]t|don['’]t|grow into|absence of|0)\b[^.;!?]{0,38}$", re.I)
SENIOR_TEXT = re.compile(
    r'\b(?:not (?:an? )?(?:entry[- ]level|junior|new[- ]grad(?:uate)?)|no (?:entry[- ]level|junior) candidates|'
    r'is(?: considered)? (?:an? )?(?:mid[- ]level|senior)(?: [\w-]+){0,5} (?:role|position)|'
    r'the senior (?:[\w-]+ ){0,3}(?:manager|engineer|analyst|consultant) is responsible|'
    r'(?:looking for|seeking) an? (?:[\w-]+ ){1,5}(?<!to )lead|'
    r'(?:seniority|experience) level: (?:mid[- ]senior|mid[- ]level|senior|staff|principal)|'
    r'(?:role|position) is (?:open at )?(?:senior|staff|principal)|'
    r'(?:you will be|serves? as) the senior (?:technical )?(?:owner|expert|lead)|'
    r'senior or staff[- ]level|IC[5-9]|mid[- ]level to senior|(?:mid|senior|staff|principal)[- ](?:level )?(?:individual[- ]contributor|IC|role|position|opportunity)|'
    r'(?:seeking|looking for|hiring|as) (?:an? |our )(?:[\w-]+ ){0,4}(?<!to )(?:senior|sr\.?|staff|principal|lead) '
    r'(?:[\w-]+ ){0,3}(?:manager|engineer|analyst|consultant|architect|developer))\b', re.I)


LEADERSHIP_TEXT = re.compile(
    r'\b(?:(?:seniority|experience) level: |(?:role|position) is (?:an? )?|(?:seeking|hiring|looking for) an? )'
    r'(director|vice president|vp|head of|executive(?! assistant| account))\b|\b(director|executive)[- ]level (?:role|position)\b', re.I)


def management_evidence(text):
    for match in PEOPLE.finditer(text):
        before = text[max(0, match.start() - 45):match.start()]
        if NEGATED.search(before) or re.search(r'\b(?:engineers|managers|directors) $', before, re.I):
            continue
        if re.match(r'\s*[:–-]?\s*(?:none|zero|0|N/A|through change|and convincing)\b', text[match.end():], re.I):
            continue
        if re.match(r' (?:not required|is not required|preferred|is a plus|are not required|is preferred)\b', text[match.end():], re.I):
            continue
        if re.match(r' (?:members? )?(?:meeting|coordination|collaboration|workflows?)\b', text[match.end():], re.I):
            continue
        return match[0]


def posting_level(job):
    fields = job if isinstance(job, dict) else vars(job)
    return _infer(fields.get('title') or '', fields.get('description') or '', fields.get('experience_years_min'))


@lru_cache(maxsize=2048)
def _infer(title, description, source_years):
    text = ' '.join(description.replace('*', '').split())
    title = re.split(r'\bassistant to\b', title, flags=re.I)[0]
    people = PEOPLE_TITLE.search(title)
    management = None if people else management_evidence(text)
    years = required_band(description, source_years)
    upper = years[1] if years else None
    signals = [('Unknown', '')]
    for level, pattern in TITLE.items():
        if match := pattern.search(title):
            signals.append((level, f'title says {match[0]}'))
            break
    if people:
        signals.append(('Mid-Senior', f'title says {people[0]}'))
    if management:
        signals.append(('Mid-Senior', f'posting says {management}'))
    if match := LEADERSHIP_TEXT.search(text):
        level = 'Director' if (match[1] or match[2]).lower() in ('director', 'head of') else 'Executive'
        signals.append((level, f'posting says {match[0]}'))
        management = match[0]
    for match in SENIOR_TEXT.finditer(text):
        if not NEGATED.search(text[max(0, match.start() - 25):match.start()]):
            signals.append(('Mid-Senior', f'posting says {match[0]}'))
            break
    if years:
        lower, upper = years
        label = str(lower) if lower == upper else f'{lower}–{upper}'
        level = next(level for level in ('Entry', 'Associate', 'Mid-Senior', 'Director')
                     if LEVELS[level] is None or upper <= LEVELS[level])
        if not (upper <= LEVELS['Internship'] and TITLE['Internship'].search(title)):
            unit = 'year' if upper == lower == 1 else 'years'
            signals.append((level, f'{label} {unit} required'))
    level, evidence = max(signals, key=lambda s: RANK.get(s[0], -1))
    return PostingLevel(level, evidence, bool(people or management), upper)


def required_band(description, source_years=None):
    rows = experience_evidence({'description': description}, include_ranges=True)
    bands = [(r['years'], r['upper']) for r in rows if not r.get('uncertain')]
    if bands:
        return max(bands, key=lambda band: band[1])
    if source_years is not None and not rows and not OPTIONAL.search(description):
        return source_years, source_years
    return None
