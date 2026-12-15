"""Compare explicit posting evidence with Finder selections. None keeps a job for review."""
import re
from dataclasses import dataclass, replace

from ..ats_locations import label_country
from ..profile_import import STATE_ABBREVIATIONS, US_CODES
from ..profile_projection import country_name
from .duties import duties
from .criteria import OFFICE_DAYS, Criteria, JobRecord, level_conflict
from .preferences import (
    ALTERNATIVE_STATUS, AUTH_REQUIRED, CLEARANCE_REQUIRED, COUNTRY_ALIASES, NO_SPONSOR,
    SPONSOR_OFFERED, FinderPreferences, WorkAuthorization, citizenship_requirement, mandatory,
)
from .salary import stated_maximum

Check = tuple[bool | None, str]
US = 'united states'
STATES = {name.lower(): code for name, code in STATE_ABBREVIATIONS.items()}
STATE_ZIP = re.compile(r'\b(' + '|'.join([*STATES, *(code.lower() for code in US_CODES)])
                       + r')(?:\s+|,\s*)\d{5}(?:-\d{4})?\b')
METROS = {
    'NY': 'new york|new york city|nyc|manhattan|brooklyn',
    'CA': 'san francisco|sf|bay area|sf bay area|san francisco bay area|silicon valley|'
          'oakland|san jose|palo alto|mountain view|sunnyvale|menlo park|redwood city',
    'DC': 'washington dc|washington, dc|district of columbia|dc metro',
    'WA': 'seattle|bellevue|redmond',
    'MA': 'boston|cambridge, ma|somerville, ma|waltham, ma',
    'TX': 'austin',
    'IL': 'chicago',
    'CO': 'denver',
    'GA': 'atlanta',
    'PA': 'philadelphia',
    'MN': 'minneapolis',
}
CITIES = {alias: (names.split('|')[0], state)
          for state, names in METROS.items() for alias in names.split('|')}
CITIES.update({city: (city, state) for city, state in {
    'los angeles': 'CA', 'san diego': 'CA', 'dallas': 'TX', 'houston': 'TX',
    'miami': 'FL', 'portland': 'OR', 'phoenix': 'AZ', 'raleigh': 'NC',
}.items()})
# Keep ISO identifiers alongside the regions we already compare by name.
ISO_REGIONS = {
    'north america': {'us': US, 'ca': 'canada', 'mx': 'mexico'},
    'europe': {
        'gb': 'united kingdom', 'ie': 'ireland', 'fr': 'france', 'de': 'germany', 'nl': 'netherlands',
        'es': 'spain', 'pt': 'portugal', 'pl': 'poland', 'it': 'italy', 'se': 'sweden',
        'ch': 'switzerland', 'at': 'austria', 'dk': 'denmark', 'be': 'belgium', 'fi': 'finland',
        'no': 'norway', 'ee': 'estonia', 'ro': 'romania', 'hu': 'hungary', 'cz': 'czechia',
        'ua': 'ukraine', 'hr': 'croatia', 'gr': 'greece', 'bg': 'bulgaria', 'rs': 'serbia',
        'lt': 'lithuania', 'lv': 'latvia',
    },
    'apac': {
        'au': 'australia', 'in': 'india', 'sg': 'singapore', 'jp': 'japan', 'nz': 'new zealand',
        'cn': 'china', 'hk': 'hong kong', 'ph': 'philippines', 'vn': 'vietnam', 'id': 'indonesia',
        'th': 'thailand', 'my': 'malaysia', 'kr': 'south korea', 'tw': 'taiwan',
    },
    'latam': {'mx': 'mexico', 'br': 'brazil', 'ar': 'argentina', 'co': 'colombia',
              'cl': 'chile', 'pe': 'peru', 'uy': 'uruguay', 'cr': 'costa rica'},
}
ISO_COUNTRIES = {code: name for region in ISO_REGIONS.values() for code, name in region.items()}
ISO_COUNTRIES.update(il='israel', za='south africa', eg='egypt', ae='united arab emirates', ng='nigeria')
# Keep dependent territories distinct from both a nationwide offer and a foreign location.
TERRITORIES = {
    'pr': ('puerto rico', US), 'gu': ('guam', US), 'vi': ('us virgin islands', US),
    'as': ('american samoa', US), 'mp': ('northern mariana islands', US),
    'gi': ('gibraltar', 'united kingdom'), 'bm': ('bermuda', 'united kingdom'),
    'gp': ('guadeloupe', 'france'), 're': ('réunion', 'france'), 'mq': ('martinique', 'france'),
}
ISO_COUNTRIES.update({code: name for code, (name, _) in TERRITORIES.items()})
PARENT = {name: parent for name, parent in TERRITORIES.values()}
REGIONS = {name: set(region.values()) for name, region in ISO_REGIONS.items()}
REGIONS['european union'] = REGIONS['europe'] - {
    'united kingdom', 'switzerland', 'norway', 'ukraine', 'serbia'}
