"""Finder preferences and country-specific eligibility evidence."""
import json
import re
from collections import defaultdict
from functools import lru_cache

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from ..ats_locations import label_country
from ..career_interview import known_values
from ..profile_facts import profile_facts
from ..profile_import import US_CODES
from ..profile_projection import country_name, usable
from ..store import Store
from .rule_profile import Profile


class WorkAuthorization(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    authorized: bool | None = None
    citizen: bool | None = None
    needs_sponsorship: bool | None = None
    can_meet_clearance: bool | None = None


def _consensus(values: set[bool]) -> bool | None:
    return next(iter(values)) if len(values) == 1 else None


class FinderPreferences(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    can_meet_clearance: bool | None = None
    rule_profile: Profile | None = None
    work_authorization: dict[str, WorkAuthorization] = Field(default_factory=dict)
    career_goals: list[str] = Field(default_factory=list)
    behavioral_preferences: list[str] = Field(default_factory=list)

    @field_validator('work_authorization')
    @classmethod
    def normalize_countries(cls, countries: dict[str, WorkAuthorization]) -> dict[str, WorkAuthorization]:
        normalized = {}
        citizenship: dict[str, set[bool]] = defaultdict(set)
        for key, auth in countries.items():
            country = country_name(key).casefold()
            if auth.citizen is not None:
                citizenship[country].add(auth.citizen)
            normalized[country] = auth.model_copy(update={'citizen': _consensus(citizenship[country])})
        return normalized


def _citizenship(facts: list[dict]) -> dict[str, bool | None]:
    confirmations: dict[str, set[bool]] = defaultdict(set)
    for fact in facts:
        if fact['source_kind'] not in ('user_edit', 'interview') or not usable(fact):
            continue
        key, value = fact['key'], fact['value']
        if key.startswith('application.citizenship.') and type(value) is bool:
            country = country_name(key.removeprefix('application.citizenship.')).casefold()
            if country:
                confirmations[country].add(value)
        elif key.startswith('application.answers.') and isinstance(value, str):
            question = ' '.join(key.removeprefix('application.answers.').casefold().split())
            question = question.replace('u.s.a.', 'usa').replace('u.s.', 'us').rstrip(' ?')
            if question in ('are you a us citizen', 'are you a usa citizen',
                            'are you a united states citizen', 'are you a citizen of the united states'):
                answer = value.strip().casefold()
                if answer in ('yes', 'no'):
                    confirmations['united states'].add(answer == 'yes')
    return {country: _consensus(values) for country, values in confirmations.items()}


def private_preferences(store: Store, scope: str) -> FinderPreferences | None:
    owner = store.get('', 'workspace', 'private_profile')
    if scope != (owner['scope'] if owner else 'local-candidate'):
        return None
    path = store.app_path.parent / 'finder-preferences.json'
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        if isinstance(data, dict) and 'criteria' in data:
            return FinderPreferences(rule_profile=Profile.model_validate(data['criteria']))
        return FinderPreferences.model_validate(data)
    except FileNotFoundError:
        return None
    except (ValidationError, UnicodeError, json.JSONDecodeError):
        raise ValueError('Invalid finder-preferences.json. Check the documented Finder preferences format.') from None


def load_preferences(store: Store, scope: str) -> FinderPreferences:
    facts = profile_facts(store, scope)
    prefs = private_preferences(store, scope) or _fact_preferences(known_values(facts))
    for country, citizen in _citizenship(facts).items():
        prefs.work_authorization.setdefault(country, WorkAuthorization()).citizen = citizen
    return prefs


def _fact_preferences(values: dict) -> FinderPreferences:
    countries = {}
    fields = {'work_authorization': 'authorized', 'visa_sponsorship': 'needs_sponsorship',
              'can_meet_clearance': 'can_meet_clearance'}
    for key, value in values.items():
        category, _, field = key.partition('.')
        name, _, country = field.partition('.')
        if category == 'application' and country and name in fields and type(value) is bool:
            countries.setdefault(country_name(country).casefold(), {})[fields[name]] = value

    def preferences(*keys):
        result = []
        for key in keys:
            value = values.get(key, [])
            result.extend(v for v in (value if isinstance(value, list) else [value]) if isinstance(v, str))
        return result

    clearance = values.get('application.can_meet_clearance')
    return FinderPreferences(work_authorization=countries, can_meet_clearance=clearance if type(clearance) is bool else None,
        career_goals=preferences('criteria.career_goals', 'criteria.target_roles', 'criteria.industries'),
        behavioral_preferences=preferences('criteria.behavioral_preferences', 'criteria.company_sizes'))


# Match mandatory language. A preference, negation or alternative status is insufficient for a veto.
US = r'(?:us|usa|united states(?: of america)?)'
CLEARANCE = (rf'(?:(?:{US}|active|current|federal|government|dod|security|top[- ]secret|secret|ts/sci) ){{1,6}}clearance'
             r'|(?:active )?ts/sci(?: clearance)?')
REQUIRED = r'(?:(?:is|are) )?(?:required|mandatory|necessary)\b'
OBTAIN = r'(?:obtain|maintain|obtain and maintain)'
CLEARANCE_REQUIRED = re.compile(
    rf'\b(?:must (?:have|hold|possess|{OBTAIN}|be able to {OBTAIN}|be eligible (?:for|to {OBTAIN}))|'
    rf'requires?|ability to {OBTAIN}) (?:an? |the )?(?:{CLEARANCE})\b|'
    rf'\b(?:{CLEARANCE})\s*[:–-]?\s*{REQUIRED}', re.I)
ALTERNATIVE_STATUS = re.compile(r'(?:\bor |/)\s*(?:(?:be|hold|have|possess) )?(?:an? |lawful |legal |US )*(?:permanent residen|green card|work permit|visa)', re.I)
NO_SPONSOR = re.compile(
    r"\b(?:without (?:the need for )?(?:employer |visa )?sponsorship|no (?:visa |employment )?sponsorship|"
    r"(?:visa )?sponsorship (?:is )?(?:not (?:available|provided|offered)|unavailable)|"
    r"(?:cannot|can't|unable to|will not|do not|does not) (?:provide |offer )?(?:visa )?sponsorship|"
    r"(?:cannot|can't|unable to|will not|do not|does not) sponsor(?=\s*(?:$|visas?\b|work visas?\b|"
    r"candidates\b|applicants\b|employment\b)))\b", re.I)
SPONSOR_OFFERED = re.compile(r'^\s*(?:(?:we (?:offer|provide)|this (?:role|position) offers) (?:visa )?sponsorship|'
                             r'(?:visa )?sponsorship (?:is )?available)(?: for this (?:role|position))?\s*$', re.I)
AUTH_REQUIRED = re.compile(r'\bmust (?:already )?be (?:legally )?authori[sz]ed to work\b', re.I)
COUNTRY_ALIASES = {'united states': US, 'canada': 'canada|canadian', 'united kingdom': 'uk|british|united kingdom'}


@lru_cache(maxsize=64)
def citizenship_requirement(country):
    names = COUNTRY_ALIASES.get(country, re.escape(country))
    citizen = rf'(?:(?:{names}) citizen(?:ship|s)?|citizen of (?:the )?(?:{names}))'
    return re.compile(rf'\b(?:must (?:be|hold|have)|requires?|only open to|limited to) (?:an? )?{citizen}\b|'
                      rf'\b{citizen}\s*[-:]?\s*(?:only|{REQUIRED})', re.I)


def work_country(location):
    countries = set()
    for site in re.split(r'[;|/]', location):
        site = re.sub(r'^remote\b[ ,:-]*(?:in (?:the )?)?', '', site.strip(), flags=re.I)
        if not site:
            continue
        parts = [p.strip() for p in site.split(',')]
        country = label_country(site)
        if not country and len(parts) > 1:
            # Employer feeds commonly append a country or a two-letter US state to a city.
            tail = parts[-1]
            if tail in US_CODES and label_country(parts[0]) == 'United States':
                country = 'United States'
            elif label_country(tail).casefold() == country_name(tail).casefold():
                country = label_country(tail)
        countries.add(country.casefold())
    return countries.pop() if len(countries) == 1 else ''


def mandatory(pattern, clause):
    match = pattern.search(clause)
    if not match:
        return False
    prefix = clause[:match.start()]
    return not re.search(r"\b(?:may|might|could|no|not|never|doesn't|don't)(?: need to| need| have to)?\s*$"
                         r"|\bno [^,;]{1,50} or $", prefix, re.I)


def eligibility(job, preferences, profile=None):
    """Return a veto reason and whether the posting leaves eligibility unverified."""
    country = work_country(job.location)
    local = preferences.work_authorization.get(country, WorkAuthorization())
    checks = []
    clearance = local.can_meet_clearance if local.can_meet_clearance is not None else preferences.can_meet_clearance
    # Preserve U.S. as a token when splitting posting clauses.
    text = re.sub(r'\bU\.S\.(?:A\.)?', 'US', job.title + '\n' + job.description, flags=re.I)
    for clause in re.split(r'[.;!\n]', text):
        if not (profile and profile.clearance) and mandatory(CLEARANCE_REQUIRED, clause):
            checks.append((clearance, 'requires security clearance'))
        if profile and profile.work_authorization:
            continue
        for name in preferences.work_authorization.keys() | COUNTRY_ALIASES.keys():
            if mandatory(citizenship_requirement(name), clause):
                matched = preferences.work_authorization.get(name, WorkAuthorization())
                citizen = None if ALTERNATIVE_STATUS.search(clause) else matched.citizen
                checks.append((citizen, 'requires citizenship the candidate does not have'))
        authorization = local
        if match := re.search(r'\bwork in (?:the )?([\w -]+)', clause, re.I):
            place = re.split(r'\s+(?:without|with|and|for|at|on)\b', match[1], maxsplit=1, flags=re.I)[0]
            authorization = preferences.work_authorization.get(country_name(place).casefold(), WorkAuthorization())
        if NO_SPONSOR.search(clause) and not re.search(r'with or without|no (?:visa )?sponsorship (?:is )?required', clause, re.I):
            needs = authorization.needs_sponsorship
            checks.append((None if needs is None else not needs, 'requires visa sponsorship'))
        elif SPONSOR_OFFERED.fullmatch(clause):
            checks.append((True, 'requires visa sponsorship'))
        if mandatory(AUTH_REQUIRED, clause):
            checks.append((authorization.authorized, 'requires work authorization'))
    reason = next((reason for met, reason in checks if met is False), None)
    return reason, not checks or any(met is None for met, _ in checks)
