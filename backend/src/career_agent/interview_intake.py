"""Keep proposed answers private to the interview until the candidate confirms them."""
from datetime import date
import re

from pydantic import Field

from . import application_intake, form_questions, onboarding, interview_model, interview_resume, interview_rounds
from .applications import _write, get_application_profile
from .career_interview import _answer_fact, known_values
from .file_io import lock_exclusive
from .finder.facts import job_families
from .finder.rule_profile import Profile, place_title
from .finder.options import search_terms
from .interview_adapter import publish
from .interview_schema import DEFAULT_RULES, DEFAULTS, FIELDS, LABELS, VALIDATOR, build_profile, conflicts, criterion
from .interview_text import CORRECTION, SKIP, interpret
from .models import StrictModel
from .profile_import import _slug
from .profile_facts import _replace, _save_correction, profile_facts
from .profile_projection import application_evidence, project_application, usable
from .store import ident, now

CLEARABLE = {'date_of_birth', 'criminal_history', 'ever_held_clearance', 'gpa', 'preferred_name', 'languages', 'linkedin_url'}
OPTIONAL = set(application_intake.APP_KEYS) | {
    'current_company', 'linkedin_url', 'salary_expectation', 'has_restrictive_agreement',
    'target_roles', 'management_experience', 'skills', 'domains', 'application_story',
}
APP_KEYS = {
    **application_intake.APP_KEYS,
    'email': 'identity.email', 'phone': 'identity.phone', 'city': 'identity.city',
    'experience_summary': 'profile.summary', 'linkedin_url': 'identity.linkedin_url',
    'application_story': 'stories.application.example',
    'authorized': 'application.work_authorization.United States',
    'work_authorization.needs_sponsorship': 'application.visa_sponsorship.United States',
    'start_date': 'criteria.start_date', 'notice_period': 'application.notice_period',
    'current_company': 'application.current_company', 'salary_expectation': 'application.salary_expectation',
    'willing_to_relocate': 'application.willing_to_relocate',
    'has_restrictive_agreement': 'application.has_restrictive_agreement',
}
AUTH = {'us_citizen': True, 'us_permanent_resident': True, 'no_us_authorization': False}


class Letter(StrictModel):
    cover_letters: bool = True
    cover_letter_voice: str = Field(default='Direct and professional', min_length=1, max_length=4000)


def letter_settings(store, scope):
    saved = get_application_profile(store, scope)
    return Letter(**{k: saved[k] for k in Letter.model_fields if saved.get(k) is not None})


class Turn(StrictModel):
    include_adjacent: bool | None = None
    tap_step: str | None = Field(default=None, pattern=r'^[a-z_.]{1,64}$')
    answer: str | None = Field(default=None, min_length=1, max_length=16000)
    back: bool = False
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


def _history_paths(known, evidence):
    """Keep edits on the original résumé record when it identifies a single entry."""
    paths = {}
    schools = [key.removesuffix('.school') for key in known if key.startswith('education.') and key.endswith('.school')]
    if len(schools) == 1 and not any(key.startswith('education.interview.') for key in known):
        for key in application_intake.CATALOG['Education']:
            paths[key] = APP_KEYS[key].replace('education.interview', schools[0])
    if APP_KEYS['current_start'] not in known:
        for key in ('current_company', 'current_title'):
            if rows := evidence.get(key):
                path = rows[0]['key']
                if path.startswith('experience.'):
                    paths['current_start'] = path.rsplit('.', 1)[0] + '.start'
                    break
    return paths


def _prefill(facts, target):
    known = {f['key']: f['value'] for f in facts if usable(f)}
    evidence = application_evidence(facts)
    paths = APP_KEYS | _history_paths(known, evidence)
    values = {k: known[path] for k, path in paths.items() if path in known}
    values.update({path: known[path] for path in application_intake.history_fields(known)})
    if known.get('identity.first_name') and known.get('identity.last_name'):
        values['legal_name'] = known['identity.first_name'] + ' ' + known['identity.last_name']
    if 'work_countries' in values:
        values['work_countries'] = ', '.join(values['work_countries'])
    for key in ('current_company', 'current_title', 'linkedin_url'):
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


def _rule_values(rules):
    for key in LABELS.keys() & FIELDS.keys():
        parent, dot, child = key.partition('.')
        value = rules.get(parent)
        if dot and value is not None:
            value = value.get(child)
        if value is not None and VALIDATOR.evolve(schema=criterion(key)).is_valid(value):
            yield key, value


def _published_edits(saved):
    return saved.get('edits', {}) if saved.get('confirmed') else saved.get('published_edits', {})