REGIONS['south america'] = REGIONS['latam'] - {'mexico', 'costa rica'}
REGIONS['asia'] = (REGIONS['apac'] - {'australia', 'new zealand'}) | {'israel', 'united arab emirates'}
REGIONS['americas'] = REGIONS['north america'] | REGIONS['latam']
REGIONS['emea'] = REGIONS['europe'] | {'israel', 'south africa', 'egypt', 'united arab emirates', 'nigeria'}
COUNTRIES = set().union(*REGIONS.values())
COUNTRY_ALIASES_GEO = {'gb': 'united kingdom', 'great britain': 'united kingdom', 'england': 'united kingdom',
                       'scotland': 'united kingdom', 'wales': 'united kingdom', 'uae': 'united arab emirates'}
COUNTRY_SUFFIXES = {'ca': 'canada', 'de': 'germany', 'in': 'india', 'fr': 'france', 'es': 'spain',
                    'au': 'australia', 'br': 'brazil', 'nl': 'netherlands', 'sg': 'singapore'}
REGION_ALIASES = {'eu': 'european union', 'latin america': 'latam', 'asia pacific': 'apac', 'asia-pacific': 'apac'}
INTERNATIONAL = {
    city: country for country, cities in {
        'canada': 'toronto|vancouver|montreal|montréal|ottawa|calgary|edmonton|waterloo',
        'united kingdom': 'london|edinburgh|manchester|bristol|belfast',
        'australia': 'sydney|melbourne|brisbane|perth',
        'ireland': 'dublin', 'germany': 'munich|münchen|berlin|hamburg|frankfurt',
        'france': 'paris|lyon', 'india': 'bangalore|bengaluru|hyderabad|pune|mumbai|delhi|gurgaon|chennai',
        'spain': 'madrid|barcelona', 'poland': 'warsaw|krakow', 'mexico': 'mexico city|guadalajara',
        'brazil': 'são paulo|sao paulo', 'philippines': 'manila', 'japan': 'tokyo',
        'south africa': 'cape town|johannesburg', 'netherlands': 'amsterdam', 'portugal': 'lisbon',
    }.items() for city in cities.split('|')
}
PROVINCES = {
    name: country for country, names in {
        'canada': 'ontario|on|british columbia|bc|alberta|ab|quebec|québec|qc|manitoba|nova scotia',
        'australia': 'nsw|new south wales|victoria|vic|queensland|qld',
        'india': 'karnataka|maharashtra|telangana|tamil nadu|haryana',
    }.items() for name in names.split('|')
}


@dataclass(frozen=True)
class Place:
    country: str = ''
    state: str = ''
    city: str = ''
    region: str = ''


def _country(token: str) -> str:
    name = COUNTRY_ALIASES_GEO.get(token, country_name(token).lower())
    if token in TERRITORIES:
        return ISO_COUNTRIES[token]
    return name if name in COUNTRIES or name in PARENT else ''


def _state(token: str) -> str:
    return STATES.get(token, token.upper() if token.upper() in US_CODES else '')


def _place(parts: list[str]) -> Place:
    country = _country(parts[-1])
    if country:
        parts = parts[:-1]
    if not parts:
        return Place(country)
    name = parts[0]
    if name in ('worldwide', 'anywhere', 'global', 'world'):
        return Place(region='world')
    region = REGION_ALIASES.get(name, name)
    if region in REGIONS:
        return Place(region=region)
    if name in ('unknown', 'unspecified', 'multiple locations', 'various locations', 'tbd'):
        return Place()
    if (not country and len(parts) > 1 and name in INTERNATIONAL
            and INTERNATIONAL[name] == COUNTRY_SUFFIXES.get(parts[-1])):
        return Place(INTERNATIONAL[name], city=name)
    if not country and name in PROVINCES and len(name) > 3:
        return Place(PROVINCES[name])
    if len(parts) > 1 and parts[-1] in PROVINCES:
        return Place(country or PROVINCES[parts[-1]], city=name)
    state = _state(parts[-1])
    if len(parts) > 1 and state and country in ('', US):
        metro = CITIES.get(f'{name}, {state.lower()}') or CITIES.get(name)
        return Place(US, state, metro[0] if metro and metro[1] == state else name)
    if name in CITIES and country in ('', US):
        city, state = CITIES[name]
        return Place(US, state, city)
    if state and (country == US or not country and name not in ('ar', 'co', 'ca', 'in', 'de', 'or', 'georgia')):
        return Place(US, state)
    return Place(country or INTERNATIONAL.get(name) or label_country(name).lower(), city=name)


