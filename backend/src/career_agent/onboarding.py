"""First-run prompts and the facts that feed applications and Finder."""
import json
from pathlib import Path
from typing import TypedDict

from .career_interview import _answer_fact, _money, next_questions
from .profile_projection import usable


class Question(TypedDict):
    id: str
    question: str
    why: str
    type: str
    answer: str
    fact_id: str | None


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


def _display(key, value):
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
    saved = {f['key']: f for f in facts if usable(f)}
    result = []
    for name, keys in FIRST_RUN.items():
        prompt = PROMPTS[name]
        result.append(Question(
            id=name, question=prompt['question'], type=prompt['type'], why=prompt['why'],
            answer=' '.join(_display(key, saved[key]['value']) for key in keys if key in saved),
            fact_id=saved[keys[0]]['id'] if len(keys) == 1 and keys[0] in saved else None,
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
    from .finder.options import ROLES, Selections, unique
    from .finder.queue import parse_settings, stored_settings

    row = db.execute("SELECT payload FROM records WHERE scope=? AND kind='settings' AND id='finder_criteria'",
                     (scope,)).fetchone()
    saved = parse_settings(json.loads(row[0]) if row else None)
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
    _write(db, scope, 'settings', 'finder_criteria', stored_settings(updated), stamp)
