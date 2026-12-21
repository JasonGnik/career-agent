"""Compare extracted facts with one person's choices. Smaller rank tuples sort first."""
import re
import unicodedata
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, JsonValue

from ..profile_import import STATE_ABBREVIATIONS
from .affinity import affinity
from .job_key import company_slug
from .qualifications import management_gap, skill_fit
from .rule_profile import BUCKETS, TRAVEL_LIMITS, CLEARANCES, DEGREES, LEVELS, Profile, place_title

if TYPE_CHECKING:
    from .facts import JobFacts


class Reason(BaseModel):
    rule: str
    fact: JsonValue
    setting: JsonValue
    action: Literal['keep', 'cut', 'rank']


class Decision(BaseModel):
    rank: tuple[float, ...]
    reasons: list[Reason]
    location_tier: int | None = None

    @property
    def cut(self) -> Reason | None:
        return next((r for r in self.reasons if r.action == 'cut'), None)

    @property
    def keep(self) -> bool:
        return self.cut is None


def _family(job: 'JobFacts', profile: Profile) -> tuple[str, set[str]]:
    matches = set(job.families)
    if not matches:
        return 'unknown', set()
    for stance in ('wanted', 'nearby', 'excluded'):
        if chosen := matches.intersection(getattr(profile.families, stance)):
            return stance, chosen
    return 'unlisted', matches


def _authorization(job: 'JobFacts', profile: Profile) -> bool:
    auth = profile.work_authorization
    if not auth:
        return True
    if auth.needs_sponsorship and job.sponsorship is False:
        return False
    if job.authorization_required and auth.status == 'no_us_authorization':
        return False
    if job.citizen_required and auth.status != 'us_citizen':
        return job.permanent_resident_ok and auth.status == 'us_permanent_resident'
    return True


def _level_distance(job: 'JobFacts', profile: Profile) -> float:
    if not job.level or not profile.years:
        return (len(LEVELS) - 1) / 2
    # Career stages are approximate and only influence an explicitly selected tie-breaker.
    target = sum(profile.years.experience >= boundary for boundary in (0.5, 2, 4, 10, 15))
    return abs(LEVELS.index(job.level) - target)


STATES = {name.casefold(): code.casefold() for name, code in STATE_ABBREVIATIONS.items()}
STATES.update({code: code for code in STATES.values()})


def _city_words(text: str) -> str:
    text = unicodedata.normalize('NFKD', text.casefold())
    text = ''.join(c for c in text if not unicodedata.combining(c))
    return ' '.join(re.findall(r'\w+', text))


def _matches_city(city: str, site: str) -> bool:
    name, _, region = city.partition(',')
    city_words = _city_words(name)
    if not city_words:
        return False
    region = _city_words(region)
    for label in re.split(r'[;/|\n]|(?<![,\s])\s+(?:[Oo]r|(?i:and)|&)\s+', site):
        words = _city_words(label)
        if f' {city_words} ' not in f' {words} ':
            continue
        if not region or f' {city_words} {region} ' in f' {words} ':
            return True
        # A city-only listing can match a qualified choice. Respect explicit state conflicts.
        suffix = words.partition(city_words)[2].strip()
        if not suffix or suffix in ('hybrid', 'on site', 'onsite', 'united states', 'us', 'usa'):
            return True
        if region in STATES and any(code == STATES[region] and (suffix + ' ').startswith(state + ' ')
                                    for state, code in STATES.items()):
            return True
    return False


def _places(job: 'JobFacts', tiers: list[list[str]]) -> list[str]:
    places = list(job.places)
    if job.mode == 'remote' or not job.site:
        return places
    cities = [key for tier in tiers for key in tier if key.startswith('city:')]
    matches = [key for key in cities if _matches_city(place_title(key), job.site)]
    if matches:
        return [key for key in places if key != 'other'] + matches
    if cities and not places and _city_words(job.site) not in (
            '', 'unknown', 'not yet determined', 'tbd', 'us', 'usa', 'united states'):
        return ['other']
    return places