def _sites(text: str, codes: tuple[str, ...] = ()) -> list[Place]:
    """Consume city, subdivision and country together before reading the next office."""
    text = text.lower().replace('.', '')
    text = re.sub(r'\b(?:(?:work )?from )?anywhere (?:in|within)\b', '', text)
    text = re.sub(r'\s*\((?:(?:eastern|central|mountain|pacific) time|[ecmp][ds]?t|ce[st]+|gmt|bst)\)', '', text)
    text = re.sub(r'\b(united kingdom|united states)\s*\((?:uk|us|usa)\)', r'\1', text)
    text = re.sub(r'\b(?:fully remote|no remote|not remote|remote|hybrid|on[- ]?site|in[- ]office|work from home|'
                  r'only|based|within|greater|the|100% remote)\b', ' ', text)
    text = re.sub(r'(?<!bay )\b(?:metropolitan area|metro area|metro|area)\b', '', text)
    sites = []
    for group in re.split(r'[;/|\n]|\s+(?:or|and|&)\s+', text):
        group = re.sub(r'^(?:in |from )', '', group.strip(' ·,:()-–—'))
        group = re.sub(r'^(?:us|usa|united states)\s*[-:]\s*', '', group)
        # Strip street and ZIP components only around a recognized US state.
        group, addresses = STATE_ZIP.subn(r'\1', group)
        if addresses:
            group = re.sub(r'\s+(united states(?: of america)?|usa?)$', r', \1', group)
            group = re.sub(r'^\d+\s+[^,]+,\s*(?:(?:suite|ste|unit|floor|#)[^,]*,\s*)?', '', group)
        parts = [' '.join(p.split()).strip(' :()-–—') for p in group.split(',')]
        parts = [part for part in parts if part]
        if _state(group) and (addresses or set(codes) == {'us'}):
            sites.append(Place(US, _state(group)))
            continue
        if group in codes:
            continue
        # A country code appended by the feed can also be a US state code.
        if group in COUNTRY_SUFFIXES and any(site.country == COUNTRY_SUFFIXES[group] for site in sites):
            continue
        if (len(parts) > 1 and all(_state(p) for p in parts)
                and ', '.join(parts) not in CITIES and parts[0] not in CITIES):
            sites.extend(Place(US, _state(p)) for p in parts)
            continue
        while parts:
            name = parts.pop(0)
            if country := _country(name):
                sites.append(Place(country))
                continue
            pair = [name]
            city, _, code = name.rpartition(' ')
            if city and (code.upper() in US_CODES or code in PROVINCES) and name not in STATES:
                pair = [city, code]
            elif parts and (_state(parts[0]) or parts[0] in PROVINCES) and (
                    not _state(name) or name in CITIES or name == 'washington'):
                pair.append(parts.pop(0))
            elif (len(parts) > 1 and _country(parts[1]) and not _country(parts[0])
                  and parts[0] not in CITIES and parts[0] not in INTERNATIONAL):
                pair.append(parts.pop(0))
            if parts and _country(parts[0]):
                pair.append(parts.pop(0))
            if len(pair) == 2 and pair[1] in codes and 'us' not in codes and pair[0] not in CITIES and not addresses:
                sites.append(Place(ISO_COUNTRIES.get(pair[1], pair[1]), city=pair[0]))
            else:
                sites.append(_place(pair))
    return sites


def _posting_sites(location: str, codes: tuple[str, ...]) -> list[Place]:
    sites = _sites(location, codes)
    # A country appended to an office isn't a second, nationwide option.
    detailed = {s.country for s in sites if s.country and (s.city or s.state)}
    sites = [s for s in sites if s.country not in detailed or s.city or s.state]
    if codes:
        # A parent country added by a feed does not widen a territory restriction.
        parents = {PARENT[s.country] for s in sites if s.country in PARENT}
        # An unresolved office can be anywhere within the listed countries.
        known = [site for site in sites if site.country or site.region]
        represented = {site.country for site in known} if len(known) == len(sites) else set()
        countries = [ISO_COUNTRIES.get(code, code) for code in codes]
        # A feed's list of hiring countries narrows a regional label.
        known = [s for s in known if not s.region or s.region == 'world']
        represented.update(parents)
        sites = known + [Place(country) for country in countries if country not in represented]
    return sites


def _overlap(site: Place, target: Place, remote: bool) -> bool | None:
    if 'world' in (site.region, target.region):
        return True
    if site.region or target.region:
        if site.region and target.region:
            return bool(REGIONS[site.region] & REGIONS[target.region])
        region, country = (site.region, target.country) if site.region else (target.region, site.country)
        return country in REGIONS[region] if country in COUNTRIES else None
    if site.country and target.country and site.country != target.country:
        return False
    if site.state and target.state and site.state != target.state:
        return False
    if target.city:
        if not site.city:
            return True if remote and site.country and site.country == target.country else None
        if site.city == target.city:
            return True
        return False if site.country and target.country else None
    if target.state:
        if site.state:
            return site.state == target.state
        return True if remote and site.country == US and not site.city else None
    return True if target.country and site.country == target.country else None


RESTRICTION = re.compile(
    r'\b(?:only available to candidates (?:residing|located|based) in|'
    r'(?:must|required to) work (?:from|in)|work remotely from anywhere in|'
    r'(?:must|required to) (?:currently )?(?:live|reside|be (?:located|based)) (?:in|within)|'
    r'(?:candidates|applicants) (?:must be )?(?:based|located) only in|'
    r'(?:remote work|hiring|employment) (?:is )?(?:restricted|limited) to|'
    r'remote\s*[-–—:](?=\s+[^.!;\n]{1,60}\bonly\b)|'
    r'(?:we )?(?:can |are )?only hir(?:e|ing) (?:candidates |applicants )?(?:based |located )?in|'
    r'(?:open only to candidates (?:based |located )?in|only (?:hiring|open to candidates)|remote (?:only )?(?:within|in)|hiring (?:only in|limited to))'
    r'(?: in)?|(?:location|eligible states)\s*:)\s+(?:the )?([^.!;\n]{1,100})', re.I)
