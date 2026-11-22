"""Deterministic evidence coverage for ranking a posting against one profile."""
import re

from ..profile_import import COUNTRIES
from ..profile_projection import ADEQUATE_CONFIDENCE, country_name
from ..tailoring_keywords import TOOLS, extract_keywords, mentions


# Each topic is a separate form answer. A negative answer is still an answer.
GATES = {
    'travel': r'travel(?:ling|ing)?|(?:overnight|business) trips?',
    'authorization': r'(?:work|employment) authori[sz]ation|authori[sz](?:ation|ed) to work|legally authori[sz]ed|'
                     r'(?:right|eligible|eligibility|allowed|permitted|permission) to work|work permits?',
    'sponsorship': r'visas?|sponsor(?:ship|ed|ing)?',
    'relocation': r'relocat(?:e|ion|ing)|willing(?:ness)? to move',
    'citizenship': r'citizen(?:s|ship)?|u\.?s\.?[- ]persons?|green[- ]card|permanent residen(?:t|cy)',
    'clearance': r'(?:security|secret) clearance|top[- ]secret|ts\s*/\s*sci',
    'background': r'background[- ](?:checks?|screening|investigation)',
    'drug': r'drug[- ](?:test(?:s|ing)?|screen(?:s|ing)?)',
    'residence': r'(?:located|based|reside|residing|live) (?:in|within)|place of residence',
    'commute': r'commut(?:e|ing|able)',
    'onsite': r'on[- ]?site (?:presence|attendance|work|required|only)|(?:work|working|be|available|days?|week) on[- ]?site|'
              r'in[- ]office (?:presence|attendance|required)|(?:be|work|days?) in the office|in[- ]person attendance',
    'license': r'(?:state|professional|occupational|valid|active|current) licen[cs](?:e|ure)|'
               r'licen[cs](?:e|ed|ure) to (?:practi[cs]e|drive)|licensure|licen[cs]ed in',
    'cpa_license': r'(?:cpa|public account(?:ant|ancy)) licen[cs](?:e|ure)|licensed cpa',
    'rn_license': r'(?:rn|registered nurs(?:e|ing)|nursing) licen[cs](?:e|ure)|licensed (?:rn|registered nurse)',
    'pe_license': r'(?:p\.?e\.?|professional engineer(?:ing)?) licen[cs](?:e|ure)|licensed professional engineer',
    'driver_license': r"driver(?:['’]?s)? licen[cs]e|driving licen[cs]e",
}
GATES = {key: re.compile(r'\b(?:' + pattern + r')\b', re.I) for key, pattern in GATES.items()}
GENERIC = {'use', 'used', 'ability', 'able', 'least', 'proficiency', 'proficient', 'hands-on', 'professional',
           'yr', 'yrs', 'themselves', 'possess', 'understanding', 'practical', 'demonstrating'}
TOOLS_BY_NAME = {t.casefold() for t in (*TOOLS, 'NetSuite')}
LOCATION_KEYS = {'identity.location', 'identity.city', 'identity.state', 'identity.country'}
DOMAIN_USE = re.compile(r'\b(?:travel (?:industry|arrangements|management|expenses|planning)|(?:project|executive) sponsors?'
                        r'|(?:corporate|event) sponsorship|(?:coordinate|book|arrange) travel'
                        r'|(?:conduct|perform|administer) (?:background checks|drug tests))\b', re.I)
COUNTRY = re.compile(r'\b(?:' + '|'.join(sorted(COUNTRIES, key=len, reverse=True)) + r')\b', re.I)
YEARS = re.compile(r'\b(\d+)\+?\s*[- ]?\s*(?:years?|yrs?)\b', re.I)


def topics(text):
    text = DOMAIN_USE.sub('', text)
    if re.fullmatch(r'on[- ]?site', text.strip(), re.I):
        return {'onsite'}
    return {key for key, pattern in GATES.items() if pattern.search(text)}


