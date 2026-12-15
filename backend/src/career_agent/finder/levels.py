"""Posting evidence is independent of the account choosing a ceiling."""
import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Iterable

from ..experience import NUMBER, OPTIONAL, _YEARS, experience_evidence, year_bands

LEVELS = {'Internship': 1, 'Entry': 2, 'Associate': 3, 'Mid-Senior': 12, 'Director': None, 'Executive': None}
RANK = {level: i for i, level in enumerate(LEVELS)}


def highest(levels: Iterable[str]) -> str | None:
    return max((level for level in levels if level in LEVELS), key=RANK.__getitem__, default=None)


@dataclass(frozen=True)
class PostingLevel:
    level: str
    evidence: str
    people_manager: bool
    years: int | None

    @property
    def stated_level(self) -> str | None:
        """Numeric minima alone say nothing about the lowest level a user will accept."""
        return self.level if self.evidence.startswith(('site says ', 'title says ', 'posting says ')) else None

    def matches_selection(self, selected: set[str], title: str, targets: Iterable[str]) -> bool:
        """Use a ceiling for inferred title ranks and exact matches for explicit stages."""
        if not selected or not self.stated_level or self.level in selected:
            return True
        if self.level == 'Entry':
            return 'Associate' in selected
        if not self.evidence.startswith('title says ') or self.level == 'Internship':
            return False
        if re.search(r'\bmid[- ](?:level|senior)\b', title, re.I):
            return False
        if any(RANK[self.level] <= RANK[level] for level in selected):
            return True
        if self.level == 'Associate' and 'Entry' in selected:
            return True
        # A selected occupational title can carry different ranks at different employers.
        if selected <= {'Internship', 'Entry', 'Associate'} or re.search(r'\b(?:senior|sr|chief|vp|staff)\b', title, re.I):
            return False
        normalized = ' '.join(re.findall(r'\w+', title.casefold()))
        for target in targets:
            phrase = ' '.join(re.findall(r'\w+', target.casefold()))
            if not re.search(r'\b(?:head of \w+|executive director|(?:lead|principal) \w+)\b', phrase):
                continue
            if normalized == phrase or normalized.startswith(phrase + ' '):
                return True
        return False


def within_years_window(required_years: int | None, user_years: float | None, tolerance: float = 0) -> bool:
    """A minimum below the user's experience always fits. Missing evidence passes."""
    return required_years is None or user_years is None or required_years <= user_years + max(0, tolerance)


def management_evidence(text: str) -> None:
    """Retained for compatibility. Management language cannot disqualify a posting."""
    return None


_CHIEF = r'chief of (?!staff\b)\w+'
_TAGS = {
    'Internship': r'intern(?:ship)?',
    'Entry': r'entry(?: level)?|junior|early career|new grad(?:uate)?|graduate',
    'Associate': r'associate',
    'Mid-Senior': r'mid(?: senior)?|middle|senior|staff|principal|experienced|intermediate',
    'Director': r'director|head of',
    'Executive': rf'executive|vice president|[es]?vp|c level|{_CHIEF}',
}
_TAG = re.compile(r'\b(?:seniority|experience) level\s*:?\s*'
                  r'(mid[- ]senior|mid|entry|early[- ]career|junior|associate|internship|senior|director|executive)\b', re.I)
_STAFF_TIER = r'staff(?=[- ](?:level|(?:[\w-]+ ){0,3}(?:engineer|developer|architect|scientist|designer|(?:product|project|program) manager))\b)'
_TITLE = {
    'Internship': r'intern(?:ships?)?',
    'Entry': r'entry[- ]level|junior|jr|new[- ]grad(?:uate)?s?|early[- ]career',
    'Executive': (rf'executive director|{_CHIEF}|chief (?:\w+ ){{0,3}}officer|[es]?vp|'
                  r'vice[- ]president|president|ceo|cto|cfo|coo|cio|cmo'),
    'Director': r'director|head of',
    'Mid-Senior': (r'senior(?! living| care| services| citizens?)|sr|principal|'
                   rf'{_STAFF_TIER}|lead(?=\s+\w)(?! generation| gen\b| development)|mid[- ]level|mid[- ]senior|iii|iv'),
    'Associate': r'associate',
}
_STAFF_OCCUPATION = re.compile(
    r'\b(?:chief of staff|staff (?:accountant|nurse|assistant|pharmacist|attorney|writer|auditor|'
    r'therapist|physician|member|coordinator|technician|counsel|RN)|support staff)\b', re.I)