EXCLUDED = re.compile(
    r'\b(?:except(?: for)?|excluding|(?:cannot|do not|unable to) hire (?:candidates )?(?:in|from)|'
    r'not (?:available|open) (?:to candidates )?in)\s+([^.!;\n)]{1,100})', re.I)
OFFICE_SITE = re.compile(
    r'\b(?:hybrid in|based (?:in|out of|at)|work from) (?:our |the |an? )?'
    r'([\w.-]+(?: [\w.-]+){0,3}) office\b', re.I)
HYBRID = re.compile(
    r'\bhybrid in (?:our |the )?(?:[\w-]+ ){0,3}office\b|'
    r'\bhybrid (?:role|position|schedule|work(?:ing)? (?:model|arrangement|environment))|'
    r'\b(?:work arrangement|workplace|work mode|location|work model)\s*:\s*hybrid\b|'
    r'\b(?:role|position) is (?:a )?hybrid|'
    r'\b(?:[1-4]|one|two|three|four) days? (?:in (?:the |our )?office|on[- ]?site)'
    r' (?:each week|weekly|per week|a week)', re.I)
ATTENDANCE = re.compile(
    r'\b(?:requires? (?:working |being )?|(?:must|expected to|required to) be )'
    r'(?:on[- ]?site|in[- ]person|in (?:our |the )?office)\b|'
    r'\b(?:in (?:our |the )?office|on[- ]?site) (?:at least )?(?:[1-5]|one|two|three|four|five) days? '
    r'(?:each|a|per) week\b|'
    r'\b[1-5] days?\s*/\s*week (?:on[- ]?site|in (?:the )?office)\b|'
    r'\b(?:role|position|job) is based (?:in|at|out of) (?:our |the )?(?:[\w-]+ ){0,3}office\b|'
    r'\b(?:work location is (?:on[- ]?site|in[- ]person)|office[- ]based (?:role|position|job)|'
    r'cannot be performed remotely|remote work is not an option)\b|'
    r'(?<!not )\b(?:must|required to|expected to) (?:report to|come (?:in)?to|work (?:in|at|from)|attend)'
    r' (?![^\n.]{0,30}\bhome office)(?:our |the |an? )?(?:[\w-]+ ){0,3}office\b|'
    r'\b(?:must|required to) (?:be|live|reside) (?:located )?within (?:reasonable )?commuting distance\b|'
    r'(?<!no )\b(?:on[- ]?site|in[- ]person|in[- ]office|office) (?:attendance|presence) (?:is )?required\b|'
    r'\b(?:this is (?:an? )?|(?:role|position) is )(?:fully |100% )?(?:in[- ]person|on[- ]?site|in[- ]office)\b|'
    r'\b(?:workplace(?: type)?|work mode|work arrangement|location)\s*:\s*(?:on[- ]?site|in[- ]office|in[- ]person)\b|'
    r'\b(?:not eligible for remote work|remote work is not (?:available|permitted)|no remote work)\b', re.I)
REMOTE_ROLE = re.compile(
    r'\b(?:this (?:role|position|job) is |this is (?:a )?|work (?:mode|arrangement):\s*)'
    r'(?:fully |100% )?remote\b|\b(?:fully |100% )remote (?:role|position|job)\b|'
    r'\b(?:work remotely from anywhere|can be performed remotely)\b', re.I)
ALTERNATIVES = re.compile(r'\b(?:hybrid\s*(?:or|/)\s*remote|remote\s*(?:or|/)\s*hybrid)\b', re.I)


def _mode(job: JobRecord, description: str) -> str:
    label = f'{job.location} {job.title}'
    mode = re.sub(r'[- _]', '', job.remote_status.lower())
    for match in ATTENDANCE.finditer(description):
        prefix = description[max(0, match.start() - 40):match.start()]
        if not re.search(r"\b(?:not|never|no|without|optional|may|doesn't)(?: regular| any| be| to)? $", prefix, re.I):
            return 'office'
    if ALTERNATIVES.search(label) or ALTERNATIVES.search(description):
        return 'either'
    if HYBRID.search(description) or re.search(r'\bhybrid\b(?![- ]cloud)', label, re.I) or mode == 'hybrid':
        return 'hybrid'
    for office in OFFICE_DAYS.finditer(description):
        # The shared expression also matches the prefix of "must work in the US".
        prefix = description[max(0, office.start() - 4):office.start()]
        if office[0].lower().endswith(('work in the ', 'work in our ')) or prefix.lower() == 'not ':
            continue
        return 'office' if re.search(r'\bdays?\b|not (?:a )?fully remote', office[0], re.I) else 'onsite'
    if re.search(r'\b(?:on[- ]?site|in[- ]office|in[- ]person|non-remote|no remote|not remote)\b', label, re.I):
        return 'onsite'
    if mode == 'onsite':
        return mode
    if REMOTE_ROLE.search(description) or re.search(r'\b(?:remote|work from home|anywhere)\b', job.location, re.I):
        return 'remote'
    if re.search(r'\bremote\b(?! (?:team|sensing|access|support|desktop|monitoring))', job.title, re.I):
        return 'remote'
    return mode


