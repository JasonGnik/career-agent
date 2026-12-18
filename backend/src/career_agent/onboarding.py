"""First-run prompts and the facts that feed applications and Finder."""
import json
from datetime import date, timedelta
from pathlib import Path
from typing import TypedDict

from .career_interview import DECLINE, PROMPTS as INTERVIEW_PROMPTS, _answer_fact, _money, _question_identity, next_questions
from .deck_answers import answer_key, answer_memory, matching_rule, private_profile, profile_filename
from .finder.options import ROLES, Selections, migrate, unique
from .finder.preferences import load_preferences
from .finder.queue import parse_settings, stored_settings
from .intake_claims import OFFICE_KEY
from .profile_facts import profile_facts
from .profile_import import location_parts
from .profile_projection import flatten_application, usable


class Question(TypedDict):
    id: str
    question: str
    why: str
    type: str
    answer: str
    fact_id: str | None
    source: str | None


FIRST_RUN: dict[str, tuple[str, ...]] = {
    'legal_name': ('identity.first_name', 'identity.last_name'),
    'email': ('identity.email',),
    'phone': ('identity.phone',),
    'city': ('identity.city',),
    'target_roles': ('criteria.target_roles',),
    'locations': ('criteria.locations',),
    'workplace_types': ('criteria.remote',),
    'salary_floor': ('criteria.salary_floor',),
    'work_authorization': ('application.work_authorization.United States',),
    'sponsorship': ('application.visa_sponsorship.United States',),
    'start_date': ('criteria.start_date',),
    'daily_apply_cap': (),
    'autonomy_level': (),
}
FACT_KEYS = {key for keys in FIRST_RUN.values() for key in keys}
path = Path(__file__).with_name('onboarding_questions.json')
if not path.is_file():
    path = path.parents[2] / path.name
PROMPTS = {q['id']: q for q in json.loads(path.read_text(encoding='utf-8'))['questions']}


def _finder_answers(saved):
    if not saved or saved.get('from_interview'):
        return {}
    criteria = parse_settings(saved)
    if isinstance(criteria, Selections):
        roles = [*criteria.role_categories, *criteria.custom_roles]
        cities, workplace = criteria.cities, criteria.workplace
    else:
        roles = criteria.target_roles or criteria.seed_titles
        cities, workplace = criteria.locations, migrate(criteria).workplace
    return {
        'criteria.target_roles': roles,
        'criteria.locations': ['Remote'] if not cities and workplace == ['Remote'] else cities,
        'criteria.remote': [mode.lower().replace('-', '') for mode in workplace],
        'criteria.salary_floor': {'amount': criteria.salary_min, 'currency': 'USD'} if criteria.salary_min is not None else None,
    }


def _apply_answers(path):
    try:
        private = private_profile(path)
    except (ValueError, OSError):
        return {}
    values = flatten_application(private.model_dump(exclude_unset=True))
    if private.date_of_birth:
        values['identity.date_of_birth'] = private.date_of_birth
    if private.location:
        location = location_parts(private.location) if isinstance(private.location, str) else private.location.model_dump()
        if city := location.get('city'):
            values['identity.city'] = city
    if private.salary_floor is not None:
        values['criteria.salary_floor'] = {'amount': private.salary_floor, 'currency': 'USD'}
    if 'start_date_offset_days' in private.model_fields_set:
        values.setdefault('criteria.start_date', (date.today() + timedelta(days=private.start_date_offset_days)).isoformat())
    if private.work_authorized_us is not None:
        values['application.work_authorization.United States'] = private.work_authorized_us
    if private.needs_sponsorship is not None:
        values['application.visa_sponsorship.United States'] = private.needs_sponsorship
    if 'eeo_policy' in private.model_fields_set:
        for key in INTERVIEW_PROMPTS:
            if key.startswith('application.eeo.'):
                values.setdefault(key, DECLINE)
    if 'salary_policy' in private.model_fields_set:
        values.setdefault('application.salary_expectation', private.salary_policy)
    travel = matching_rule('what percent of travel are you available for', private.standard_answers)
    if travel and travel.answer and not travel.flag:
        values['criteria.travel_limit'] = _answer_fact([], 'criteria.travel_limit', travel.answer, 'interview')['value']
    return {key: value for key, value in values.items() if key in FACT_KEYS or key in INTERVIEW_PROMPTS
            or key == 'identity.date_of_birth' or key.startswith(('application.work_authorization.',
            'application.visa_sponsorship.', 'application.answer_preferences.', 'application.eeo.'))}


