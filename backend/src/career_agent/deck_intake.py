"""Candidate edits to the existing private Apply profile and letter template."""
import fcntl
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

from .application_judgment import normalize, question_category
from .ats_consent import human_only
from .ats_drafting import LABELS, _fact
from .ats_schema import FormField
from .deck_answers import (ApplyProfile, configured_answer, estimated_salary, load_profile, matching_rule,
                           private_profile, writable_letter)
from .deck_defaults import default_file
from .deck_template import LEGACY_SLOTS, template_letter

CONTACT = {
    'first_name': 'First name', 'last_name': 'Last name', 'email': 'Email', 'phone': 'Phone',
    'location': 'Location', 'linkedin_url': 'LinkedIn', 'website': 'Website',
}
OPTIONAL = {'street_address': 'Street address', 'postal_code': 'Postal code', 'current_company': 'Current company'}
SETTINGS = {'salary_estimate_low': 'Desired salary range minimum', 'salary_estimate_high': 'Desired salary range maximum',
            'salary_floor': 'Salary floor', 'needs_sponsorship': 'Do you require US visa sponsorship?',
            'has_restrictive_agreement': 'Do you have a non-compete or restrictive agreement?'}
QUESTIONS = {
    'preferred_name': 'Preferred first name',
    'source': 'How did you hear about us?',
    'school': 'School',
    'degree': 'Degree',
    'major': 'Field of study',
    'graduation': 'Graduation date',
    'clearance_held': 'Do you currently hold a security clearance?',
    'clearance_eligible': 'Can you obtain or meet a clearance requirement?',
    'citizen': 'Are you a US citizen?',
    'shifts': 'Can you work nights and weekends?',
    'office': 'Can you work in person, including in a New York office?',
    'travel': 'Can you travel up to 25%?',
    'travel_amount': 'What percentage of travel are you available for?',
}


def exact_pattern(label):
    return '^' + re.escape(normalize(label).rstrip('?.: *')) + r'[?.: *]*$'


def row(key, label, value, note=''):
    text = ('Yes' if value else 'No') if isinstance(value, bool) else str(value) if value is not None else ''
    return dict(id=key, label=label, value=text, note=note)


def question_field(record):
    return FormField(id=record['id'], name='', label=record['label'], type='text', raw_type='text', required=True)


def answer_rows(store, scope, profile, cfg, private):
    for key, label in CONTACT.items():
        if key == 'location' and hasattr(cfg.location, 'city'):
            for part in ('city', 'state', 'country'):
                yield row('location.' + part, 'Location ' + part, profile.get(part))
        else:
            yield row(key, label, profile.get(key))
    for key, label in OPTIONAL.items():
        if profile.get(key) or key in private.model_fields_set:
            yield row(key, label, profile.get(key))
    for key, label in SETTINGS.items():
        value = profile.get(key) if key == 'has_restrictive_agreement' else getattr(cfg, key)
        if key == 'needs_sponsorship' and value is None:
            value = profile.get('visa_sponsorship', {}).get('United States')
        yield row(key, label, value)
    defaults = bundled_rules()
    covered = {pattern for label in QUESTIONS.values() for rules in (cfg.standard_answers, defaults)
               if (rule := matching_rule(normalize(label), rules)) for pattern in rule.match}
    for key, label in QUESTIONS.items():
        rule = matching_rule(normalize(label), cfg.standard_answers)
        yield row('rule:' + key, label, rule.answer if rule else None, rule.note if rule else '')
    extras = 0
    for record in sorted(store.all(scope, 'question_bank'), key=lambda q: (-q['count'], q['id'])):
        field = question_field(record)
        q = normalize(field.label)
        key = LABELS.get(q.rstrip('?.: *'))
        if (record['type'] in ('hidden', 'unsupported', 'file') or key in CONTACT or key in OPTIONAL
                or key in ('city', 'state', 'country', 'city_state', 'full_name')
                or any(re.search(pattern, q, re.I) for pattern in covered)
                or writable_letter(field) or human_only(field) or question_category(q) == 'demographic'):
            continue
        rule = matching_rule(q, cfg.standard_answers)
        fact = _fact(field, profile, {}, None, None, record.get('employer', ''))
        value = rule.answer if rule else fact[1] if fact else ''
        if fact and fact[0].startswith(('profile.has_restrictive_agreement', 'profile.visa_sponsorship.')):
            continue
        yield row('bank:' + record['id'], field.label, value)
        extras += 1
        if extras == 12:
            break


def bundled_rules():
    return ApplyProfile.model_validate_json(default_file('apply-profile.json').read_text(encoding='utf-8')).standard_answers


def private_apply_path(store, *parts):
    path = store.app_path.parent
    for part in parts:
        if Path(part).name != part or part in ('', '.', '..'):
            raise ValueError('Invalid private application path.')
        path /= part
        if path.is_symlink():
            raise ValueError('The private application path cannot be a symbolic link.')
    return path