def _workplace(job: JobRecord, c: Criteria) -> tuple[Check, list[Place]]:
    if job.source_location is not None:
        job = replace(job, location=job.source_location)
    # Merged postings can offer different arrangements at different offices.
    groups = re.split(r'[;|\n]|\s+/\s+', job.location)
    if len(groups) > 1 and any(re.search(r'\bremote\b', group, re.I) for group in groups) and any(
            re.search(r'\b(?:hybrid|on[- ]?site)\b', group, re.I) for group in groups):
        # The combined country list cannot assign one office's country to another.
        options = [_arrangement(replace(job, location=group.strip(), remote_status='unknown',
                                        country_codes=() if len(job.country_codes) > 1 else job.country_codes), c)
                   for group in groups if group.strip()]
        viable = [option for option in options if option[0][0] is not False] or options
        check = next((check for check, _ in viable if check[0]), viable[0][0])
        return check, [site for _, sites in viable for site in sites]
    return _arrangement(job, c)


def _arrangement(job: JobRecord, c: Criteria) -> tuple[Check, list[Place]]:
    description = re.sub(r'\bU\.S\.(?:A\.)?', 'US', job.description, flags=re.I)
    mode = _mode(job, description)
    remote = mode == 'remote' or mode == 'either' and c.remote_ok
    local = {m.lower().replace('-', '') for m in c.local_workplace} if c.local_workplace is not None else {'hybrid', 'onsite'}
    location = ALTERNATIVES.sub('', job.location)
    codes = job.country_codes
    sites = _sites(location, codes)
    restricted = bool(re.search(r'\bonly\b', location, re.I))
    if restricted:
        # Do not let a secondary country code widen an explicit “only” label.
        explicit_sites = _sites(location)
        if any(site.country or site.region for site in explicit_sites):
            codes = ()
    if remote or not any(place.city for place in sites):
        for restriction in RESTRICTION.finditer(description):
            if re.search(r'\b(?:not|never|no) $', description[max(0, restriction.start()-10):restriction.start()], re.I):
                continue
            candidate = re.split(r'\s+(?:and (?:be|have|work)|to be|for this|at the time)\b',
                                 restriction[1], flags=re.I)[0]
            candidate = re.sub(r'^following states:\s*', '', candidate, flags=re.I)
            # Generic wording such as "must work from home" supplies no geography.
            if any(place.country or place.region for place in _sites(candidate)):
                location, codes = candidate, ()
                restricted = True
                if not restriction[0].lower().startswith(('location', 'remote in', 'remote within')):
                    break
    if not remote and not any(place.city for place in sites):
        office_site = OFFICE_SITE.search(description) or re.search(
            r'\b(?:role|position|job) is based in (?!our |the )([^.!;\n]{1,65})', description, re.I)
        if office_site:
            location, codes = office_site[1], ()
    exclusion = EXCLUDED.search(location) if remote else None
    if remote and not exclusion:
        exclusion = next((match for match in EXCLUDED.finditer(description)
                          if re.search(r'work|remote|hir|state|candidate|locat|reside',
                                       description[max(0, match.start()-75):match.start()] + match[0], re.I)), None)
    if exclusion:
        location = EXCLUDED.split(location, maxsplit=1)[0].rstrip(' (,')
    sites = _posting_sites(location, codes)
    if codes:
        names = ', '.join(ISO_COUNTRIES.get(code, code).title() for code in codes)
        location = '; '.join(filter(None, (location, names)))
    note = f'Workplace · {mode} · {location or "location unstated"}'
    if not remote and not c.locations and (c.local_workplace is None or len(local) == 2):
        return (None, note), sites
    ambiguous = False
    if remote:
        if not c.remote_ok:
            return (False, note), sites
        requested = c.remote_regions
        if not requested:
            return (True, note), sites
    elif mode in ('hybrid', 'onsite', 'office', 'either'):
        local_mode = 'hybrid' if mode == 'either' else mode
        if not local or (local_mode != 'office' and local_mode not in local):
            return (False, note), sites
        if not c.locations and not c.open_to_relocation:
            return (False if c.remote_ok else None, note), sites
        requested = c.locations
        ambiguous = local_mode == 'office' and len(local) < 2
    else:
        remote = c.remote_ok and (not local or not c.locations)
        requested = c.remote_regions if remote else c.locations
        ambiguous = remote or len(local) < 2
        # A country alone can represent a remote listing. A country appended
        # to a named office is not a second, nationwide work option.
        if c.remote_ok and not remote:
            regions = [region for value in c.remote_regions for region in _sites(value)]
            for site in sites:
                if not site.city and not site.state and (site.country or site.region):
                    if not regions or any(_overlap(site, region, True) is not False for region in regions):
                        return (None, note), sites
    targets = []
    for place in requested:
        # A state selection covers its cities, including states sharing a city name.
        if place.lower() in STATES and place.lower() != 'georgia':
            targets.append(Place(US, STATES[place.lower()]))
        else:
            targets.extend(_sites(place))
    excluded = []
    if exclusion:
        excluded = _sites(exclusion[1])
        allowed = [t for t in targets if not any(_overlap(t, banned, False) for banned in excluded)]
        if targets and not allowed:
            return (False, f'{note} · excludes {exclusion[1]}'), sites
        targets = allowed
    results = []
    territory = None
    for site in sites:
        for target in targets:
            country_search = target.country and not (target.city or target.state)
            overlap = _overlap(site, target, remote)
            if country_search and PARENT.get(site.country) == target.country and not restricted:
                territory = site.country
            else:
                results.append(overlap)
    if True in results:
        return (None if ambiguous else True, note), sites
    if territory:
        label = territory.upper() if len(territory) == 2 else territory.title()
        return (False if c.strict_territory else None, f'Country eligibility unclear · {label}'), sites
    if not results or None in results or (not remote and c.open_to_relocation):
        return (None, note), sites
    return (False, note), sites


