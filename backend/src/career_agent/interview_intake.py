"""Keep proposed answers private to the interview until the candidate confirms them."""
from datetime import date
import re

from pydantic import Field

from . import application_intake, form_questions, onboarding, voice_call, voice_resume
from .applications import _write
from .career_interview import _answer_fact, known_values
from .finder.options import search_terms
from .finder.rule_profile import PLACES, Profile
from .interview_adapter import publish
from .interview_schema import DEFAULT_RULES, DEFAULTS, FIELDS, LABELS, VALIDATOR, build_profile, conflicts, criterion
from .interview_text import CORRECTION, SKIP, interpret
from .models import StrictModel
from .profile_facts import _manual_fact, _replace, _save_correction, profile_facts
from .profile_import import _slug
from .profile_projection import application_evidence, project_application, usable
from .store import now

OPTIONAL = set(application_intake.APP_KEYS) | {
    'current_company', 'linkedin_url', 'salary_expectation', 'has_restrictive_agreement',
    'management_experience', 'skills', 'domains',
}
APP_KEYS = {
    **application_intake.APP_KEYS,
    'email': 'identity.email', 'phone': 'identity.phone', 'city': 'identity.city',
    'experience_summary': 'profile.summary', 'linkedin_url': 'identity.linkedin_url',
    'authorized': 'application.work_authorization.United States',
    'work_authorization.needs_sponsorship': 'application.visa_sponsorship.United States',
    'start_date': 'criteria.start_date', 'notice_period': 'application.notice_period',
    'current_company': 'application.current_company', 'salary_expectation': 'application.salary_expectation',
    'willing_to_relocate': 'application.willing_to_relocate',
    'has_restrictive_agreement': 'application.has_restrictive_agreement',
}
AUTH = {'us_citizen': True, 'us_permanent_resident': True, 'no_us_authorization': False}


class Turn(StrictModel):
    text: str = Field(default='', max_length=16000)
    focus: str | None = None
    edits: dict = Field(default_factory=dict, max_length=len(FIELDS))
    confirm: bool = False
    prompt: str = Field(default='', max_length=16000)
    message: str = Field(default='', max_length=16000)
    resume_changes: list[str] | None = Field(default=None, max_length=len(FIELDS))


def _conversation(turns, turn, changed, values, missing, issues):
    if turn and (turn.text or turn.message):
        feedback = ''
        if turn.resume_changes is not None:
            changes = list(dict.fromkeys(turn.resume_changes))
            feedback = ('I found these details in your résumé.' if changes else
                        'I imported your résumé. It didn’t add any new details here.')
        else:
            changes = list(changed)
            if turn.text and not changes and not issues:
                feedback = ('We can come back to that.' if turn.focus in missing[1:] else
                            'I didn’t catch a new detail. Try naming the field or choose one below.')
        turns.append(dict(prompt=turn.prompt, message=turn.text or turn.message, changes=changes, feedback=feedback))
    available = set(values)
    for item in reversed(turns):
        item['changes'] = [key for key in item['changes'] if key in available]
        available.difference_update(item['changes'])
    return turns


def _education(facts):
    degrees = set()
    for key, degree in facts.items():
        if not key.startswith('education.') or not key.endswith('.degree'):
            continue
        dates = facts.get(key.removesuffix('degree') + 'dates', '')
        end = re.search(r'(\d{4})$', dates)
        if not end or int(end[1]) >= date.today().year or re.search('expected|pursuing|incomplete', degree + dates, re.I):
            continue
        degrees.add(application_intake.degree_level(degree))
    return next((d for d in reversed(FIELDS['degree.held']['options']) if d in degrees), None)