def template_path(store):
    return private_apply_path(store, 'letter-template.md')


def profile_path(store):
    return private_apply_path(store, 'apply-profile.json')


def intake(store, scope):
    private = private_profile(profile_path(store))
    profile, _, cfg = load_profile(store, scope)
    path = template_path(store)
    template = (path if path.is_file() else default_file('letter-template.md')).read_text(encoding='utf-8')
    return dict(answers=list(answer_rows(store, scope, profile, cfg, private)),
                template=template)


def atomic_write(path, content):
    with NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as staged:
        temp = Path(staged.name)
        try:
            staged.write(content)
            staged.close()
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def save_intake(store, scope, key, value):
    value = value.strip()
    if key == 'template':
        placeholders = set(re.findall(r'\{([^{}]+)\}', value))
        if not value or LEGACY_SLOTS.search(value) or placeholders - {'role', 'company', 'name'}:
            raise ValueError('Enter a template using only the role, company, and optional name placeholders.')
        atomic_write(template_path(store), value + '\n')
        return {'value': value}

    path = profile_path(store)
    with private_apply_path(store, 'apply-profile.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        private = private_profile(path)
        profile, _, cfg = load_profile(store, scope)
        rows = {r['id']: r for r in answer_rows(store, scope, profile, cfg, private)}
        if key not in rows:
            raise ValueError('This application answer is unavailable. Reload your answers.')
        data = private.model_dump(exclude_unset=True)
        if key.startswith(('rule:', 'bank:')):
            label = rows[key]['label']
            defaults = bundled_rules() if key.startswith('rule:') else []
            bundled = matching_rule(normalize(label), defaults)
            aliases = bundled.match if bundled else []
            if key == 'rule:clearance_held':
                eligible = matching_rule(normalize(QUESTIONS['clearance_eligible']), defaults)
                if eligible:
                    # A question about obtaining an active clearance does not ask whether one is held.
                    guard = rf"^(?!.*(?:{'|'.join(eligible.match)}))"
                    aliases = [guard + '.*(?:' + pattern + ')' for pattern in aliases]
            patterns = list(dict.fromkeys([exact_pattern(label), *aliases]))
            if key == 'rule:preferred_name':
                patterns.append(r'^(?:preferred first name|preferred given name)[?.: *]*$')
            rules = data.get('standard_answers', [])
            data['standard_answers'] = [
                dict(match=patterns, answer=value or None),
                *(rule for rule in rules if rule['match'][0] != patterns[0]),
            ]
        elif key.startswith('location.'):
            data['location'] = {**cfg.location.model_dump(), key.split('.')[1]: value}
        elif key in ('needs_sponsorship', 'has_restrictive_agreement'):
            if value.casefold() not in ('yes', 'no'):
                raise ValueError('Enter Yes or No.')
            data[key] = value.casefold() == 'yes'
            value = 'Yes' if data[key] else 'No'
        elif key.startswith('salary_'):
            if value and not re.fullmatch(r'[0-9]{1,9}', value):
                raise ValueError('Enter a whole annual amount in dollars, without punctuation.')
            data[key] = int(value) if value else None
        else:
            data[key] = value
        validated = ApplyProfile.model_validate(data)
        atomic_write(path, validated.model_dump_json(exclude_unset=True, indent=2) + '\n')
    return {'value': value}


def manual_materials(store, scope, card):
    private = private_profile(profile_path(store))
    profile, _, cfg = load_profile(store, scope)
    rows = answer_rows(store, scope, profile, cfg, private)
    answers = {r['label']: r['value'] for r in rows if r['value'] and not r['id'].startswith(('salary_', 'bank:'))}
    if band := estimated_salary(cfg):
        answers['Desired salary range'] = f'${band[0]:,}–${band[1]:,}'
    fields = [FormField.model_validate(f) for f in (card.get('form') or {}).get('fields', [])]
    for field in fields:
        value = (card.get('answers') or {}).get(field.id, {}).get('value')
        if (field.type in ('file', 'hidden', 'unsupported') or field.survey or human_only(field)
                or writable_letter(field) or question_category(field.label) == 'demographic'):
            continue
        if not value:
            configured = configured_answer(field, normalize(field.label), cfg.standard_answers)
            value = configured.value if configured else None
        if not value:
            continue
        options = {o.value: o.label for o in field.options}
        values = value if isinstance(value, list) else [value]
        answers[field.label] = ', '.join(options.get(v, v) for v in values)
    name = ' '.join(profile[key] for key in ('first_name', 'last_name') if profile.get(key))
    letter = card.get('letter')
    if not letter and card['job'].get('company') and card['job'].get('title'):
        letter, _ = template_letter(template_path(store), card['job'], name, fields)
    return dict(answers=answers, letter=letter or '')