EMPLOYMENT = {
    'Full-time': r'full[ -]?time',
    'Part-time': r'part[ -]?time',
    'Contract': r'contract(?:or)?|freelance|1099',
    'Internship': r'intern(?:ship)?',
    'Temporary': r'temp(?:orary)?|fixed[ -]term',
}


def _employment(job: JobRecord, requested: list[str]) -> Check:
    text = (job.employment_type or '').replace('_', ' ')
    if not text:
        # A contract can be the object of the work. Require a type marker or a duration.
        text = re.sub(r'\bcontract\b(?!\s*(?:$|[)\],/|]|to hire\b|role\b|position\b))',
                      '', job.title, flags=re.I)
        text += ' ' + ' '.join(re.findall(
            r'\b(?:employment type\s*:|this (?:role|position) is|this is)\s+(?:an? )?'
            r'(?:\d+[- ](?:month|week|year)s? )?'
            r'((?:full[ -]?time|part[ -]?time|contract(?=\s*(?:$|[.,;]|role\b|position\b|job\b))|'
            r'temporary|internship)\b)', job.description, re.I))
    found = [name for name, pattern in EMPLOYMENT.items() if re.search(rf'\b(?:{pattern})\b', text, re.I)]
    if not found:
        return None, 'Employment type unstated or unclear'
    return bool(set(found) & set(requested)), 'Employment · ' + ', '.join(found)


BASE = re.compile(r'\b(?:base (?:salary|pay|compensation)|salary)\b', re.I)
VARIABLE_PAY = re.compile(r'\b(?:ote|on[- ]target earnings|total (?:cash )?comp(?:ensation)?|'
                          r'total pay|compensation package|all[- ]in (?:pay|compensation))\b', re.I)
EXTRA = re.compile(VARIABLE_PAY.pattern + r'|\b(?:bonus(?:es)?|equity|benefits?|'
                   r'commission|stipend|allowance|insurance|401k)\b', re.I)


