"""Optional application facts. Use the same paths as résumé imports and the apply deck."""
import re

from .career_interview import DECLINE, RULES
from .profile_import import US_REGIONS, location_parts

EEO = {
    'pronouns': 'Pronouns', 'sexual_orientation': 'Sexual orientation', 'transgender': 'Transgender status',
    'veteran_spouse': 'Military spouse status', 'education': 'Voluntary education disclosure',
    'gender': 'Gender', 'race': 'Race', 'ethnicity': 'Ethnicity',
    'hispanic_or_latino': 'Hispanic or Latino', 'veteran': 'Veteran status', 'disability': 'Disability status',
}
CATALOG = {
    'Application answers': {
        'preferred_name': ('application.answer_preferences.preferred_name', 'Preferred name', 'Name to use when asked for a preferred name.'),
        'date_of_birth': ('identity.date_of_birth', 'Date of birth', 'Use YYYY-MM-DD for birth date and age checks.'),
        'gpa': ('application.answer_preferences.gpa', 'GPA', 'Enter a numeric GPA as it appears on your transcript.'),
        'address_type': ('application.answer_preferences.address_type', 'Address type', 'How should employers classify your address?'),
        'languages': ('application.answer_preferences.languages', 'Languages spoken', 'List languages and your proficiency in each.'),
        'ever_held_clearance': ('application.answer_preferences.ever_held_clearance', 'Security clearance history',
                                'Have you ever held a security clearance, including an expired one?'),
        'criminal_history': ('application.answer_preferences.criminal_history', 'Criminal convictions', 'Have you been convicted of a crime? Skip to answer individually.'),
    },
    'Standing answers': {
        key: ('application.answer_preferences.' + key, label, description)
        for key, (label, description) in RULES.items()
    },
    'Cover letters': {
        'cover_letters': ('application.cover_letters', 'Include cover letters', 'Should Apply prepare cover letters for you?'),
        'cover_letter_voice': ('application.cover_letter_voice', 'Cover letter voice',
                               'Describe the style for generated letters. Warm or formal also changes the default template.'),
    },
    'Address': {
        'location': ('identity.location', 'Home location', 'City, state or region, and country.'),
        'state': ('identity.state', 'Home state', 'Your current state or region.'),
        'country': ('identity.country', 'Home country', 'Your current country of residence.'),
        'phone_country': ('identity.phone_country', 'Phone country', 'Which country issued your phone number?'),
        'phone_country_code': ('identity.phone_country_code', 'Calling code', 'What is your international calling code?'),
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
        'current_start': ('experience.current.start', 'Current job start', 'When did you start this job?'),
        'current_duties': ('experience.current.bullet.duties', 'Current duties', 'What do you do there?'),
        'previous_company': ('experience.interview.company', 'Previous employer', 'Where did you work? For each job, tell me the title, employer and dates.'),
        'previous_title': ('experience.interview.title', 'Previous title', 'What was your title there?'),
        'previous_start': ('experience.interview.start', 'Previous job start', 'When did you start? Include month and year.'),
        'previous_end': ('experience.interview.end', 'Previous job end', 'When did you leave? Include month and year.'),
        'previous_duties': ('experience.interview.bullet.duties', 'Previous duties', 'What did you do there?'),
    },
    'Education': {
        'school': ('education.interview.school', 'School', 'For each school, tell me the degree, subject, school and dates.'),
        'credential': ('education.interview.degree', 'Credential', 'What degree or certificate did you earn?'),
        'major': ('education.interview.discipline', 'Major', 'What did you study?'),
        'school_dates': ('education.interview.dates', 'School dates', 'Include start and end month and year, or expected graduation.'),
    },
    'References': {
        'reference': ('references.interview.contact', 'Professional reference',
                      'With permission, say “my reference is” before each name, relationship and contact details. Review before sharing.'),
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
for key in ('cover_letters', 'criminal_history', 'ever_held_clearance', *RULES):
    FIELDS[key].update(kind='boolean')
APP_KEYS = {key: path for items in CATALOG.values() for key, (path, _, _) in items.items()}
_HISTORY = {path: key for key, path in APP_KEYS.items() if '.interview.' in path}


def history_field(path):
    """Row one keeps the original chip IDs. Later chips use their profile paths directly."""
    if m := re.fullmatch(r'(\w+\.interview)([0-9]+)(\..+)', path):
        if key := _HISTORY.get(m[1] + m[3]):
            template = FIELDS[key]
            return dict(template, label=f"{template['label']} {m[2]}")


def history_fields(keys):
    return {path: field for path in keys if (field := history_field(path))}


def degree_level(degree):
    for level, pattern in [('doctorate', r'ph\.?d|doctorate'), ('master', r'master(?:s)?|mba|m\.?[as]'),
                           ('bachelor', r'bachelor(?:s)?|b\.?[as]'), ('associate', 'associate|aa|as')]:
        if re.match(rf'({pattern})\b', degree, re.I):
            return level


def _row_key(key, row):
    if row == 1:
        return key
    return APP_KEYS[key].replace('.interview.', f'.interview{row}.')


def _row(fields, existing, answers, active):
    """Reuse matching rows and attach follow-up labels to this turn's last entry."""
    if not fields or APP_KEYS.get(next(iter(fields))) not in _HISTORY:
        return fields
    group = FIELDS[next(iter(fields))]['group']
    anchor = next((k for k in ('previous_company', 'school', 'reference') if k in fields), None)
    if not anchor:
        return {_row_key(k, active.get(group, 1)): v for k, v in fields.items()}
    row = 1
    while True:
        entry = {_row_key(key, row): value for key, value in fields.items()}
        saved = {key: answers.get(key, existing.get(key)) for key in entry}
        if not saved[_row_key(anchor, row)] or all(
            not saved[key] or saved[key].casefold() == value.casefold() for key, value in entry.items()
        ):
            active[group] = row
            return entry
        row += 1


LABELS = {spec['label'].casefold(): key for key, spec in FIELDS.items()}
LABELS.update({'zip code': 'postal_code', 'current job title': 'current_title', 'reference': 'reference',
               'previous company': 'previous_company', 'country of residence': 'country'})
_CUE = '|'.join(map(re.escape, sorted(LABELS, key=len, reverse=True)))
_PREFIX = re.compile(rf"^(?:my )?({_CUE})\b(?: is| was| are)?[ :,]+(.+)$", re.I)
_SPLIT = re.compile(rf'[;\n]|\.(?=\s|$)|,\s*(?=(?:my )?(?:{_CUE})\b)', re.I)
_DECLINE = re.compile(r'(?:i )?(?:prefer not to (?:say|disclose|answer)|decline(?: to (?:answer|disclose))?)', re.I)
_DATE = r'(?:[a-z]{3,9} )?\d{4}'
_JOB = re.compile(
    rf"^(?:i )?(?:also )?(?:work(?:ed)? as|was(?: as)?) (?:an? )?(.+?) (?:at|for) (.+?),? from ({_DATE}) (?:to|until|through) ({_DATE})$", re.I)
_EDUCATION = re.compile(
    rf"^(?:i )?(?:also )?(?:earned|got|have) (?:an? )?(.+?) in (.+?) (?:from|at) (.+?),? (?:in|from) ({_DATE}(?: to {_DATE})?)$", re.I)
_REFERENCE = re.compile(
    r'(?:my )?(?:(?:first|second|third|other|next|another) )?(?:professional )?reference'
    r'(?: (?:one|two|three|\d+))?(?: is)?[ :,]+', re.I)
_BREAK = re.compile(
    rf'(?:,\s*|(?<!\.) and |(?<=\d{{4}}) +)(?:and )?(?=(?:then |before that,? )?'
    rf'(?:(?:i )?(?:also )?(?:work(?:ed)? as|was an? |earned|got)\b|{_REFERENCE.pattern}))',
    re.I)
_URL = re.compile(r'(?:https?://)?[\w.-]+\.[a-z]{2,}(?:/\S*)?', re.I)


def _answer(key, value):
    if FIELDS.get(key, {}).get('kind') == 'boolean':
        return {'yes': True, 'no': False}.get(value.casefold())
    if key == 'cover_letter_voice':
        return value.casefold()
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
        if (value := _answer(key, m[2])) is not None:
            return {key: value}
    return {}


def partition(text, existing):
    """Keep references and other scoped answers out of candidate identity matching."""
    answers = {}
    conflicts = set()
    remaining = []
    reference = None
    active = {}
    for part in _SPLIT.split(_BREAK.sub(';', text)):
        if not part.strip():
            continue
        sentence = re.sub(r'^(?:(?:um+|uh+|okay|so|then|before that|and)[ ,]+)+', '', part.strip(), flags=re.I)
        if reference and re.match(r"(?:his|her|their|you can reach (?:her|him|them))\b", sentence, re.I):
            answers[reference] += '. ' + sentence
            continue
        if m := _REFERENCE.match(sentence):
            contact = sentence[m.end():]
            if not contact:
                continue
            if reference and re.fullmatch(r'\S+@\S+', contact) and re.fullmatch(r'\S+@\S+', answers[reference]):
                conflicts.add(reference)
                continue
            fields = _row({'reference': contact}, existing, answers, active)
            reference = next(iter(fields))
        else:
            fields = _row(_facts(sentence), existing, answers, active)
        if not fields and re.search(r'\breferences?\b', sentence, re.I):
            continue
        if not fields:
            remaining.append(sentence)
        for key, value in fields.items():
            if key in answers and value != answers[key]:
                conflicts.add(key)
            answers[key] = value
    return answers, conflicts, '. '.join(remaining)


def is_reference(key):
    return key == 'reference' or (key or '').startswith('references.interview')


def focused_answer(key, text):
    clean = text.strip(' .')
    if not clean or clean.casefold() in ('skip', 'pass', 'later'):
        return {}
    if is_reference(key) and (m := _REFERENCE.match(clean)):
        clean = clean[m.end():]
    value = _answer(key, clean)
    return {key: value} if value is not None else {}
