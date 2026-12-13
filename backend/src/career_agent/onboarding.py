"""First-run prompts and the facts that feed applications and Finder."""
import json
from pathlib import Path
from typing import TypedDict

from .career_interview import _answer_fact, _money, _question_identity, next_questions, suggested_answer
from .finder.options import ROLES, Selections, unique
from .finder.preferences import load_preferences
from .finder.queue import parse_settings, stored_settings
from .memory_ingest import LOCAL_SCOPE, profile_inputs
from .profile_facts import profile_facts
from .profile_projection import usable, with_availability


class Question(TypedDict):
    id: str
    question: str
    why: str
    type: str
    answer: str
    fact_id: str | None
    source: str | None
    resolution: str
    suggested_answer: str | None
    source_label: str | None
    evidence_ids: list[str]
    memory_revision: int
    conflicting_answers: list[dict]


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


def interview_facts(store, scope):
    return interview_snapshot(store, scope)[0]


def interview_snapshot(store, scope):
    """Only explicit facts settle a question. Finder-only eligibility is a suggestion."""
    from .deck_answers import answer_memory

    with store.db() as db:
        try:
            _, facts = profile_inputs(store, scope, db=db)
        except (ValueError, OSError):
            facts = profile_facts(store, scope, db=db)
        memory = answer_memory(store, scope, db=db)
    facts = with_availability(facts)
    if scope == LOCAL_SCOPE and (store.app_path.parent / 'finder-preferences.json').is_file():
        known = {_question_identity(f['key']) for f in facts if usable(f) or f['status'] in ('declined', 'conflict')}
        try:
            us = load_preferences(store, scope).work_authorization.get('united states')
        except (ValueError, OSError):
            us = None
        if us:
            for field, value in [('work_authorization', us.authorized), ('visa_sponsorship', us.needs_sponsorship)]:
                key = f'application.{field}.United States'
                if value is not None and _question_identity(key) not in known:
                    facts.append(dict(id=None, key=key, value=value, category='application', source_kind='finder',
                                      confidence=.85, status='active'))
    return facts, memory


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


SOURCES = {'apply_profile': 'Apply profile', 'finder': 'Finder', 'resume': 'Résumé',
           'linkedin': 'LinkedIn', 'user_edit': 'Profile edit', 'interview': 'Interview'}


def questions(facts, *, memory=None) -> list[Question]:
    observed = {}
    for row in facts:
        if usable(row) or row['status'] in ('conflict', 'declined'):
            observed.setdefault(_question_identity(row['key']), []).append(row)
    result = []
    for name, keys in FIRST_RUN.items():
        prompt = PROMPTS[name]
        groups = [observed.get(_question_identity(key), []) for key in keys]
        selected = [max(group, key=lambda f: f['confidence']) for group in groups if group]
        rows = [row for group in groups for row in group]
        answer = ''
        state = 'ask'
        if any(row['status'] == 'declined' for row in rows):
            state = 'declined'
        elif any(row['status'] == 'conflict' for row in rows):
            state = 'conflict'
            if name == 'salary_floor':
                answer = next((_display(row['key'], row['value']) for row in rows if row['source_kind'] == 'finder'), '')
        elif selected and len(selected) == len(keys):
            answer = ' '.join(_display(row['key'], row['value']) for row in selected)
            if name == 'workplace_types' and selected[0]['source_kind'] == 'finder':
                labels = selected[0].get('quote', '').split('; ')
                if [s.lower().replace('-', '') for s in labels] == selected[0]['value'] and 'On-site' in labels:
                    answer = '; '.join(labels)
            state = 'resolved' if min(row['confidence'] for row in selected) >= .95 else 'confirm'
        source = SOURCES.get(selected[0]['source_kind']) if selected else None
        evidence = [row['id'] for row in rows if row['id']]
        if state == 'ask' and len(keys) == 1 and (suggestion := suggested_answer(memory, keys[0])):
            state, answer = 'confirm', suggestion['suggested_answer']
            source, evidence = suggestion['source_label'], suggestion['evidence_ids']
        result.append(Question(
            id=name, question=prompt['question'], type=prompt['type'], why=prompt['why'],
            answer=answer, resolution=state, suggested_answer=answer if state == 'confirm' else None,
            fact_id=selected[0]['id'] if len(keys) == 1 and selected and name != 'start_date' else None,
            source=source, source_label=source, evidence_ids=evidence,
            memory_revision=memory.revision if memory is not None else 0,
            conflicting_answers=[dict(answer=_display(row['key'], row['value']),
                                      source=SOURCES.get(row['source_kind']), date=row['created_at'][:10])
                                 for row in rows if row['value'] is not None] if state == 'conflict' else [],
        ))
    return result


def optional_questions(facts, *, memory=None):
    return [q for q in next_questions(facts, memory=memory) if q['id'] not in FACT_KEYS]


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