def _pay(job: JobRecord, us: bool) -> tuple[float | None, float | None]:
    """Prefer explicit base bands. Never convert OTE, benefits or hourly rates to annual pay."""
    from html import unescape

    from .salary import ANNUAL

    def lines(text: str) -> list[str]:
        text = unescape(text).replace('\u00a0', ' ').replace('−', '-')
        text = re.sub(r'\bU\.S\.(?:A\.)?', 'US', text, flags=re.I)
        text = re.sub(r'[*_#\x60]|\\(?=\$)', '', text)
        text = re.sub(r'(?m)^[ \t]*[-•>][ \t]+', '', text)
        text = re.sub(r'[ \t|]+', ' ', text)
        joined: list[str] = []
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            line = re.sub(r'^base(?: range)?\s*:', 'Base salary:', line, flags=re.I)
            # Keep numeric continuations and their units with the pay label.
            # A new heading starts a separate band.
            if joined and re.match(
                r'(?:US[D$]|[$€£]|\d[\d,]+|[-–—]\s*\$|\(?per (?:year|month|week|hour)\b|'
                r'\(?(?:CAD|AUD|EUR|GBP|hourly|monthly|weekly)\b|\(OTE\))', line, re.I
            ):
                joined[-1] += ' ' + line
            else:
                joined.append(line)
        return [clause for line in joined for clause in re.split(r';|(?<=[.!?])\s+', line)]

    bands = []
    variable = VARIABLE_PAY.search(job.description) or VARIABLE_PAY.search(job.salary or '')
    for line in lines(job.description):
        if not re.search(r'[$€£]|\bUSD\b', line, re.I):
            continue
        if BASE.search(line):
            bands.append(line)
    use_structured = not bands and not variable
    for line in lines(job.salary or ''):
        if BASE.search(line) or use_structured:
            bands.append(line)

    maxima, minima = [], []
    for band in bands:
        band = re.sub(r'\((USD)\)', r'\1', band, flags=re.I)
        base = BASE.search(band)
        extra = EXTRA.search(band)
        if extra and not base:
            continue
        if re.search(r'[€£¥]|\b(?:CAD|AUD|NZD|SGD|HKD|EUR|GBP|INR|MXN|Canadian|Australian|'
                     r'hours?|hourly|hrs?|daily|day|weeks?|weekly|months?|monthly|quarterly)\b|'
                     r'\b(?:CA?|AU?|NZ|SG|HK)\$', band, re.I):
            return None, None
        if extra and base and extra.start() < base.start():
            if not base[0].lower().startswith('base'):
                return None, None
            band = band[base.start():]
            extra = EXTRA.search(band)
        if extra and base:
            prefix = band[:extra.start()]
            if re.search(r'\b(?:including|includes|inclusive of|combined with)\b', prefix, re.I):
                return None, None
            if VARIABLE_PAY.match(extra[0]) and (
                    base[0].lower() == 'salary' or not re.search(r'[$\d]', band[extra.end():])):
                return None, None
            band = re.split(r'\s+(?:plus|with)\s+|\s+\+\s*|,\s+(?=[a-z])|\s*\(',
                            prefix, maxsplit=1, flags=re.I)[0]
        band = re.sub(r'\s*\(plus [^)]*\)\.?$', '', band, flags=re.I)
        annual = bool(ANNUAL.search(band))
        if base:
            # Keep the period and currency, but remove introductory recruiter
            # prose. Never discard a preceding amount or an upper/lower bound.
            band = re.sub(r'^([^0-9$]*?)\bbase (?:salary|pay|compensation)\b',
                          lambda m: m[0] if re.search(r'\b(?:up to|max|maximum|from|starting|USD)\b',
                                                      m[1], re.I) else 'base salary', band, flags=re.I)
            band = re.sub(r'\bfor this (?:full[- ]time )?(?:role|position|job)'
                          r'(?: in (?:the )?(?:United States|USA?))?\b', '', band, flags=re.I)
            band = re.sub(r'\b(?:expected to be|anticipated to be|expected|estimated|target|will be)\b',
                          '', band, flags=re.I)
            band = re.sub(r'\bbetween\s+([^&]+?)\s+and\s+(?=[$\d])', r'\1 - ', band, flags=re.I)
            band = re.sub(r',?\s+(?:depending on|based on|for this (?:role|position))\b[^$0-9]*$',
                          '', band, flags=re.I)
        band = band.strip(' ,.-')
        if not ANNUAL.search(band):
            if not annual and not base:
                return None, None
            band += ' annual'
        cap = re.search(r'\b(?:up to|max(?:imum)?)\b', band, re.I)
        lower = re.sub(r'\b(?:from|starts? at|starting at|at least|minimum of)\b', '', band, flags=re.I)
        minimum = stated_maximum(lower, us, min)
        # Only salary-labelled, five-figure or larger USD amounts can
        # substitute for an omitted annual unit. Never annualize a rate.
        if not annual and (minimum is None or minimum < 10_000):
            return None, None
        minima.append(None if cap else minimum)
        maxima.append(stated_maximum(band, us))
    high = max(maxima) if maxima and None not in maxima else None
    low = min(minima) if minima and None not in minima else None
    return low, high


NO_FUTURE = re.compile(
    r"\b(?:without (?:requiring |the need for )?|no |(?:must|will) not (?:need|require) |"
    r"(?:unable to|not able to|cannot|will not|do not|does not|can't|won't) (?:offer |provide )?)"
    r"(?:(?:now|in the future|current|currently|future|or|and|any|employment[- ]based|immigration|"
    r"visa|employer|work|h-?1b|for employment|at any time)[, /-]+)*sponsorship\b|"
    r"\b(?:cannot|will not|do not|does not|unable to|not able to|can't|won't) sponsor\b|"
    r"\b(?:must|will) not now or in the future (?:need|require) (?:visa )?sponsorship\b|"
    r"\bsponsorship (?:now or in the future )?(?:is |will be )?(?:not (?:possible|available|offered|provided)|unavailable|"
    r"will not be (?:available|provided|offered))\b", re.I)
AUTH = re.compile(
    r'\b(?:must (?:already )?(?:have|hold|possess) (?:valid |current |existing )?(?:us )?'
    r'(?:work authori[sz]ation|(?:the )?(?:legal )?right to work)|'
    r'(?:work authori[sz]ation|right to work)(?: in (?:the )?(?:us|united states|canada|uk))?'
    r'\s*[:–-]?\s*(?:is )?required|must be (?:legally )?eligible to work)\b', re.I)