def form_topics(fact):
    key = fact.get('key', '')
    if key in LOCATION_KEYS or key == 'application.location':
        return {'residence'}
    if key.startswith(('application.', 'profile.', 'preferences.', 'criteria.')):
        return topics(key.split('.', 1)[1].replace('_', ' ').replace('.', ' '))
    return set()


def active_facts(facts):
    # Qualification projections and the synthetic fixtures already contain usable observations.
    return sorted((f for f in facts if f.get('status', 'active') == 'active'
                   and f.get('confidence', 1) >= ADEQUATE_CONFIDENCE and f.get('value') not in (None, '')),
                  key=lambda f: f['id'])


def countries(text):
    return {country_name(c).casefold() for c in COUNTRY.findall(re.sub(r'\.(?=[a-z]\.)', '', text, flags=re.I))}


def skill_matches(group, name, quote, skills):
    source = name if group == 'term' else name + '\n' + quote
    terms = set(extract_keywords({'description': source})) - GENERIC
    if group == 'term':
        terms = {name} if terms else set()
    else:
        named = set(extract_keywords({'title': name}))
        terms = named & TOOLS_BY_NAME or terms & TOOLS_BY_NAME or terms
    minimum = YEARS.search(source)
    matches = []
    for fid, fields in skills:
        if minimum and not any(int(n) >= int(minimum[1]) for field in fields for n in YEARS.findall(field)):
            continue
        if (minimum and not terms) or any(mentions(field, t) for t in terms for field in fields):
            matches.append(fid)
    return matches


def fit_for(criteria, facts):
    facts = active_facts(facts)
    skill_facts, answers = [], []
    for f in facts:
        fields = (str(f['value']), f.get('quote', ''))
        form = form_topics(f)
        if str(f['value']).strip().casefold() in {'', 'unknown', 'unspecified', 'not provided'}:
            continue
        if not form:
            skill_facts.append((f['id'], fields))
        known = form or topics(' '.join(fields))
        if f.get('key', '').startswith('experience.') and not re.search(
                r'\b(?:willing|unwilling|available|unable|open to|can(?:not)?|I live|I reside)\b', ' '.join(fields), re.I):
            # Role locations and past assignments describe the employer's working arrangements.
            known -= {'residence', 'commute', 'travel', 'relocation', 'onsite'}
        if any(k.endswith('_license') for k in known):
            known.add('license')
        if known:
            region = countries(' '.join([f.get('key', '').replace('.', ' '), *fields]))
            answers.append((f['id'], known, region))

    rows = {}
    for group in ('must', 'nice', 'term'):
        rows[group] = []
        for index, clause in enumerate(criteria[group], 1):
            name, quote = clause['name'], clause['quote']
            gates = topics(name) | topics(quote)
            row = {**clause, 'id': f'{group}.{index}'}
            if gates:
                region = countries(name + ' ' + quote)
                matches = {g: [fid for fid, known, places in answers if g in known and
                               (g not in ('authorization', 'sponsorship') or not region or region & places)]
                           for g in gates}
                ids = sorted({fid for found in matches.values() for fid in found})
                row.update(kind='logistics', answered=all(matches.values()), fact_ids=ids)
            else:
                ids = skill_matches(group, name, quote, skill_facts)
                row.update(kind='skill', evidence='present' if ids else 'absent', fact_ids=ids)
            rows[group].append(row)
    skills = [r for r in rows['must'] if r['kind'] == 'skill']
    logistics = [r for r in rows['must'] if r['kind'] == 'logistics']
    supported = sum(bool(r['fact_ids']) for r in skills)
    answered = sum(r['answered'] for r in logistics)
    return dict(criteria=rows, supported_skills=supported, unsupported_skills=len(skills) - supported,
                logistics_answered=answered, logistics_missing=len(logistics) - answered,
                skill_fraction=supported / len(skills) if skills else None)