_SCOPE = re.compile(
    r'\b(?:(?:this|the) (?:role|position|opportunity) is (?:open at )?(?:an? )?|'
    r'(?:seeking|looking for|hiring) (?:an? |our )?|this is (?:an? )?)'
    rf'(director|head of|{_CHIEF}|vice president|vp|executive[- ]level|senior|mid[- ]level|'
    rf'{_STAFF_TIER}|principal|entry[- ]level|early[- ]career|junior)'
    r'(?! (?:stakeholders?|leadership|staff|leaders?|management|living|care|citizens?)\b)\b', re.I)


def _site_level(tag: str) -> str | None:
    normalized = re.sub(r'[-–—_/\s]+', ' ', tag.casefold()).strip().removesuffix(' level')
    return next((level for level, pattern in _TAGS.items() if re.fullmatch(pattern, normalized)), None)


def posting_level(job: object) -> PostingLevel:
    def field(name: str) -> Any:
        return job.get(name) if isinstance(job, dict) else getattr(job, name, None)

    return _infer(field('title') or '', field('description') or '', field('experience_years_min'),
                  field('site_seniority') or '')


def years_stage(years: int) -> str:
    return next(level for level in ('Entry', 'Associate', 'Mid-Senior', 'Director')
                if LEVELS[level] is None or years <= LEVELS[level])


_STRATEGY = re.compile(
    r'\b(?:own|define|set|direct) (?:the |our )?(?:company|enterprise|organi[sz]ation)[- ]wide '
    r'(?:(?:business|product|clinical|operational|financial|technology) )?(?:strategy|vision)\b', re.I)


def secondary_levels(job: object) -> Iterable[PostingLevel]:
    """Read the title and the stated role independently of the site's tag."""
    for name in ('title', 'description'):
        text = job.get(name) if isinstance(job, dict) else getattr(job, name, None)
        if text:
            evidence = _infer(text if name == 'title' else '', text if name == 'description' else '',
                              None, rank_only=True)
            if evidence.stated_level:
                yield evidence
            # Executive scope can dispute a junior tag. Managing people alone cannot.
            if name == 'description' and (scope := _STRATEGY.search(text)):
                if not re.search(r'\b(?:not|never|no) $', text[max(0, scope.start()-10):scope.start()], re.I):
                    yield PostingLevel('Director', 'posting says ' + scope[0], False, None)


@lru_cache(maxsize=2048)
def _infer(title: str, description: str, source_years: int | None, site_seniority: str = '',
           *, rank_only: bool = False) -> PostingLevel:
    band = None if rank_only else required_band(description, source_years)
    years = band[0] if band else None

    def result(level: str, evidence: str = '') -> PostingLevel:
        if band and band[0] != band[1]:
            span = f'{band[0]}–{band[1]} years required'
            evidence = f'{evidence} · {span}' if evidence else span
        elif not evidence and years is not None:
            unit = 'year' if years == 1 else 'years'
            evidence = f'{years} {unit} required'
        return PostingLevel(level, evidence, False, years)

    text = ' '.join(description.replace('*', '').split())
    ambiguous_staff = site_seniority.strip().casefold() == 'staff' and _STAFF_OCCUPATION.search(title)
    if not ambiguous_staff and (level := _site_level(site_seniority)):
        return result(level, f'site says {site_seniority}')
    if tag := _TAG.search(text):
        if level := _site_level(tag[1]):
            return result(level, f'posting says {tag[0]}')

    title = re.split(r'\b(?:assistant|support|coordinator) (?:to|for)\b|\breporting to\b', title, flags=re.I)[0]
    for level, pattern in _TITLE.items():
        if match := re.search(rf'\b(?:{pattern})\b', title, re.I):
            return result(level, f'title says {match[0]}')

    text = re.sub(r"\b(?:not|never|no|isn['’]t) (?:an? )?(?:senior|mid|staff|principal|director|executive)\b", '', text, flags=re.I)
    for match in _SCOPE.finditer(text):
        if re.search(r"\b(?:not|never|no|isn't|aren't)\s*$", text[:match.start()], re.I):
            continue
        if level := _site_level(match[1]):
            return result(level, f'posting says {match[0]}')
    if match := re.search(r'\b(director|executive)[- ]level (?:role|position|opportunity)\b', text, re.I):
        return result(match[1].title(), f'posting says {match[0]}')
    if match := re.search(r'\b(?:not (?:an? )?(?:entry[- ]level|junior)|no (?:entry[- ]level|junior) candidates|'
                          r'(?:senior|mid|staff|principal)[- ](?:level )?(?:role|position|individual contributor)|IC[5-9])\b',
                          text, re.I):
        return result('Mid-Senior', f'posting says {match[0]}')
    if match := re.search(r'\b(?:entry[- ]level|junior|early[- ]career) (?:role|position|opportunity)\b', text, re.I):
        return result('Entry', f'posting says {match[0]}')
    if years is None:
        return PostingLevel('Unknown', '', False, None)
    return result(years_stage(years))