def _eligibility(job: JobRecord, sites: list[Place], prefs: FinderPreferences) -> list[Check]:
    countries = {site.country for site in sites}
    local = next(iter(countries)) if len(countries) == 1 else ''
    text = re.sub(r'\bU\.S\.(?:A\.)?', 'US', job.title + '\n' + job.description, flags=re.I)
    text = re.sub(r'\bU\.K\.', 'UK', text.replace('’', "'"), flags=re.I)
    if not local and len(countries) <= 1:
        # The country of a required work permit also scopes a separate sponsorship sentence.
        permits = {country_name(name).lower() for name in re.findall(
            r'\b(?:authori[sz]ed to work in (?:the )?|right to work in (?:the )?|'
            r'work authori[sz]ation in (?:the )?)(US|USA|United States|UK|United Kingdom|Canada)\b',
            text, re.I)}
        if len(permits) == 1:
            local = permits.pop()
    names = sorted(COUNTRY_ALIASES.keys() | prefs.work_authorization.keys() | COUNTRIES)
    checks: dict[str, Check] = {}
    for clause in re.split(r'[.;!\n]', text):
        clause = ' '.join(clause.replace(',', ' ').split())
        if not re.search(r'authori[sz]|sponsor|citizen|clearance|ts/sci|right to work|eligible to work', clause, re.I):
            continue
        country = local
        for name in names:
            alias = COUNTRY_ALIASES.get(name, re.escape(name))
            if re.search(rf'\b(?:in|for|within) (?:the )?(?:{alias})\b|'
                         rf'\b(?:{alias}) (?:work|visa|employment|sponsorship|citizen)', clause, re.I):
                country = name
                break
        facts = prefs.work_authorization.get(country, WorkAuthorization())
        if mandatory(AUTH_REQUIRED, clause) or mandatory(AUTH, clause):
            alternative = re.search(r'\bor (?:the )?(?:US|USA|United States|UK|United Kingdom|Canada)\b', clause, re.I)
            checks['authorization'] = (None if alternative else facts.authorized,
                                       f'Work authorization required · {country.title() or "country unclear"}')
        if mandatory(CLEARANCE_REQUIRED, clause):
            clearance = facts.can_meet_clearance
            if clearance is None:
                clearance = prefs.can_meet_clearance
            if clearance and re.search(r'\b(?:active|current)\b', clause, re.I):
                clearance = None
            checks['clearance'] = clearance, 'Security clearance required'
        if re.search(r'\bcitizen', clause, re.I):
            for name in names:
                if mandatory(citizenship_requirement(name), clause):
                    citizen = prefs.work_authorization.get(name, WorkAuthorization()).citizen
                    if ALTERNATIVE_STATUS.search(clause) or re.search(r'\bor\b|/', clause, re.I):
                        citizen = True if citizen else None
                    checks['citizenship'] = citizen, f'Citizenship requirement · {name.title()}'
        if re.search(r'with or without|no (?:visa )?sponsorship (?:is )?required|sponsorship (?:is )?preferred|'
                     r'\b(?:may|might) not|\bdo not (?:need|require) sponsorship', clause, re.I):
            continue
        if NO_SPONSOR.search(clause) or NO_FUTURE.search(clause):
            needs = facts.needs_sponsorship
            checks['sponsorship'] = (None if needs is None else not needs,
                                     f'Employer excludes sponsorship · {country.title() or "country unclear"}')
        elif SPONSOR_OFFERED.fullmatch(re.sub(r'^(?:US|UK|Canadian) ', '', clause, flags=re.I)):
            checks.setdefault('sponsorship', (True, 'Employer offers sponsorship'))
    if prefs.work_authorization.get(local, WorkAuthorization()).needs_sponsorship:
        checks.setdefault('sponsorship', (None, 'Sponsorship policy unstated'))
    return list(checks.values())


def constraints(job: JobRecord, criteria: Criteria, preferences: FinderPreferences) -> list[tuple[bool | None, str]]:
    workplace, sites = _workplace(job, criteria)
    checks = [workplace, *duties(job, criteria.required_duties)]
    if conflict := level_conflict(job, criteria):
        checks.append((False if criteria.strict_seniority else None, conflict))
    if requested := getattr(criteria, 'employment_types', []):
        checks.append(_employment(job, requested))
    ceiling = criteria.associate_pay_ceiling if criteria.entry_or_associate_only else None
    if criteria.salary_min or ceiling:
        low, high = _pay(job, {site.country for site in sites} == {US})
        if criteria.salary_min and criteria.require_published_floor:
            floor = criteria.salary_min
            if low is None:
                checks.append((False, f'Published annual USD base minimum required · floor ${floor:,}'))
            else:
                checks.append((low >= floor, f'Annual USD base minimum ${low:,.0f} · floor ${floor:,}'))
        elif criteria.salary_min:
            if high is None:
                variable = VARIABLE_PAY.search(job.salary or '') or VARIABLE_PAY.search(job.description)
                checks.append((None, 'Total compensation listed, base unclear' if variable else
                               'Annual USD base maximum unclear'))
            else:
                checks.append((high >= criteria.salary_min,
                               f'Annual USD base maximum ${high:,.0f} · floor ${criteria.salary_min:,}'))
        if ceiling:
            checks.append((None, 'Annual USD base minimum unclear') if low is None else
                          (low < ceiling, f'Annual USD base starts at ${low:,.0f} · ceiling ${ceiling:,}'))
    checks.extend(_eligibility(job, sites, preferences))
    return [(met, ' '.join(note.split())[:240]) for met, note in checks]
