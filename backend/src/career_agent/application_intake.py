"""Optional application facts. Use the same paths as résumé imports and the apply deck."""
import re

from .career_interview import DECLINE
from .profile_import import US_REGIONS, location_parts

EEO = {
    'gender': 'Gender', 'race': 'Race', 'ethnicity': 'Ethnicity',
    'hispanic_or_latino': 'Hispanic or Latino', 'veteran': 'Veteran status', 'disability': 'Disability status',
}
CATALOG = {
    'Address': {
        'location': ('identity.location', 'Home location', 'City, state or region, and country.'),
        'state': ('identity.state', 'Home state', 'Your current state or region.'),
        'country': ('identity.country', 'Home country', 'Your current country of residence.'),
        'street_address': ('identity.street_address', 'Street address', 'Your street address, including unit if any.'),
        'postal_code': ('identity.postal_code', 'Postal code', 'Your ZIP or postal code.'),
        'work_countries': ('application.work_countries', 'Work countries', 'Where do you intend to work from? Separate countries with commas.'),
    },
    'Links': {
        'github_url': ('identity.github_url', 'GitHub', 'Your public GitHub profile URL.'),
        'portfolio_url': ('identity.portfolio_url', 'Portfolio', 'A link to your work.'),
        'website': ('identity.website', 'Website', 'Your personal site.'),
    },
    'Work history': {
        'current_title': ('application.current_title', 'Current title', 'What is your current job title?'),
        'previous_company': ('experience.interview.company', 'Previous employer', 'Who was your most recent previous employer?'),
        'previous_title': ('experience.interview.title', 'Previous title', 'What was your title there?'),
        'previous_start': ('experience.interview.start', 'Previous job start', 'When did you start? Include month and year.'),
        'previous_end': ('experience.interview.end', 'Previous job end', 'When did you leave? Include month and year.'),
        'previous_duties': ('experience.interview.bullet.duties', 'Previous duties', 'What did you do there?'),
    },
    'Education': {
        'school': ('education.interview.school', 'School', 'Which school did you attend?'),
        'credential': ('education.interview.degree', 'Credential', 'What degree or certificate did you earn?'),
        'major': ('education.interview.discipline', 'Major', 'What did you study?'),
        'school_dates': ('education.interview.dates', 'School dates', 'Include start and end month and year, or expected graduation.'),
    },
    'References': {
        'reference': ('references.interview.contact', 'Professional reference',
                      'With their permission, give a name, relationship and contact details. Review before sharing.'),
    },
    'Voluntary disclosures': {
        'eeo_' + key: ('application.eeo.' + key, label,
                       'Optional. Give the answer to use, say “prefer not to say”, or skip to leave it blank.')
        for key, label in EEO.items()
    },
}
FIELDS = {
    key: dict(group=group, label=label, description=description, kind='text', options={})
    for group, items in CATALOG.items() for key, (_, label, description) in items.items()
}
APP_KEYS = {key: path for items in CATALOG.values() for key, (path, _, _) in items.items()}
LABELS = {spec['label'].casefold(): key for key, spec in FIELDS.items()}
LABELS.update({'zip code': 'postal_code', 'current job title': 'current_title', 'reference': 'reference',
               'previous company': 'previous_company', 'country of residence': 'country'})
_CUE = '|'.join(map(re.escape, sorted(LABELS, key=len, reverse=True)))
_PREFIX = re.compile(rf"^(?:my )?({_CUE})\b(?: is| was| are)?[ :,]+(.+)$", re.I)
_SPLIT = re.compile(rf'[;\n]|\.(?=\s|$)|,\s*(?=(?:my )?(?:{_CUE})\b)', re.I)
_DECLINE = re.compile(r'(?:i )?(?:prefer not to (?:say|disclose|answer)|decline(?: to (?:answer|disclose))?)', re.I)
_DATE = r'(?:[a-z]{3,9} )?\d{4}'
_JOB = re.compile(
    rf"^(?:i )?(?:worked|was) as (?:an? )?(.+?) (?:at|for) (.+?) from ({_DATE}) (?:to|until|through) ({_DATE})$", re.I)
