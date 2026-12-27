"""Translate profile facts to supported employer choices, leaving ambiguous menus unanswered."""
import re

from .application_judgment import normalize
from .ats_drafting import Answer, _choice, outside_applicant_section, residence_conflict
from .deck_profile_answers import evidence_rows
from .finder.options import CITIES
from .profile_import import STATE_ABBREVIATIONS
from .profile_projection import country_name


# Split-zone states cannot establish a time zone from a state alone.
ZONES = {
    'Eastern': 'CT DE DC GA ME MD MA NH NJ NY NC OH PA RI SC VT VA WV',
    'Central': 'AL AR IL IA LA MN MS MO OK WI',
    'Mountain': 'CO MT NM UT WY',
    'Pacific': 'CA WA',
}
RESIDENCE_IN = (r'(?:do you (?:currently )?(?:live|reside) |'
                r'are you (?:(?:currently|already) )?(?:(?:located|based) )?)in (?:the )?')
METRO_STATES = {'San Francisco Bay Area': 'CA'}
COASTS = {'east': 'ME NH MA RI CT NY NJ DE MD VA NC SC GA FL', 'west': 'CA OR WA'}


def supported(field, labels, reason, rows=()):
    choices = [v for label in labels if (v := _choice(field, label))]
    if len(choices) == 1:
        return Answer(value=choices[0], source='profile.screening', needs_review=False,
                      reason=reason, evidence=evidence_rows(rows))


def residence_answer(field, q, profile, criteria, job):
    if country_name(profile.get('country') or '') != 'United States' or residence_conflict(('city', 'state'), profile):
        return None
    state = (profile.get('state') or '').upper()
    name = next((n for n, code in STATE_ABBREVIATIONS.items() if state in (code, n.upper())), None)
    if not name:
        return None
    state = STATE_ABBREVIATIONS[name]
    city = profile.get('city') or ''
    reason = f'Based on your saved residence in {name}.'
    if match := re.fullmatch(r'are you (?:currently )?a resident of ([a-z ]+)', q):
        for label, code in STATE_ABBREVIATIONS.items():
            if normalize(label) == match[1]:
                return supported(field, ['Yes' if state == code else 'No'], reason)
    if re.fullmatch(r'are you (?:currently )?(?:based|located) in (?:a |an )?u\.?s\.?(?: or equivalent)? time ?zone', q):
        return supported(field, ['Yes'], reason)
    if re.fullmatch(r'(?:(?:what|which) time ?zone are you (?:currently )?in|(?:your |current )?time ?zone)', q):
        for zone, states in ZONES.items():
            if state in states.split():
                labels = [zone, zone + ' Time', zone[0] + 'T', zone[0] + 'ST',
                          f'{zone[0]}ST ({zone} Standard Time)'] if field.options else [zone + ' Time']
                return supported(field, labels, reason)
    if region := re.fullmatch(r'do you (?:currently )?(?:live|reside) (?:in|on) (?:the )?(?:u\.?s\.? )?'
                              r'(east|west) coast(?: region)?', q):
        return supported(field, ['Yes' if state in COASTS[region[1]].split() else 'No'], reason)
    if metro := re.fullmatch(RESIDENCE_IN + r'(.+)', q):
        for place, aliases in CITIES.items():
            if metro[1] == normalize(place) or metro[1].removesuffix(' city') in map(normalize, aliases):
                region_state = place.partition(', ')[2] or METRO_STATES.get(place)
                if not region_state:
                    return None
                if state != region_state:
                    return supported(field, ['No'], reason)
                if normalize(city) in map(normalize, aliases):
                    return supported(field, ['Yes'], reason)
    if field.type == 'single_select' and re.fullmatch(r'(?:please confirm )?where (?:you are|are you) (?:currently )?located', q):
        matches = []
        for option in field.options:
            label = normalize(option.label)
            if label in (normalize(name), state.lower()):
                matches.append(label)
            elif exclusion := re.fullmatch(rf'{normalize(name)} \(excluding ([a-z ]+)\)', label):
                if not city:
                    return None
                matches.append('Other-US' if normalize(city) == exclusion[1] else label)
        return supported(field, matches, reason)
    if city and job.get('remote_status') == 'remote' and re.fullmatch(
            r'(?:which|what) city and state (?:will you be working|do you work) from', q):
        return supported(field, [f'{city}, {state}'], reason)
    if city and 'Hybrid' in criteria.get('workplace', []) and normalize(f'{city}, {state}') in map(
            normalize, criteria.get('cities', [])) and re.fullmatch(
            rf'are you (?:ok|comfortable|open to) working (?:in )?(?:a )?hybrid(?: format)? '
            rf'(?:based out of|in) {re.escape(normalize(city))}, (?:{state.lower()}|{normalize(name)})', q):
        return supported(field, ['Yes'], 'Your saved search includes hybrid work in your home city.')