def published_values(store, scope, facts):
    """Read confirmed answers, even while the candidate is editing a new draft."""
    published = store.get(scope, 'settings', 'finder_profile')
    if not published:
        return {}
    values = _prefill(facts, store.get(scope, 'settings', 'weekly_target'))
    values.update(_rule_values(published['criteria']))
    saved = store.get(scope, 'settings', 'interview') or {}
    approved = _published_edits(saved)
    for key in ('target_roles', 'adjacent_roles', 'salary_depends'):
        if key in approved:
            values[key] = approved[key]
    if published.get('display_name') and published['display_name'] != values.get('legal_name'):
        values['display_name'] = published['display_name']
    if published.get('summary') and published['summary'] != values.get('experience_summary', '')[:300]:
        values['summary'] = published['summary']
    if 'target_roles' not in values:
        values['target_roles'] = known_values(facts).get('criteria.target_roles', [])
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
    if key in ('target_roles', 'adjacent_roles'):
        if (not isinstance(value, list) or len(value) > 100
                or any(not isinstance(v, str) or v.strip() != v or not 1 <= len(v) <= 120 for v in value)
                or len(value) != len({v.casefold() for v in value})):
            raise ValueError('Use distinct job titles up to 120 characters.')
    elif key in LABELS:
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


def _save(db, store, scope, values, profile, stamp, questions, include_adjacent):
    rules = Profile.model_validate(profile['criteria'])
    facts = profile_facts(store, scope, db=db)
    existing = known_values(facts)
    imported = _prefill(facts, None)
    history = _history_paths(existing, application_evidence(facts))
    if values.get('current_company') != imported.get('current_company'):
        history.pop('current_start', None)
    for key in questions.keys() & values.keys():
        path = 'application.response.' + key
        if existing.get(path) != values[key]:
            _replace(db, scope, dict(category='application', key=path, value=values[key], source_kind='interview',
                                     source_ref=questions[key]['label'], quote=values[key], confidence=1), stamp)
    for key in ['legal_name', *APP_KEYS, *application_intake.history_fields(values)]:
        if key not in values:
            continue
        if key in ('experience_summary', 'current_company', 'linkedin_url', *application_intake.APP_KEYS) and values[key] == imported.get(key):
            continue
        for fact in _answer(history.get(key, key), values[key]):
            if existing.get(fact['key']) != fact['value']:
                _save_correction(db, scope, facts, fact, stamp)
    titles = values.get('target_roles', []) + values['adjacent_roles']
    recorded = {fact['key'] for fact in facts if fact['status'] != 'superseded'}
    for skill in values.get('skills', []):
        path = 'skills.' + _slug(skill)
        if path not in recorded:
            _replace(db, scope, dict(category='skills', key=path, value=skill, source_kind='interview',
                                     source_ref='skills', quote=skill, confidence=1), stamp)
    if values['salary_depends'] and existing.get('application.salary_expectation'):
        _save_correction(db, scope, facts, _answer_fact([], 'application.salary_expectation', 'none', 'interview'), stamp)
    search = {
        'target_roles': titles or search_terms(rules),
        'locations': list(dict.fromkeys(
            'Remote' if place.startswith('remote_') else place_title(place)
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
    publish(db, scope, profile, store.get(scope, 'settings', 'finder_criteria'), values['picks'], values['period'],
            stamp, titles, values['adjacent_roles'], include_adjacent)


def _profile_revision(db, scope):
    return db.execute("""SELECT id, updated_at FROM profile_facts WHERE scope=?
        UNION ALL SELECT id, created_at FROM records WHERE scope=? AND kind='settings'
        AND id IN ('interview','finder_profile','finder_criteria','finder_resume','weekly_target')
        ORDER BY id""", (scope, scope)).fetchall()


def _draft(store, scope, turn=None, *, resume=None, session=None, proposal=None, expected=None):
    if resume:
        turn = Turn()
    with store.db() as db:
        revision = _profile_revision(db, scope) if turn and turn.confirm else None
        saved = store.get(scope, 'settings', 'interview') or {}
        published_edits = _published_edits(saved)
        if expected is not None and saved != expected:
            raise ValueError('The interview changed. Reload before continuing.')
        if session is None:
            session = {} if resume and saved.get('confirmed') else saved.get('session', {})
            if resume and 'run_id' in resume:
                session['run_id'] = resume['run_id']
            if resume and session.get('answers') and session.get('round', 1) > 1:
                session.update(index=0, queue=[dict(prompt='Anything to add before I check the new résumé?',
                                                    keys=[])])
        if turn and turn.tap_step:
            session['tap_step'] = turn.tap_step
        if turn and turn.include_adjacent is not None:
            if session.get('include_adjacent', True) != turn.include_adjacent:
                saved['confirmed'] = False
            session['include_adjacent'] = turn.include_adjacent
        if restore := session.pop('restore', None):
            saved.update(edits=restore['edits'], invalid=restore['invalid'])
            if saved.get('resume'):
                saved['resume']['values'] = restore['imported']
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
            base.update(_rule_values(rules))
        invalid = {k: v for k, v in saved.get('invalid', {}).items() if k in fields}
        deferred = saved.get('deferred', [])
        if proposal:
            invalid = dict(proposal['issues'])
        proposals = {}
        changed = {}
        if turn:
            if turn.confirm and (turn.text or turn.edits):
                raise ValueError('Review changes before confirming.')
            if turn.focus and turn.focus not in fields:
                raise ValueError('Choose an interview field.')
            if proposal:
                spoken, unclear = proposal['values'], set()
                fields.update(application_intake.history_fields(spoken))
                history.update(application_intake.history_fields(spoken))
            elif turn.focus in questions:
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
                if not proposal or key not in proposal['issues']:
                    invalid.pop(key, None)
                if value is None:
                    changed[key] = None
                    if key.startswith('eeo_') or key in CLEARABLE:
                        edits[key] = None
                    else:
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
        if staged:
            interview_resume.reconcile(imported, {**base, **edits, **changed})
            if resume:
                changed.update(imported)
        values = {**DEFAULTS, **base, **imported, **edits}
        withheld = [key for key, value in edits.items() if (key.startswith('eeo_') or key in CLEARABLE) and value is None]
        for key in withheld:
            values.pop(key, None)
        if 'location' not in values and values.get('city') and values.get('state'):
            values['location'] = f"{values['city']}, {values['state']}"
        if 'target_roles' in values:
            wanted = dict.fromkeys(f for t in values['target_roles'] for f in job_families(t))
            nearby = dict.fromkeys(f for t in values['adjacent_roles'] for f in job_families(t))
            values['families.wanted'] = list(wanted)
            values['families.nearby'] = [f for f in nearby if f not in wanted and f not in values['families.excluded']]
        if values['salary_depends'] and 'salary_expectation' not in edits:
            values.pop('salary_expectation', None)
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
        include_adjacent = session.get('include_adjacent', True)
        if turn and turn.edits.get('adjacent_roles'):
            include_adjacent = session['include_adjacent'] = True
        issues = {**conflicts(values), **invalid}
        if status in AUTH and values['authorized'] != AUTH[status]:
            issues['authorized'] = 'Check your US work status and current authorization together.'
        missing = [k for k in FIELDS if k not in values and k not in OPTIONAL and k not in ('display_name', 'summary')]
        if 'families.wanted' in missing:
            missing[missing.index('families.wanted')] = 'target_roles'
        elif values.get('target_roles') == []:
            missing.append('target_roles')
        if deferred:
            missing = [k for k in missing if k not in deferred] + [k for k in deferred if k in missing]
        optional = [k for k in fields if k not in values and k not in missing and (k in OPTIONAL or k in questions)]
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
            db.execute('BEGIN IMMEDIATE')
            stamp = now()
            if turn.confirm:
                if _profile_revision(db, scope) != revision:
                    raise ValueError('The workspace changed. Reload before confirming.')
                if not profile:
                    raise ValueError('Finish the missing answers and resolve any conflicts first.')
                if not confirmed or not application_intake.RULES.keys() <= base.keys():
                    if staged:
                        interview_resume.publish_resume(db, scope, staged, stamp)
                        if 'summary' in imported:
                            edits['summary'] = imported['summary']
                        staged = None
                    if withheld:
                        facts = profile_facts(store, scope, db=db)
                        for key in withheld:
                            fact = _answer_fact([], APP_KEYS[key], 'skip', 'interview')
                            _save_correction(db, scope, facts, fact, stamp)
                    _save(db, store, scope, values, profile, stamp, questions, include_adjacent)
                edits = {k: v for k, v in edits.items() if k in ('display_name', 'summary', 'target_roles', 'adjacent_roles', 'salary_depends')}
                confirmed = True
        fields = {k: dict(v, reason=reasons[k]) if k in reasons else v for k, v in fields.items()}
        from .deck_intake import template_path
        from .deck_template import WHY_TEAM, resolved_template

        try:
            template, _ = resolved_template(template_path(store), values)
        except ValueError:
            template = ''
        result = dict(include_adjacent=include_adjacent, tap_step=session.get('tap_step'), cover_template=template,
                      resume_name=document.get('name'), resume_fields=list(imported), why_team=WHY_TEAM,
                      suggestions=(staged or {}).get('suggestions', []),
                      resume_warning=(staged or {}).get('warning'),
                      fields=fields, edited=list(edits), values=values, missing=missing, optional=optional, issues=issues,
                      confirmed=confirmed, changed=list(changed), profile=profile, turns=turns)
        session['skipped'] = [k for k in session.get('skipped', []) if k in optional and k not in issues]
        if proposal:
            session.update(index=0, round=session.get('round', 1) + 1,
                           queue=interview_rounds.followups(result, session['skipped']))
        if turn:
            _write(db, scope, 'settings', 'interview', dict(
                resume=staged, session=session, turns=turns, edits=edits, invalid=invalid, confirmed=confirmed,
                published_edits={} if confirmed else published_edits,
                deferred=[k for k in deferred if k in missing]), stamp)
        cost = store.run_cost(scope, session['run_id']) if 'run_id' in session else {}
        return dict(**result, question=None if confirmed else interview_rounds.question(session, values),
                    answers=[{k: a[k] for k in ('prompt', 'text', 'keys')} for a in session.get('answers', [])],
                    skipped=session['skipped'],
                    model=interview_model.availability(store.app_path.parent),
                    cost_usd=cost.get('estimated_usd', 0), held_usd=cost.get('reserved_usd', 0))


def interview(store, scope, turn=None, *, resume=None):
    if not turn and not resume:
        return _draft(store, scope)
    with (store.app_path.parent / 'interview.lock').open('a') as lock:
        try:
            lock_exclusive(lock, blocking=False)
        except BlockingIOError:
            raise ValueError('An interview update is in progress. Reload before continuing.') from None
        return _update(store, scope, turn, resume)


def _update(store, scope, turn, resume):
    if not turn or (turn.answer is None and not turn.back):
        return _draft(store, scope, turn, resume=resume)
    if turn.edits or turn.text or turn.confirm or (turn.answer is not None and turn.back):
        raise ValueError('Choose one action.')
    saved = store.get(scope, 'settings', 'interview') or {}
    draft = _draft(store, scope)
    session = dict(saved.get('session', {}))
    answers = list(session.get('answers', []))
    if turn.back:
        if not answers or draft['confirmed']:
            raise ValueError('No earlier question.')
        previous = answers.pop()
        session.update(queue=previous.get('queue', session['queue']), index=previous['index'] - 1,
                       round=previous['round'], answers=answers)
        if 'before' in previous:
            session['skipped'] = previous['before']['skipped']
            session['restore'] = previous['before']
        return _draft(store, scope, turn, session=session, expected=saved)
    question = draft['question']
    if not question or not turn.answer.strip():
        raise ValueError('Enter an answer to the current question.')
    queue = session.setdefault('queue', interview_rounds.opening(draft['values']))
    session.setdefault('run_id', 'interview-' + ident())
    answers.append(dict(**question, text=turn.answer.strip()))
    session.update(index=question['index'], answers=answers)
    if question['index'] < len(queue):
        return _draft(store, scope, turn, session=session, expected=saved)
    answers[-1].update(queue=queue, before=dict(
        edits=saved.get('edits', {}), invalid=saved.get('invalid', {}), skipped=draft['skipped'],
        imported=(saved.get('resume') or {}).get('values', {})))
    document = (saved.get('resume') or {}).get('document')
    if not document:
        ref = store.get(scope, 'settings', 'finder_resume') or {}
        document = store.get(scope, 'document', ref['document_id']) if ref.get('document_id') else {}
    transcript = [{k: a[k] for k in ('prompt', 'text', 'keys')} for a in answers]
    current = transcript[-len(queue):]
    if all(a['text'].casefold() == 'skip' for a in current) and question['round'] > 1 and all(a['keys'] for a in current):
        proposal = dict(values={}, issues=draft['issues'], skipped=draft['skipped'])
    else:
        # The local parser is a manual prefill. Let the model read the original layout independently.
        context = {k: v for k, v in draft['values'].items() if k not in draft['resume_fields']}
        proposal = interview_model.extract(store, scope, session['run_id'], (document or {}).get('text', ''),
                                           transcript, context, draft['fields'])
    skipped = set(draft['skipped'])
    for answer in current:
        if answer['text'].casefold() == 'skip':
            skipped.update(answer['keys'])
        else:
            skipped.difference_update(answer['keys'])
    # Ask about absent contact and eligibility details unless the candidate opted out.
    verify = {'street_address', 'city', 'state', 'country', 'postal_code', 'management_experience',
              'has_restrictive_agreement', 'work_countries', 'phone_country', 'phone_country_code'}
    for key in skipped:
        proposal['values'].pop(key, None)
        proposal['issues'].pop(key, None)
    skipped.update(set(proposal['skipped']) - verify)
    session['skipped'] = sorted(skipped - proposal['values'].keys())
    return _draft(store, scope, turn, session=session, proposal=proposal, expected=saved)