_EDUCATION = re.compile(
    rf"^(?:i )?(?:earned|got|have) (?:an? )?(.+?) in (.+?) from (.+?) (?:in|from) ({_DATE}(?: to {_DATE})?)$", re.I)
_URL = re.compile(r'(?:https?://)?[\w.-]+\.[a-z]{2,}(?:/\S*)?', re.I)


def _answer(key, value):
    if key.startswith('eeo_'):
        if _DECLINE.fullmatch(value):
            return DECLINE
        if re.search(r"\b(?:skip|unsure|maybe|rather not|not sure|don't want|do not want|pass|prefer not|not answering)\b", value, re.I):
            return None
    if key in ('github_url', 'portfolio_url', 'website'):
        url = re.sub(r'\s+dot\s+', '.', value, flags=re.I)
        url = re.sub(r'\s+slash\s+', '/', url, flags=re.I)
        if not _URL.fullmatch(url):
            return None
        return url if '://' in url else 'https://' + url
    return value


def _facts(sentence):
    if re.fullmatch(r'(?:i )?(?:decline|prefer not to answer) (?:all )?(?:eeo|voluntary disclosures|demographic questions)', sentence, re.I):
        return {'eeo_' + key: DECLINE for key in EEO}
    if len(sentence) <= 500 and (m := _JOB.fullmatch(sentence)):
        return dict(previous_title=m[1], previous_company=m[2], previous_start=m[3], previous_end=m[4])
    if len(sentence) <= 500 and (m := _EDUCATION.fullmatch(sentence)):
        return dict(credential=m[1], major=m[2], school=m[3], school_dates=m[4])
    if m := re.fullmatch(r'(?:i live in|i am based in|home location(?: is)?) (.+)', sentence, re.I):
        parts = location_parts(m[1])
        if (parts.get('state') in US_REGIONS and len(m[1].split()) <= 9
                and len(parts) == len(m[1].split(','))):
            return dict(location=m[1], **parts)
    if m := re.fullmatch(r"i(?:'m| am) (?:currently )?an? ([^,]{1,150}?) at ([^,]{1,150})", sentence, re.I):
        if not re.search(r'\b(?:looking|student|citizen|resident|visa|and|but|for|dot|least|moment)\b', sentence, re.I):
            return dict(current_title=m[1], current_company=m[2])
    if m := _PREFIX.match(sentence):
        key = LABELS[m[1].casefold()]
        if value := _answer(key, m[2]):
            return {key: value}
    return {}


def partition(text):
    """Keep references and other scoped answers out of candidate identity matching."""
    answers = {}
    conflicts = set()
    remaining = []
    for part in _SPLIT.split(text):
        sentence = re.sub(r'^(?:(?:um+|uh+|okay|so)[ ,]+)+', '', part.strip(), flags=re.I)
        if 'reference' in answers and re.match(r"(?:his|her|their|you can reach (?:her|him|them))\b", sentence, re.I):
            answers['reference'] += '. ' + sentence
            continue
        fields = _facts(sentence)
        if 'credential' in fields and 'school' in fields:
            remaining.append('I have a ' + fields['credential'])
        if not fields and re.search(r'\breferences?\b', sentence, re.I):
            continue
        if not fields:
            remaining.append(sentence)
        for key, value in fields.items():
            if key in answers and value != answers[key]:
                conflicts.add(key)
            answers[key] = value
    return answers, conflicts, '. '.join(remaining)


def focused_answer(key, text):
    clean = text.strip(' .')
    if not clean or clean.casefold() in ('skip', 'pass', 'later'):
        return {}
    if key == 'reference':
        clean = re.sub(r'^(?:my )?(?:professional )?reference(?: is)?[ :,]+', '', clean, flags=re.I)
    value = _answer(key, clean)
    return {key: value} if value else {}
