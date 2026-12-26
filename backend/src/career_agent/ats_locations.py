"""Resolve the work country from the employer's posting, independently of candidate facts."""
import re

from .ats_schema import ApplicationForm
from .profile_import import US_STATES
from .profile_projection import country_name


# City-only labels need an explicit, reviewed mapping. Leave unrecognized names,
# broad regions and country/state abbreviations such as "CA" unresolved.
_COUNTRIES = {name.casefold(): name for name in (
    'Australia', 'Austria', 'Brazil', 'Canada', 'Croatia', 'Denmark', 'Estonia', 'France',
    'Germany', 'Hungary', 'India', 'Ireland', 'Italy', 'Japan', 'Netherlands', 'Norway',
    'Portugal', 'Romania', 'Singapore', 'Spain', 'Sweden', 'Switzerland', 'United Kingdom',
    'United States',
)}
_PLACES = {
    'amsterdam': 'Netherlands', 'north holland': 'Netherlands', 'barcelona': 'Spain',
    'berlin': 'Germany', 'stockholm': 'Sweden', 'toronto': 'Canada',
    'bengaluru': 'India', 'sao paulo': 'Brazil', 'são paulo': 'Brazil', 'porto alegre': 'Brazil',
    **{place.casefold(): 'United States' for place in (
        'Atlanta', 'Austin', 'Boston', 'Chicago', 'New York City', 'Palo Alto', 'San Francisco', 'Seattle',
        'NYC', 'SF Bay Area', 'DC', 'Washington DC', 'Washington D.C.', 'District of Columbia', *US_STATES - {'Georgia'},
    )},
}
# In a structured country property these codes cannot be US state abbreviations.
_COUNTRY_CODES = {'CA': 'Canada', 'SG': 'Singapore', 'DE': 'Germany', 'ES': 'Spain',
                  'NL': 'Netherlands', 'GB': 'United Kingdom', 'FR': 'France'}
# Recognize qualified city/state labels as a whole. An unqualified Georgia or
# an isolated US state abbreviation can also identify a country.
_QUALIFIED = {'atlanta, georgia': 'United States', 'new york, ny': 'United States',
              'colorado springs, co': 'United States', 'honolulu, hi': 'United States',
              'omaha, ne': 'United States', 'st. louis, mo': 'United States',
              'chicago, il': 'United States',
              'new york city, ny': 'United States',
              'san francisco, ca': 'United States', 'austin, tx': 'United States',
              'seattle, wa': 'United States', 'washington, dc': 'United States'}


def posting_locations(ats: str, payload: dict) -> list[str]:
    """Keep the primary and alternative site labels visible in the saved form trace."""
    if ats == 'ashby':
        primary = payload.get('locationName')
        others = payload.get('secondaryLocationNames') or []
        address = payload.get('locationAddress')
        if isinstance(address, dict):
            postal = address.get('postalAddress') or address
            if isinstance(postal, dict) and postal.get('addressCountry'):
                country = postal['addressCountry']
                others = [*others, _COUNTRY_CODES.get(str(country).upper(), country)]
    elif ats == 'greenhouse':
        location = payload.get('location')
        primary = location.get('name') if isinstance(location, dict) else location
        others = [(office.get('location') or office.get('name')) if isinstance(office, dict) else ''
                  for office in payload.get('offices') or []]
    else:
        categories = payload.get('categories') or {}
        primary = categories.get('location')
        others = categories.get('allLocations') or []
    labels = ([primary] if primary else []) + (others if isinstance(others, list) else [''])
    # A listed but unreadable alternative is still an unknown work location.
    return list(dict.fromkeys(v.strip() if isinstance(v, str) else '' for v in labels))


def work_site_label(site: str) -> str:
    site = re.sub(r'^(?:remote|hybrid)\s*(?:[-–:(]\s*|in\s+)', '', site.strip(), flags=re.I).rstrip(')').strip()
    site = re.sub(r'(?:\s+(?:only|office)|\s*[-–:]\s*remote)$', '', site, flags=re.I)
    return site.strip()


def label_country(label: str) -> str:
    """Resolve a work-site label when every component identifies the same country."""
    countries = set()
    for site in re.split(r'[;/|\n]|\s+(?:or|and|&)\s+', label, flags=re.I):
        site = re.sub(r'\s+\((?:strongly )?preferred\)(?=,)', '', site, flags=re.I)
        site = work_site_label(site)
        site = re.sub(r'^greater (.+?)(?: metropolitan| bay)? area$', r'\1', site, flags=re.I)
        address = re.fullmatch(
            r'(?:\d+ [\w. -]+ (?:street|st|road|rd|avenue|ave|boulevard|blvd)\.?,\s*)?'
            r'([^,]+),\s*([A-Z]{2})\s+\d{5}(?:-\d{4})?', site, re.I)
        if address:
            countries.add(_QUALIFIED.get(f'{address[1]}, {address[2]}'.casefold(), ''))
            continue
        parts = [part.strip() for part in re.split(r',|\s+[-–]\s+', site)]
        while parts:
            if qualified := _QUALIFIED.get(', '.join(parts[:2]).casefold()):
                countries.add(qualified)
                del parts[:2]
            else:
                name = country_name(parts.pop(0)).casefold()
                if not (country := _COUNTRIES.get(name) or _PLACES.get(name)):
                    return ''
                countries.add(country)
    return countries.pop() if len(countries) == 1 else ''


def posting_country(form: ApplicationForm) -> str:
    """Every advertised site must resolve to one country before using its legal answers."""
    countries = set()
    if form.country:
        name = country_name(form.country)
        countries.add(_COUNTRY_CODES.get(name.upper()) or _COUNTRIES.get(name.casefold(), ''))
    known_country = any(countries)
    countries.update(label_country(label) for label in form.locations
                     if not (known_country and label.strip().casefold() == 'remote'))
    return countries.pop() if len(countries) == 1 else ''