_SOFT = re.compile(
    r"\b(?:up to|at most|no more than|maximum|or less|or fewer|or (?:\w+ )?equivalent|less than|not (?:strictly )?(?:required|necessary)|"
    r"optional|helpful|advantageous|ideal|would be|a bonus|an asset|a plus|nice to have|"
    r"(?:team|company|firm|organization) (?:with|has|brings)|"
    r"no (?:prior |work |professional )?experience|in lieu of|instead of|may substitute|can substitute)\b", re.I)
_DEGREE = re.compile(r"\b(?:degree|diploma|bachelor|master|doctorate|ph\.?d|[bm]\.?[as]|mba)\b", re.I)
_OR = re.compile(r'\bor\b(?!\s+more\b)', re.I)
_DURATION = re.compile(r'\b(?:years?|yrs?)\b', re.I)
_HISTORY = re.compile(
    r'\b(?:has|boasts|celebrating|backed by|built on|^with|^for)\s+'
    r'(?:(?:over|nearly|more than|almost|the past)\s+)?$', re.I)
_NON_ROLE = re.compile(
    r'\s*(?:old|ago|of age|in business(?! development| analysis| administration)|in operation|'
    r'of (?:combined|collective|history|innovation|excellence)|'
    r'combined|collective|round)\b', re.I)
_ROLE = re.compile(
    r"['’]?\s*(?:(?:of\s+)?(?:[\w/-]+\s+){0,6}experience\b|"
    r'as |in |with |\w+ing |required\b|minimum\b)', re.I)


def _role_duration(match: re.Match[str]) -> str:
    before = match.string[max(0, match.start() - 80):match.start()].split('\n')[-1]
    after = match.string[match.end():match.end() + 100]
    if re.search(r'[$£€]\s*$', before) or _NON_ROLE.match(after):
        return ''
    if (_HISTORY.search(before) and not re.search(r'\b(?:candidate|applicant|you)\b', before, re.I)
            and not re.match(r'[^.;\n]{0,70}\brequired\b', after, re.I)):
        return ''
    # An unqualified number alone should never infer a director-level requirement.
    if match[1].isdigit() and years_stage(int(match[1])) == 'Director':
        if not (_ROLE.match(after) or re.search(
                r'\b(?:experience|minimum(?: of)?|at least|requires?|required|you have|you bring)[: ]*$', before, re.I)):
            return ''
    return match[0]


