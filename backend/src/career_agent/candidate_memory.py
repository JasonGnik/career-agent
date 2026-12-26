"""Cited projections of current applicant facts for otherwise unanswered fields."""
from hashlib import sha256
import re

from .application_judgment import normalize
from .ats_drafting import Answer, compatible_answer, conflicting_answers, outside_applicant_section, residence_conflict
from .confirmed_memory import RESIDENCE_COMPONENTS, question_family
from .profile_import import STATE_ABBREVIATIONS
from .profile_projection import country_name, fact_key

_CONTACT = {'city', 'state', 'country', 'postal_code', 'linkedin_url', 'github_url',
            'portfolio_url', 'website', 'first_name', 'last_name', 'email', 'phone', 'street_address'}
_TYPES = {'url': {'linkedin_url', 'github_url', 'portfolio_url', 'website'},
          'phone': {'phone'}, 'email': {'email'}}


def private_evidence(private, profile, rows, filename):
    """Bind each explicit setting to its version. Defaults are never evidence."""
    supplied = private.model_dump(exclude_unset=True)
    location = supplied.get('location')
    if isinstance(location, dict):
        supplied.update(location)
    result = {}
    for key in _CONTACT:
        value = supplied.get(key)
        if not value or value != profile.get(key):
            continue
        if any(row['key'] == fact_key(key) and row['status'] != 'superseded'
               and (row['status'] != 'active' or row['value'] != value) for row in rows):
            continue
        path = 'location.' + key if isinstance(location, dict) and key in location else key
        ref = filename + '#' + path
        version = sha256((ref + '\0' + value).encode()).hexdigest()
        result['profile.' + key] = [dict(id=version, key=fact_key(key), source_kind='apply_profile',
                                         source_ref=ref, quote=value)]
    return result


def _residence_test(label, profile):
    label = re.sub(r'^this is a remote role open only to candidates who currently live in the united states\. ', '', label)
    label = label.replace('one of the fifty united states or the district of columbia', 'the united states')
    if country_name(profile.get('country') or '') != 'United States':
        return None
    state = normalize(profile.get('state') or '')
    if listed := re.fullmatch(r'do you live in one of the following states\? ([a-z, ]+)', label):
        names = {name.casefold(): code.lower() for name, code in STATE_ABBREVIATIONS.items()}
        states = [name.strip().removeprefix('and ').removesuffix(' state') for name in listed[1].split(',')]
        if all(name in names for name in states) and state in set(names) | set(names.values()):
            return ('Yes' if names.get(state, state) in {names[name] for name in states} else 'No'), ('state', 'country')
    match = re.fullmatch(r'(?:are you (?:currently )?(?:based|living|located|residing)|'
                         r'do you (?:currently )?(?:live|reside)) in (?:the )?([a-z. ]+)', label)
    if not match:
        return None
    target = match[1]
    if country_name(target) == 'United States':
        return 'Yes', ('country',)
    for name, code in STATE_ABBREVIATIONS.items():
        if target == 'state of ' + name.casefold() and state in (name.casefold(), code.casefold()):
            return 'Yes', ('state', 'country')


def candidate_answer(field, profile, evidence):
    if (normalize(field.description).strip().rstrip('.…') not in ('', 'select', 'choose one')
            or field.alternative_group or field.survey or field.file_upload
            or outside_applicant_section(field) or conflicting_answers(field.label, profile)):
        return None
    label = normalize(field.label).rstrip('?.: ')
    identity = question_family(label)
    if (field.type in ('boolean', 'single_select')
            and normalize(field.section) in ('', 'questions', 'application', 'application questions')
            and (test := _residence_test(label, profile))):
        text, keys = test
        if residence_conflict(keys, profile):
            return None
    elif (identity and identity.topic == 'familiarity' and not field.section
          and field.type in ('boolean', 'single_select')):
        keys = ('skill.' + identity.intent,)
        text = 'Yes'
    elif identity and identity.topic in ('contact', 'linkedin', 'employment'):
        if identity.topic == 'employment' and field.section:
            return None
        key = 'linkedin_url' if identity.topic == 'linkedin' else identity.intent
        if key == 'location':
            key = 'city_state_country' if profile.get('state') else 'city_country'
        if key not in _CONTACT and key not in RESIDENCE_COMPONENTS and key not in ('current_company', 'current_title'):
            return None
        if field.type not in ('text', 'textarea', 'location', 'single_select') and key not in _TYPES.get(field.type, ()):
            return None
        keys = RESIDENCE_COMPONENTS.get(key, (key,))
        if not all(profile.get(k) for k in keys):
            return None
        text = ', '.join(profile[k] for k in keys)
        if (key == 'state' and field.type == 'location'
                and country_name(profile.get('country') or '') == 'United States'
                and not residence_conflict(('country',), profile)):
            for name, code in STATE_ABBREVIATIONS.items():
                if text.upper() in (code, name.upper()):
                    text, keys = f'{name}, United States', ('state', 'country')
                    break
    else:
        return None
    citations = []
    for key in keys:
        rows = evidence.get('profile.' + key)
        if not rows or any(not row.get('id') or row.get('source_kind') not in
                           ('user_edit', 'interview', 'resume', 'apply_profile') for row in rows):
            return None
        citations.extend(rows)
    if not compatible_answer(field.type, text):
        return None
    if field.type == 'single_select':
        labels = {normalize(text)}
        if keys == ('state',):
            labels.update(normalize(name) for name, code in STATE_ABBREVIATIONS.items()
                          if normalize(code) == normalize(text))
        options = [o.value for o in field.options if o.value and normalize(o.label) in labels]
        if len(options) != 1:
            return None
        text = options[0]
    return Answer(value=text, source='candidate memory', needs_review=False, evidence=citations,
                  reason='Matched the cited facts in your profile.')