def experience_answer(field, q, evidence):
    rows = evidence.get('experience', [])
    if (field.type == 'multi_select' and re.fullmatch(r'do you have [a-z ,/-]+ experience', q)
            and re.search(r'\bstart[ -]?up\b', q) and re.search(r'\bor\b', q)):
        founders = [r for r in evidence.get('work_history', []) if r['key'].endswith('.title')
                    and re.fullmatch(r'(?:co[ -]?)?founder', normalize(r['value']))]
        if founders:
            labels = [o.label for o in field.options if re.fullmatch(r'start[ -]?up(?:\s*/\s*high growth)?', normalize(o.label))]
            return supported(field, labels, 'Your work history includes founding a business.', founders[:1])
    if re.fullmatch(r'do you have experience (?:working )?(?:in|with) (?:healthcare operations|health tech)'
                    r'(?: or (?:healthcare operations|health tech))?', q):
        matches = [r for r in rows if re.search(r'\b(?:hospitals?|healthcare|clinical|ehr)\b', r['value'], re.I)
                   and re.search(r'\b(?:implementation|systems?|workflows?|cutover)\b', r['value'], re.I)]
        if matches:
            return supported(field, ['Yes'], 'Your résumé documents healthcare systems work.', matches[:1])
    implementations = [r for r in rows if re.search(
        r'^(?:I )?(?:led|managed|directed|coordinated)\b.{0,90}\bimplementations?\b', r['value'], re.I)]
    if re.fullmatch(r'have you (?:led|coordinated)(?: or coordinated)? (?:technical )?(?:onboarding or )?'
                    r'implementation projects? for (?:clients|customers)', q):
        matches = [r for r in implementations if re.search(r'\b(?:clients?|customers?|hospitals?)\b', r['value'], re.I)]
        if matches:
            return supported(field, ['Yes'], 'Your résumé documents leading a client implementation.', matches[:1])
    if re.fullmatch(r'what (?:kind|type) of implementations have you (?:primarily )?(?:managed|led)', q):
        software = [r for r in implementations if re.search(r'\b(?:software|app team|saas|application)\b', r['value'], re.I)]
        if software and not any(re.search(r'\b(?:hardware|equipment)\b', r['value'], re.I) for r in implementations):
            labels = [o.label for o in field.options
                      if re.fullmatch(r'software(?:\s*/\s*saas)?(?: implementations)?', normalize(o.label))]
            return supported(field, labels, 'Your résumé documents software implementation leadership.', software[:1])


def screening_answer(field, q, context, profile, evidence, job):
    if outside_applicant_section(field) or field.type not in ('boolean', 'single_select', 'multi_select', 'text', 'textarea'):
        return None
    if context.rstrip(' .…') not in ('', 'select', 'choose one') and not (
            field.type == 'single_select' and 'other-us' in context and 'state' in context):
        return None
    criteria = evidence.get('criteria') or {}
    if travel := re.fullmatch(r'are you willing to travel (\d{1,2})\s*[-–]\s*(\d{1,3})%(?: of the time)?', q):
        cap = evidence.get('interview', {}).get('travel.cut_above')
        if cap and re.fullmatch(r't\d+_\d+', cap) and 0 <= int(travel[1]) <= int(travel[2]) <= 100:
            maximum = int(cap.split('_')[1])
            return supported(field, ['Yes' if int(travel[2]) <= maximum else 'No'],
                             f'Compared the upper end of the travel range with your {maximum}% limit.')
    if relocation := re.fullmatch(r"if you(?: are|['’]re) not (?:currently )?based in (?:the )?([a-z ]+?)"
                                  r"(?: area)?,? are you (?:open to relocating|willing to relocate)", q):
        target = relocation[1]
        if (profile.get('willing_to_relocate') is True and normalize(profile.get('city') or '') != target
                and any(normalize(site).partition(',')[0].removesuffix(' bay area') == target for site in criteria.get('cities', []))):
            return supported(field, ['Yes'], 'You are open to relocating and selected this area in Finder.')
    return residence_answer(field, q, profile, criteria, job) or experience_answer(field, q, evidence)