def _qualification_text(description: str) -> str:
    # Finder stores whole years. Keep the lower whole year of fractional minima.
    description = re.sub(r'(?<=\d)\.\d+(?=(?:\s*(?:[-–—]|to)\s*\d+(?:\.\d+)?)?(?:\s*\+)?\s*(?:years?|yrs?)\b)',
                         '', description, flags=re.I)
    description = re.sub(rf'\bbetween\s+({NUMBER})\s+and\s+({NUMBER})(?=\s*(?:years?|yrs?)\b)',
                         r'\1-\2', description, flags=re.I)
    description = re.sub(rf'\b({NUMBER})\s+(?:years?|yrs?)\s*(?:to|[-–—])\s*({NUMBER})(?=\s*(?:years?|yrs?)\b)',
                         r'\1-\2', description, flags=re.I)
    description = _YEARS.sub(_role_duration, description)
    description = re.sub(r'^([ \t*•-]*)(?=\d+\s*\+\s*(?:years?|yrs?)\b)', r'\1Experience: ',
                         description, flags=re.I | re.M)
    description = re.sub(r'\bor equivalent(?: experience)?\s+and\s+(?=\d)', 'and ', description, flags=re.I)
    description = re.sub(r'^\s*(?:requirements|must[- ]haves?)\s*:', 'Required:', description, flags=re.I | re.M)
    description = re.sub(r'\b(?:optional|good to have|a plus|preferred skills and experience)\s*:\s*',
                         'Preferred:\n', description, flags=re.I)
    text = re.sub(r'\b(?:B\.?[AS]|M\.?[AS]|MBA)\b\.?(?=\s*(?:with|and|plus|\+|or|,|\d))',
                  lambda m: 'Bachelor' if m[0][0].lower() == 'b' else 'Master', description)
    text = re.sub(r"\b(bachelor|master|doctorate|ph\.?d)(?:['’]s)?(?: degree)?\s*(?:with|and|plus|\+)\s*(?=\d)",
                  r'\1 experience: ', text, flags=re.I)
    text = re.sub(r'(?:\(|,\s*|\band\s+|\bwith\s+)(?:an? )?(?:MBA|degree|certification|licen[cs]e|'
                  r"bachelor['’]s(?: degree)?|master['’]s(?: degree)?) (?:strongly )?preferred\b\)?",
                  '', text, flags=re.I)
    text = re.sub(r'\((?![^()\n]*\b(?:years?|yrs?)\b)[^()\n]{1,80}\b(?:experience|skills?|knowledge|background|certification)'
                  r'\s+(?:(?:is|are|strongly) )?(?:a plus|preferred|desirable|helpful)\s*\)', '', text, flags=re.I)
    # Keep qualifiers local even when the shared parser returns a whole line as its quote.
    text = re.sub(r'(?<=required)(?:,|\s+and)\s+|;\s*|(?<!yrs)(?<!yr)\.\s+(?=[A-Z0-9])|'
                  r',\s*(?=[^\d,.;\n]{1,50}\bexperience (?:strongly )?preferred\b)|'
                  r'[,(]\s*(?=(?:ideally|preferably)\b)|'
                  r'[,(]\s*(?=\d+\+?\s*(?:years?|yrs?)[^,.;\n]{0,60}\b(?:preferred|required)\b)',
                  '\n', text, flags=re.I)
    return re.sub(r'\s+or\s+', ' or ', text, flags=re.I)


def _alternative_floor(routes: list[str]) -> tuple[int, int] | None:
    floors = []
    for route in routes:
        parts = route.strip(' ,').split(',')
        if not all(_DEGREE.search(part) and _DURATION.search(part) for part in parts):
            parts = [route]
        for part in parts:
            bands = list(year_bands(part.strip(' ,')))
            if not bands:
                return None
            floors.append(max(bands))
    return min(floors)


def required_band(description: str, source_years: int | None = None) -> tuple[int, int] | None:
    """Use the strongest definite floor across independent requirements."""
    text = _qualification_text(description)
    bands: list[tuple[int, int]] = []
    education_routes: dict[str, tuple[int, int]] = {}
    degree_without_floor = any(
        _DEGREE.search(line) and re.search(r'\bno (?:prior )?experience\b', line, re.I)
        and not OPTIONAL.search(line) for line in text.splitlines()
    )
    for row in experience_evidence({'description': text}, for_finder=True):
        quote = row['quote']
        if _SOFT.search(quote) or OPTIONAL.search(quote):
            continue
        routes = _OR.split(quote)
        band = (row['years'], row['upper'])
        if len(routes) > 1 and all(_DURATION.search(r) or _DEGREE.search(r) for r in routes):
            alternative = _alternative_floor(routes)
            if alternative is None:
                continue
            band = alternative
        elif row.get('uncertain'):
            continue
        if _DEGREE.search(quote):
            # Within one degree path, specialty years can be a subset of the total.
            education_routes[quote] = max(band, education_routes.get(quote, band))
        else:
            bands.append(band)
    if education_routes and not degree_without_floor:
        bands.append(min(education_routes.values()))
    if bands:
        return max(bands)
    if (source_years is not None and years_stage(source_years) != 'Director'
            and not (_DURATION.search(description) or OPTIONAL.search(text) or _SOFT.search(text))):
        return source_years, source_years
    return None