def _prefill(facts, target):
    known = {f['key']: f['value'] for f in facts if usable(f)}
    values = {k: known[path] for k, path in APP_KEYS.items() if path in known}
    values.update({path: known[path] for path in application_intake.history_fields(known)})
    if known.get('identity.first_name') and known.get('identity.last_name'):
        values['legal_name'] = known['identity.first_name'] + ' ' + known['identity.last_name']
    if 'work_countries' in values:
        values['work_countries'] = ', '.join(values['work_countries'])
    evidence = application_evidence(facts)
    for key in ('current_company', 'current_title'):
        if rows := evidence.get(key):
            values[key] = rows[0]['value']
    for field, key in [('salary_expectation', 'application.salary_expectation'),
                       ('pay.minimum_annual_usd', 'criteria.salary_floor')]:
        amount = known.get(key)
        values.pop(field, None)
        if isinstance(amount, dict) and amount.get('currency') == 'USD':
            if field == 'salary_expectation' or VALIDATOR.evolve(schema=criterion(field)).is_valid(amount['amount']):
                values[field] = amount['amount']
    if degree := _education(known):
        values['degree.held'] = degree
    if 'experience_summary' not in values:
        details = [v for k, v in known.items() if k.startswith('experience.')
                   and not k.startswith('experience.interview') and k.endswith(('.title', '.company'))]
        if details:
            values['experience_summary'] = ' · '.join(details)[:4000]
    if target:
        period = target.get('period', 'week')
        values.update(period=period, picks=target['limit'] // (7 if period == 'day' else 1))
    return values


def _answer(key, value):
    if key == 'legal_name':
        return onboarding.answer([], key, value)
    text = ('yes' if value else 'no') if isinstance(value, bool) else str(value)
    if key == 'salary_expectation':
        text = 'USD ' + text
    fact = _answer_fact([], APP_KEYS.get(key, key), text, 'interview')
    if not usable(fact):
        raise ValueError('Check the answer format.')
    return [fact]


def _validate(key, value, field):
    if key == 'salary_expectation' and value == 'posting':
        return
    if key in LABELS:
        if not VALIDATOR.evolve(schema=criterion(key)).is_valid(value):
            raise ValueError('Check the options and limits.')
    elif field['kind'] == 'number':
        if type(value) is not int or not field['min'] <= value <= field['max']:
            raise ValueError(f"Enter a whole number between {field['min']} and {field['max']}.")
    elif field['kind'] == 'boolean':
        if type(value) is not bool:
            raise ValueError('Choose yes or no.')
    elif field['kind'] == 'choice':
        if not isinstance(value, str) or value not in field['options']:
            raise ValueError('Choose an offered answer.')
    elif not isinstance(value, str) or not value.strip() or len(value) > {'display_name': 80, 'summary': 300}.get(key, 4000):
        raise ValueError('Check the text and length.')
    if key == 'phone' and not 7 <= len(re.sub(r'\D', '', value)) <= 15:
        raise ValueError('Include the area code and phone number.')
    if key in APP_KEYS or key == 'legal_name' or application_intake.history_field(key):
        project_application(_answer(key, value))


def _save(db, store, scope, values, profile, stamp, questions):
    rules = Profile.model_validate(profile['criteria'])
    facts = profile_facts(store, scope, db=db)
    existing = known_values(facts)
    imported = _prefill(facts, None)
    recorded = {fact['key'] for fact in facts if fact['status'] != 'superseded'}
    for skill in values.get('skills', []):
        path = 'skills.' + _slug(skill)
        if path not in recorded:
            _replace(db, scope, dict(category='skills', key=path, value=skill, source_kind='interview',
                                     source_ref='skills', quote=skill, confidence=1), stamp)
    for key in questions.keys() & values.keys():
        path = 'application.response.' + key
        if existing.get(path) != values[key]:
            _replace(db, scope, dict(category='application', key=path, value=values[key], source_kind='interview',
                                     source_ref=questions[key]['label'], quote=values[key], confidence=1), stamp)
    for key in ['legal_name', *APP_KEYS, *application_intake.history_fields(values)]:
        if key not in values:
            continue
        if key in ('experience_summary', 'current_company', *application_intake.APP_KEYS) and values[key] == imported.get(key):
            continue
        if key == 'salary_expectation' and values[key] == 'posting':
            if APP_KEYS[key] in existing:
                _replace(db, scope, _manual_fact(APP_KEYS[key], None), stamp)
            continue
        for fact in _answer(key, values[key]):
            if existing.get(fact['key']) != fact['value']:
                _save_correction(db, scope, facts, fact, stamp)
    search = {
        'target_roles': search_terms(rules),
        'locations': list(dict.fromkeys(
            'Remote' if place.startswith('remote_') else PLACES[place]['title']
            for tier in rules.locations.tiers for place in tier)),
        'remote': [mode.replace('_', '') for mode in values['work_modes']],
        'salary_floor': dict(amount=values['pay.minimum_annual_usd'], currency='USD'),
        'travel_limit': int(values['travel.cut_above'].split('_')[1]),
    }
    for key, value in search.items():
        path = 'criteria.' + key
        if existing.get(path) != value:
            _replace(db, scope, dict(category='criteria', key=path, value=value, source_kind='interview',
                                     source_ref=path, quote=str(value), confidence=1), stamp)
    project_application(profile_facts(store, scope, db=db))
    publish(db, scope, profile, store.get(scope, 'settings', 'finder_criteria'), values['picks'], values['period'], stamp)


def interview(store, scope, turn=None, *, voice=None, resume=None):
    if voice or resume:
        turn = Turn()
    with store.db() as db:
        if turn:
            db.execute('BEGIN IMMEDIATE')
        saved = store.get(scope, 'settings', 'interview') or {}
        staged = resume or saved.get('resume')
        document = staged['document'] if staged else store.get(scope, 'settings', 'finder_resume') or {}
        facts = onboarding.interview_facts(store, scope)
        base = _prefill(facts, store.get(scope, 'settings', 'weekly_target'))
        saved_replies = {k.removeprefix('application.response.'): v for k, v in known_values(facts).items()
                         if k.startswith(form_questions.PREFIX)}
        questions = form_questions.open_questions(store, scope, {**saved_replies, **saved.get('edits', {})})
        imported = staged['values'] if staged else {}
        history = application_intake.history_fields({**base, **imported, **saved.get('edits', {})})
        fields = {**FIELDS, **history, **questions}
        edits = {k: v for k, v in saved.get('edits', {}).items() if k in fields}
        base.update({k: v for k, v in saved_replies.items() if k in questions})
        finder = store.get(scope, 'settings', 'finder_criteria') or {}
        rules = finder.get('selections', {}).get('rule_profile')
        if rules:
            for key in LABELS:
                parent, dot, child = key.partition('.')
                value = rules.get(parent)
                if dot and value is not None:
                    value = value.get(child)
                if value is not None and VALIDATOR.evolve(schema=criterion(key)).is_valid(value):
                    base[key] = value
        invalid = {k: v for k, v in saved.get('invalid', {}).items() if k in fields}
        deferred = saved.get('deferred', [])
        rejected = []
        new_ceiling = None
        if voice:
            turn.edits, rejected, new_ceiling = voice_call.notes(voice, fields, _validate, {**base, **imported, **edits})
            for key in rejected:
                if key in fields:
                    invalid[key] = 'I couldn’t save the last answer. Check this field before confirming.'
        proposals = {}
        changed = {}
        if turn:
            if turn.confirm and (turn.text or turn.edits):
                raise ValueError('Review changes before confirming.')
            if turn.focus and turn.focus not in fields:
                raise ValueError('Choose an interview field.')
            if turn.focus in questions:
                reply = form_questions.dictated_answer(questions[turn.focus], turn.text)
                spoken = {turn.focus: reply} if reply and not SKIP.search(turn.text) else {}
                unclear = set()
            else:
                focus = turn.focus
                if CORRECTION.match(turn.text.strip()) and saved.get('turns'):
                    previous = saved['turns'][-1]['changes']
                    if len(previous) == 1 and previous[0] in FIELDS:
                        field = previous[0]
                        if field in ('city', 'phone', 'email', 'locations.tiers') or FIELDS[field]['kind'] == 'number':
                            focus = field
                spoken, unclear = interpret(turn.text, focus, {**base, **imported, **edits})
                history.update(application_intake.history_fields([*spoken, *unclear, *turn.edits]))
                fields.update(history)
            proposals = {**spoken, **turn.edits}
            if turn.focus and (SKIP.search(turn.text) or (spoken and turn.focus not in spoken)):
                deferred = [key for key in deferred if key != turn.focus] + [turn.focus]
            for key in unclear:
                invalid[key] = 'I heard conflicting answers. Which should I use?'
            for key, value in proposals.items():
                if key not in fields:
                    raise ValueError('Unknown interview field.')
                invalid.pop(key, None)
                if value is None:
                    changed[key] = None
                    edits.pop(key, None)
                    continue
                try:
                    _validate(key, value, fields[key])
                except ValueError as exc:
                    field = fields[key]
                    hint = field['description']
                    if field['kind'] == 'number':
                        hint = f"Choose {field['min']} to {field['max']} in steps of {field['step']}."
                    if key in turn.edits:
                        raise ValueError(field['label'] + '. ' + hint) from exc
                    invalid[key] = hint
                    continue
                changed[key] = value
                edits[key] = value
        if changed.keys() & questions.keys():
            questions = form_questions.open_questions(store, scope, {**saved_replies, **edits})
            fields = {**FIELDS, **history, **questions}
            edits = {k: v for k, v in edits.items() if k in fields}
            base = {k: v for k, v in base.items() if k in fields}
            invalid = {k: v for k, v in invalid.items() if k in fields}
        if resume and 'skills' in imported:
            prior = edits.get('skills', base.get('skills', []))
            if prior:
                edits['skills'] = voice_call.union(prior, imported['skills'])[:100]
        if staged:
            voice_resume.reconcile(imported, {**base, **edits, **changed})
            if resume:
                changed.update(imported)
        values = {**DEFAULTS, **base, **imported, **edits}
        for key in ('skip', 'company_history_tags'):
            values[key] = DEFAULTS[key]
        ceiling = None if 'years.stretch' in changed else saved.get('years_maximum')
        if new_ceiling is not None:
            ceiling = new_ceiling
        if ceiling is not None and 'years.experience' in values and (new_ceiling is not None or 'years.experience' in changed):
            stretch = ceiling - values['years.experience']
            if 0 <= stretch <= FIELDS['years.stretch']['max']:
                changed['years.stretch'] = edits['years.stretch'] = values['years.stretch'] = stretch
                invalid.pop('years.stretch', None)
            else:
                invalid['years.stretch'] = 'Check the job requirement against your years of experience.'
                rejected.append('years.stretch')
        reasons = {k: rule[1] for k, rule in DEFAULT_RULES.items() if k not in edits and k not in base}
        if 'experience_summary' not in values and values.get('previous_title') and values.get('previous_company'):
            values['experience_summary'] = values['previous_title'] + ' at ' + values['previous_company']
            reasons['experience_summary'] = 'Use your previous role until you add a longer work summary.'
        for key, source, size in [('display_name', 'legal_name', 80), ('summary', 'experience_summary', 300)]:
            if source in values and key not in values:
                values[key] = values[source][:size]
                reasons[key] = 'Reuse your ' + FIELDS[source]['label'].lower() + ' for profile metadata.'
        status = values.get('work_authorization.status')
        if status in AUTH and 'authorized' not in values:
            values['authorized'] = AUTH[status]
            reasons['authorized'] = 'Based on the US work status you selected. Check before confirming.'
        for key in ('skip', 'company_history_tags'):
            invalid.pop(key, None)
        if values.get('cover_letters') is False:
            invalid.pop('cover_letter_voice', None)
        issues = {**conflicts(values), **invalid}
        if status in AUTH and values['authorized'] != AUTH[status]:
            issues['authorized'] = 'Check your US work status and current authorization together.'
        missing = [k for k in FIELDS if k not in values and k not in OPTIONAL and k not in ('display_name', 'summary')]
        if deferred:
            missing = [k for k in missing if k not in deferred] + [k for k in deferred if k in missing]
        optional = [k for k in fields if k not in values and (k in OPTIONAL or k in questions)]
        ask_skills = saved.get('ask_skills', 'skills' in imported)
        if resume:
            ask_skills = 'skills' in values
        elif 'skills' in changed or (voice and 'skills' in voice.asked and 'skills' not in rejected
                                     and 'skills' not in voice.manual):
            ask_skills = False
        if ask_skills and 'skills' not in optional:
            optional.append('skills')
        disclosures = saved.get('disclosures', False)
        if voice and voice.disclosures is not None:
            disclosures = voice.disclosures
        if values.get('cover_letters') is not True and 'cover_letter_voice' in optional:
            optional.remove('cover_letter_voice')
        for key in ('posting_age', 'families.nearby'):
            if key in reasons:
                optional.append(key)
        pending = voice_call.gaps(missing, issues, optional)
        attempts = voice_call.progress(saved.get('attempts', {}), voice, pending, issues, optional)
        manual = [key for key in pending if attempts.get(key) == 2]
        confirmed = bool(saved.get('confirmed') and not staged and not changed and not missing and not issues)
        profile = None
        if not missing and not issues:
            previous = store.get(scope, 'settings', 'finder_profile') or {}
            version = previous.get('profile_version', '1.0.0')
            profile = build_profile(values, version=version)
            if previous and any(previous.get(k) != v for k, v in profile.items()):
                confirmed = False
                profile['profile_version'] = '1.0.' + str(int(version.split('.')[-1]) + 1)
        turns = _conversation(saved.get('turns', []), turn, changed, values, missing, issues)
        if turn:
            stamp = now()
            if turn.confirm:
                if not profile:
                    raise ValueError('Finish the missing answers and resolve any conflicts first.')
                if not confirmed:
                    if staged:
                        voice_resume.publish_resume(db, scope, staged, stamp, values.get('skills', []))
                        staged = None
                    _save(db, store, scope, values, profile, stamp, questions)
                edits = {k: v for k, v in edits.items()
                         if k in ('display_name', 'summary') or (k == 'salary_expectation' and v == 'posting')}
                confirmed = True
            _write(db, scope, 'settings', 'interview', dict(
                resume=staged, years_maximum=ceiling,
                ask_skills=ask_skills, disclosures=disclosures, attempts=attempts, turns=turns,
                edits=edits, invalid=invalid, confirmed=confirmed, deferred=[k for k in deferred if k in missing]), stamp)
        fields = {k: dict(v, reason=reasons[k]) if k in reasons else v for k, v in fields.items()}
        return dict(disclosures=disclosures, years_maximum=ceiling, resume_name=document.get('name'), resume_fields=list(imported),
                    manual=manual, call_complete=len(pending) == len(manual), rejected=rejected,
                    fields=fields, edited=list(edits), values=values, missing=missing, optional=optional, issues=issues,
                    confirmed=confirmed, changed=list(changed), profile=profile, turns=turns)