def evaluate(job: 'JobFacts', profile: Profile, *, target_title: str | None = None) -> Decision:
    reasons = []

    def check(rule, fact, setting, cut):
        if isinstance(setting, BaseModel):
            setting = setting.model_dump()
        reasons.append(Reason(rule=rule, fact=fact, setting=setting, action='cut' if cut else 'keep'))

    check('skip', list(job.history), profile.skip, set(job.history).intersection(profile.skip))
    company = company_slug(job.company) or job.company.strip().casefold()
    check('excluded_companies', job.company, profile.excluded_companies,
          company and any((company_slug(name) or name.casefold()) == company for name in profile.excluded_companies))

    tiers = profile.locations.tiers
    sites = _places(job, tiers)
    tier = next((i for i, places in enumerate(tiers)
                 if ('anywhere' in places and job.mode != 'remote') or set(sites).intersection(places)), None)
    check('locations', sites, tiers, tiers and sites and tier is None)
    check('work_modes', job.mode, profile.work_modes, job.mode and job.mode not in profile.work_modes)

    stance, families = _family(job, profile)
    family_fact = {'matched': list(job.families), 'stance': stance}
    if target_title and stance == 'unknown':
        stance = 'wanted'
        family_fact.update(stance=stance, target_title=target_title)
    family_rank = {'wanted': 0, 'nearby': 1, 'unlisted': 3, 'unknown': 3, 'excluded': 5}[stance]
    if stance == 'unlisted' and (match := affinity(families, profile.families)):
        family_fact['affinity'] = match
        family_rank = {'close': 2, 'related': 3, 'far': 4}[match['tier']]
    check('families', family_fact, profile.families, stance == 'excluded')
    limits = {limit.family: limit.max_level for limit in profile.levels.family_limits}
    over_limit = job.level and families and all(
        family in limits and LEVELS.index(job.level) > LEVELS.index(limits[family]) for family in families
    )
    check('levels', job.level, profile.levels, job.level and (job.level not in profile.levels.keep or over_limit))

    years = profile.years
    ask = job.years[int(years.read_range_as == 'high_end')] if job.years and years else None
    check('years', {'range': list(job.years) if job.years else None, 'ask': ask}, years,
          ask is not None and ask > years.experience + years.stretch)

    travel = profile.travel
    percent = job.travel[0] if job.travel else None
    bucket = sum(percent > bound for bound in TRAVEL_LIMITS[:-1]) if percent is not None else None
    check('travel', {'percent': percent, 'bucket': BUCKETS[bucket] if bucket is not None else None}, travel,
          bucket is not None and bucket > BUCKETS.index(travel.cut_above))
    preferred = BUCKETS.index(travel.rank_lower_above)
    # The preferred limit separates normal travel from a penalty, with unknown travel between.
    if bucket is None:
        travel_rank = preferred + 0.5
    else:
        travel_rank = bucket + int(bucket > preferred)
    minimum = profile.pay.minimum_annual_usd
    check('pay', job.pay, minimum, job.pay is not None and job.pay < minimum)
    check('work_authorization', {
        'citizen_required': job.citizen_required, 'permanent_resident_ok': job.permanent_resident_ok,
        'permit_required': job.authorization_required, 'sponsorship': job.sponsorship,
    }, profile.work_authorization, not _authorization(job, profile))

    clearance = profile.clearance
    check('clearance', {'required': job.clearance, 'can_obtain': job.clearance_sponsored}, clearance,
          clearance and job.clearance and not clearance.will_obtain
          and CLEARANCES.index(job.clearance) > CLEARANCES.index(clearance.held))
    degree = profile.degree
    check('degree', {'required': job.degree, 'equivalent_experience': job.equivalent_experience}, degree,
          degree and job.degree and DEGREES.index(job.degree) > DEGREES.index(degree.held)
          and not (degree.equivalent_experience_ok and job.equivalent_experience))

    accepted = set(profile.employment_types)
    if 'temporary' in accepted:
        accepted.add('contract')
    check('employment_types', job.employment_type, profile.employment_types,
          job.employment_type and job.employment_type not in accepted)
    days = int(profile.posting_age[1:]) if profile.posting_age != 'any' else None
    check('posting_age', job.age_days, profile.posting_age,
          job.age_days is not None and days is not None and job.age_days > days)

    ranks = {
        'family_stance': family_rank,
        'location_tier': tier if tier is not None else len(tiers),
        'less_travel': travel_rank,
        'newer_posting': job.age_days if job.age_days is not None else (days or 60) / 2,
        'higher_pay': -job.pay if job.pay is not None else -(minimum + 500000) / 2,
        'sponsorship_offered': {True: 0, None: 1, False: 2}[job.sponsorship],
        'level_fit': _level_distance(job, profile),
    }
    order = profile.ranking.order.copy()
    skills = profile.skills + profile.domains
    fit_keys = []
    if profile.management_experience is not None:
        ranks['management_fit'] = management_gap(job.management, profile.management_experience)
        fit_keys.append('management_fit')
    if years:
        ideal = max((r.low for r in job.year_requirements if r.preferred), default=0)
        gap = 1 if ask is None else 0 if ask <= years.experience else 1 + ask - years.experience
        ranks['years_fit'] = gap + max(0, ideal - max(ask or 0, years.experience)) / 2
    if skills:
        fit = skill_fit(job.required_skills, skills)
        if years:
            # Cap the credit so a long list of matches cannot erase a large experience gap.
            ranks['qualification_fit'] = max(-3, fit) + ranks['years_fit']
            fit_keys.extend(['qualification_fit', 'years_fit'])
        ranks['skill_fit'] = fit
        fit_keys.append('skill_fit')
    elif years:
        if len(order) > 1 and order[-1] == 'newer_posting':
            order.insert(-1, 'years_fit')
        else:
            order.append('years_fit')
    position = order.index('family_stance') + 1 if 'family_stance' in order else len(order)
    order[position:position] = fit_keys
    for position, name in enumerate(order):
        reasons.append(Reason(rule=name, fact=ranks[name], setting={'position': position}, action='rank'))
    return Decision(rank=tuple(ranks[key] for key in order), reasons=reasons, location_tier=tier)