def interview_facts(store, scope):
    """Resolve saved answers for display only. Never promote defaults or Finder answers to employer evidence."""
    facts = profile_facts(store, scope)
    known = {_question_identity(f['key']) for f in facts if usable(f) or f['status'] in ('declined', 'conflict')}

    def add(source, values):
        for key, value in values.items():
            identity = _question_identity(key)
            if identity in known or value is None or value == '' or value == []:
                continue
            known.add(identity)
            facts.append(dict(id=None, key=key, value=value, source_kind=source, category=key.split('.')[0],
                              confidence=1, status='active'))

    if any(f['key'] == OFFICE_KEY and usable(f) and f['value'] == 'Yes' for f in facts):
        add('Work preferences', {'application.willing_to_relocate': True})
    add('Finder', _finder_answers(store.get(scope, 'settings', 'finder_criteria')))
    root = store.app_path.parent
    add('Apply profile', _apply_answers(root / profile_filename(store, scope)))
    if scope == 'local-candidate' and (root / 'finder-preferences.json').is_file():
        try:
            us = load_preferences(store, scope).work_authorization.get('united states')
        except (ValueError, OSError):
            us = None
        if us:
            add('Finder', {'application.work_authorization.United States': us.authorized,
                           'application.visa_sponsorship.United States': us.needs_sponsorship})
    eligibility = {'application.work_authorization.United States': 'work_authorization:United States',
                   'application.visa_sponsorship.United States': 'visa_sponsorship:United States:both'}
    if any(_question_identity(key) not in known for key in eligibility):
        memories = answer_memory(store, scope)
        for key, identity in eligibility.items():
            if row := memories.get(answer_key(identity)):
                add('Answer memory', {key: {'yes': True, 'no': False}.get(row['answer'].strip().casefold())})
    return facts


def _display(key, value):
    if value == []:
        return 'No preference'
    if key == 'criteria.remote':
        return '; '.join(item.title() for item in value)
    if isinstance(value, bool):
        return 'yes' if value else 'no'
    if isinstance(value, list):
        return '; '.join(value)
    if isinstance(value, dict):
        return str(value['amount']) if value['currency'] == 'USD' else ''
    return value


def questions(facts) -> list[Question]:
    saved = {_question_identity(f['key']): f for f in facts if usable(f)}
    result = []
    for name, keys in FIRST_RUN.items():
        prompt = PROMPTS[name]
        rows = [saved[_question_identity(key)] for key in keys if _question_identity(key) in saved]
        result.append(Question(
            id=name, question=prompt['question'], type=prompt['type'], why=prompt['why'],
            answer=' '.join(_display(row['key'], row['value']) for row in rows) if len(rows) == len(keys) else '',
            fact_id=rows[0]['id'] if len(keys) == 1 and rows else None,
            source=next((row['source_kind'] for row in rows if not row['id']), None),
        ))
    return result


def optional_questions(facts):
    return [q for q in next_questions(facts) if q['id'] not in FACT_KEYS]


def answer(facts, question_id, text):
    keys = FIRST_RUN.get(question_id)
    if not keys:
        raise ValueError('Unknown profile question.')
    if not text.strip() or len(text) > 4000:
        raise ValueError('Enter an answer of 1–4000 characters.')
    parts = text.strip().split(maxsplit=1) if question_id == 'legal_name' else [text]
    if len(parts) != len(keys):
        raise ValueError('Enter both your first and last name.')
    return [parse_answer(facts, key, part) for key, part in zip(keys, parts, strict=True)]


def parse_answer(facts, key, text):
    raw = text.strip()
    if key == 'criteria.salary_floor' and _money(raw) is None:
        raw = 'USD ' + raw
    fact = _answer_fact(facts, key, raw, 'interview')
    if not usable(fact):
        raise ValueError('Enter a valid answer or skip this question.')
    fact['quote'] = text
    return fact


def update_finder(db, scope, facts, fact, stamp):
    """Edit one Finder control alongside its fact. Preserve unrelated saved selections."""
    if fact['key'] not in {'criteria.target_roles', 'criteria.locations', 'criteria.remote', 'criteria.salary_floor'}:
        return
    from .applications import _write

    row = db.execute("SELECT payload FROM records WHERE scope=? AND kind='settings' AND id='finder_criteria'",
                     (scope,)).fetchone()
    previous = json.loads(row[0]) if row else None
    saved = parse_settings(previous)
    data = saved.model_dump()
    selections = isinstance(saved, Selections)
    value = fact['value']
    if fact['key'] == 'criteria.target_roles':
        roles = unique(value or [])
        if selections:
            presets = {r.casefold(): r for r in ROLES}
            categories = [presets[r.casefold()] for r in roles if r.casefold() in presets]
            custom = [r for r in roles if r.casefold() not in presets]
            data.update(role_list=unique([*categories, *custom, *saved.role_list]),
                        role_categories=categories, custom_roles=custom)
        else:
            data.update(target_roles=roles, seed_titles=roles)
    elif fact['key'] in {'criteria.locations', 'criteria.remote'}:
        if fact['key'] == 'criteria.remote':
            labels = {'onsite': 'On-site', 'hybrid': 'Hybrid', 'remote': 'Remote'}
            modes = [labels[item] for item in value or []]
        else:
            locations = unique(value or [])
            cities = [s for s in locations if s.casefold() != 'remote']
            data['cities' if selections else 'locations'] = cities
            modes = None
            if not any(f['key'] == 'criteria.remote' and usable(f) for f in facts):
                modes = ['On-site', 'Hybrid'] if cities else []
                if len(cities) != len(locations):
                    modes.append('Remote')
        if modes is not None:
            if selections:
                data.update(workplace=modes)
            else:
                data.update(remote_ok='Remote' in modes, local_workplace=[m for m in modes if m != 'Remote'])
    else:
        if value and (value['currency'] != 'USD' or value['amount'] > 300000):
            raise ValueError('Enter an annual salary floor in USD up to $300,000.')
        data.update(salary_min=value['amount'] if value else 0)
    updated = type(saved).model_validate(data)
    payload = stored_settings(updated)
    if not previous or previous.get('from_interview'):
        payload['from_interview'] = True
    _write(db, scope, 'settings', 'finder_criteria', payload, stamp)
