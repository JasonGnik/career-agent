"""Check each proposed value against its own cited evidence before it reaches Review."""
from collections import Counter
from datetime import date
from html import unescape
import re

from .answer_provider import Answer
from .ats_consent import restrictive_agreement_answer
from .ats_schema import FormField, Option
from .deck_age import BIRTH_KEY, age_answer
from .ats_education import main_label
from .deck_profile_answers import start_date_answer
from .deck_screening import COASTS, METRO_STATES, ZONES, experience_answer, residence_answer, screening_answer
from .profile_import import STATE_ABBREVIATIONS, residence_city
from .profile_projection import _end_bounds, country_name


def validate_answers(facts, questions, answers: list[Answer], today: date) -> dict[str, Answer]:
    by_id = {f['id']: f for f in facts}
    fields = {q['id']: q for q in questions}
    if len(by_id) != len(facts) or len(fields) != len(questions):
        return {}
    repeated = Counter(a.field_id for a in answers)
    accepted = {}
    for answer in answers:
        q = fields.get(answer.field_id)
        if not q or repeated[answer.field_id] != 1:
            continue
        if not answer.answer.strip():
            if not answer.fact_ids and not answer.derived and (choice := _unique_choice(q, facts, today)):
                accepted[answer.field_id] = choice
            continue
        if q['options'] and q['options'].count(answer.answer) != 1:
            continue
        if not answer.fact_ids or not set(answer.fact_ids) <= by_id.keys():
            continue
        rows = [by_id[i] for i in answer.fact_ids]
        if len(set(answer.fact_ids)) != len(rows):
            continue
        if not answer.derived and _corroborated_choice(q, answer.answer, rows, today):
            accepted[answer.field_id] = answer
            continue
        cited = {r['key']: r['value'] for r in rows}
        if len(cited) != len(answer.fact_ids):
            continue
        if not answer.derived and (linked := _location_choice(q, answer, cited, facts)):
            accepted[answer.field_id] = linked
            continue
        if (_plain(q['label']) == 'availability' and not q['options'] and not answer.derived
                and cited.keys() == {'application.notice_period', 'criteria.start_date'}):
            notice = cited['application.notice_period']
            if isinstance(notice, str) and notice and notice in answer.answer:
                ids = [r['id'] for r in rows if r['key'] == 'application.notice_period']
                answer = answer.model_copy(update={'answer': notice, 'fact_ids': ids})
                cited = {'application.notice_period': notice}
        if _plain(q['label']) == HIGHEST_DEGREE:
            if q['options'] or answer.derived:
                continue
            degrees = [f for f in facts if f['key'].startswith('education.') and f['key'].endswith('.degree')]
            if len(degrees) != 1 or degrees[0]['id'] not in answer.fact_ids:
                continue
            degree = degrees[0]['value']
            if not isinstance(degree, str) or degree not in answer.answer:
                continue
            answer = answer.model_copy(update={'answer': degree})
        if _supported(q, answer, cited, facts, today):
            accepted[answer.field_id] = answer
    return accepted


def _location_choice(q, answer, cited, facts):
    """Link a partial citation to the current residence and explicit search preferences."""
    if q.get('type') != 'boolean' or q['options'] or q.get('description'):
        return None
    label = _plain(q['label'])
    keys = {'identity.city', 'identity.state', 'identity.country'}
    if 'hybrid' in label and 'criteria.remote' in cited:
        keys.update(('criteria.remote', 'criteria.locations'))
    elif 'relocat' in label and 'application.willing_to_relocate' in cited:
        keys.update(('application.willing_to_relocate', 'criteria.locations'))
    elif label.startswith(('do you live in ', 'do you currently live in ')) and 'identity.state' in cited:
        keys.update(cited.keys() & {'identity.location'})
    else:
        return None
    rows = [f for f in facts if f['key'] in keys]
    values = {r['key']: r['value'] for r in rows}
    if not cited.keys() <= keys or values.keys() != keys or len(rows) != len(keys):
        return None
    profile = {k.removeprefix('identity.'): v for k, v in values.items() if k.startswith('identity.')}
    if not all(isinstance(v, str) and v.strip() for v in profile.values()):
        return None
    if country_name(profile['country']) != 'United States':
        return None
    profile['city'] = residence_city(profile['city'], profile['state'])
    profile['willing_to_relocate'] = values.get('application.willing_to_relocate')
    cities = values.get('criteria.locations', [])
    remote = values.get('criteria.remote', [])
    if not all(isinstance(group, list) and all(isinstance(v, str) for v in group) for group in (cities, remote)):
        return None
    field = FormField(id=q['id'], name='', label=q['label'], type='boolean', required=False, raw_type='')
    if profile['willing_to_relocate'] is not None:
        state = _state(profile['state'])
        if state not in STATE_ABBREVIATIONS.values():
            return None
        cities = [site for site in cities if site in METRO_STATES and METRO_STATES[site] != state]
    criteria = dict(cities=cities, workplace=[v.title() for v in remote])
    result = screening_answer(field, label, '', profile, dict(criteria=criteria), {})
    if result and result.value == answer.answer:
        return answer.model_copy(update={'fact_ids': [r['id'] for r in rows]})


def _unique_choice(q, facts, today):
    """An explicit abstention can still have exactly one independently provable option."""
    if q.get('type') not in ('single_select', 'multi_select') or not q['options']:
        return None
    label = _plain(q['label']).rstrip('.?')
    if label in ('field of study', 'please select your field of study'):
        rows = [f for f in facts if f['key'].startswith('education.') and f['key'].endswith('.degree')]
    elif 'available to start' in label:
        rows = [f for f in facts if f['key'] == 'criteria.start_date']
    elif label.startswith('are you willing to travel '):
        rows = [f for f in facts if f['key'] == 'criteria.travel_limit']
    elif 'timezone' in label or 'time zone' in label or label.endswith('located'):
        rows = [f for f in facts if f['key'] in ('identity.city', 'identity.state', 'identity.country')]
        if not any(f['key'] == 'identity.country' for f in rows):
            return None
    else:
        return None
    cited = {r['key']: r['value'] for r in rows}
    if not rows or len(cited) != len(rows):
        return None
    matches = []
    for text in q['options']:
        item = Answer(field_id=q['id'], answer=text, fact_ids=[r['id'] for r in rows], derived=False)
        if _corroborated_choice(q, text, rows, today) or _supported(q, item, cited, facts, today):
            matches.append(item)
    return matches[0] if len(matches) == 1 else None


def _plain(value):
    return ' '.join(str(value).casefold().split()).rstrip(' ?*:')


def _corroborated_choice(q, text, rows, today):
    """Recompute a proposed menu selection using only the cited observations."""
    kind = q.get('type')
    if kind not in ('boolean', 'single_select', 'multi_select'):
        return False
    label = _plain(q['label']).rstrip('.?')
    description = _plain(unescape(re.sub('<[^>]*>', ' ', q.get('description') or ''))).rstrip('.…')
    field = FormField(id=q['id'], name='', label=q['label'], type=kind, required=False, raw_type='',
                      options=[Option(value=o, label=o) for o in q['options']])
    keys = {r['key'] for r in rows}
    simple = description in ('', 'select', 'choose one')
    result = None
    if simple and keys == {'criteria.start_date'} and len(rows) == 1 and 'available to start' in label:
        day = rows[0]['value']
        bounds = _end_bounds(day)
        if not bounds or bounds[0] < today or bounds[0].isoformat() != day:
            return False
        result = start_date_answer(field, label, dict(start_date=day))
        return bool(result and not result.needs_review and result.value == text)
    if simple and all(k.startswith(('experience.', 'skills.')) for k in keys):
        bullets = [r for r in rows if r['key'].endswith('.bullet')]
        result = experience_answer(field, label, dict(work_history=rows, experience=bullets))
    elif simple and label.endswith('field of study') and all(k.startswith('education.') for k in keys):
        if len(rows) != 1 or not rows[0]['key'].endswith('.degree') or not isinstance(rows[0]['value'], str):
            return False
        major = main_label(rows[0]['value'])
        return (label in ('field of study', 'please select your field of study')
                and re.fullmatch(r'(?:business )?(?:management(?: information systems)?|administration|finance|accounting|marketing)',
                                 _plain(major)) and text in ('Business & Management', 'Business'))
    elif keys <= {'identity.city', 'identity.state', 'identity.country', 'identity.location'}:
        profile = {r['key'].split('.')[1]: r['value'] for r in rows}
        if len(profile) != len(rows) or not all(isinstance(v, str) for v in profile.values()):
            return False
        if simple and label.startswith('do you live in one of the following states? '):
            names = [n.strip().removesuffix(' state').title() for n in label.split('? ')[1].split(',')]
            states = {STATE_ABBREVIATIONS.get(n) for n in names}
            code = _state(profile.get('state', ''))
            return (None not in states and code in STATE_ABBREVIATIONS.values()
                    and _BOOLEAN.get(text.lower()) is (code in states))
        if country_name(profile.get('country', '')) != 'United States':
            return False
        if simple and _address(label, text, {'country': profile['country']}):
            return True
        if simple and label in ('do you reside in one of the fifty united states or the district of columbia',
                                'this is a remote role open only to candidates who currently live in the united states. '
                                'are you currently based in the us'):
            return _BOOLEAN.get(text.lower()) is True
        if simple or ('other-us' in description and 'state' in description):
            profile['city'] = residence_city(profile.get('city', ''), profile.get('state', ''))
            if _plain(text) == 'other-us':
                city = _plain(profile['city'])
                if not city or any(city in _plain(option) for option in q['options']
                                   if '(excluding ' not in _plain(option)):
                    return False
            result = residence_answer(field, label, profile, {}, {})
    return bool(result and result.value == ([text] if kind == 'multi_select' else text))


def _supported(q, answer, cited, facts, today):
    text = answer.answer
    label = _plain(q['label'])
    description = _plain(unescape(re.sub('<[^>]*>', ' ', q.get('description') or ''))).rstrip('.…')
    if BIRTH_KEY in cited:
        if not answer.derived or len(cited) != 1:
            return False
        field = FormField(id=q['id'], name='', required=False, raw_type='', label=q['label'],
                          type='single_select' if q['options'] else 'boolean', description=description,
                          options=[Option(value=s, label=s) for s in q['options']])
        expected = age_answer(field, cited[BIRTH_KEY], today=today)
        return bool(expected and expected.value.casefold() == text.casefold())
    if answer.derived:
        return description in ('', 'select', 'choose one') and _experience(label, text, cited, facts, today)

    key, value = next(iter(cited.items()))
    if key.startswith('application.saved.') and len(cited) == 1 and isinstance(value, dict):
        return (value.get('question') == q['label'] and value.get('answer') == text
                and value.get('description', '') == (q.get('description') or '')
                and not re.search(r'\b(?:age|years?|older|younger|sponsorship|authori[sz]ed)\b', label))
    if description not in ('', 'select', 'choose one', 'your country of residence') and not (
        'address' in label and description.startswith('please provide your full address in this format')
    ):
        return False
    if all(k.startswith('identity.') for k in cited):
        fields = {k.split('.', 1)[1]: v for k, v in cited.items()}
        if 'city' in fields and 'state' not in fields and isinstance(fields['city'], str):
            state = next((f['value'] for f in facts if f['key'] == 'identity.state'), '')
            fields['city'] = residence_city(fields['city'], str(state))
        return _identity(label, text, fields)
    if all(k.startswith(('application.work_authorization.', 'application.visa_sponsorship.')) for k in cited):
        return _eligibility(label, text, cited, q.get('country', ''))
    if all(k.startswith('education.') for k in cited):
        return _education(label, text, cited, today)
    if label in ('current company', 'current title') and key.startswith('experience.'):
        current = [f['key'].removesuffix('.end') for f in facts if f['key'].startswith('experience.')
                   and f['key'].endswith('.end') and _plain(f['value']) in ('present', 'current', 'ongoing', 'now')]
        if len(current) != 1 or any(f['key'] == 'application.' + label.replace(' ', '_') for f in facts):
            return False
        attribute = current[0] + '.' + label.split()[-1]
        return cited.keys() == {attribute, current[0] + '.end'} and cited[attribute] == text
    if len(cited) != 1:
        return False
    if key == 'application.has_restrictive_agreement':
        return restrictive_agreement_answer(label, value, '') == text
    if key == 'criteria.travel_limit' and type(value) in (int, float) and 0 <= value <= 100:
        travel = re.fullmatch(r'are you willing to travel (\d{1,3})[–-](\d{1,3})%(?: of the time)?', label)
        return bool(travel and 0 <= int(travel[1]) <= int(travel[2]) <= 100
                    and _BOOLEAN.get(text.lower()) is (int(travel[2]) <= value))
    if not isinstance(value, str) or text != value:
        return False
    if key == 'criteria.start_date':
        dates = _end_bounds(value)
        return bool(dates and dates[0] >= today and re.fullmatch(
            r'start date|when (?:can|would) you (?:be (?:able|available) to )?start(?: in this role)?', label))
    if key == 'application.notice_period':
        return label in ('notice period', 'availability')
    return key in ('application.current_company', 'application.current_title') and (
        label == key.split('.', 1)[1].replace('_', ' '))


HIGHEST_DEGREE = 'what is your highest level of education completed? did you receive a degree'


def _education(label, text, cited, today):
    if len({key.rsplit('.', 1)[0] for key in cited}) != 1:
        return False
    record = {key.rsplit('.', 1)[1]: value for key, value in cited.items()}
    if label in ('do you have a four year degree', 'do you have a 4-year degree', HIGHEST_DEGREE):
        dates = _end_bounds(record.get('dates'))
        degree = _plain(record.get('degree', ''))
        if (not dates or dates[1] >= today or not re.match(r"bachelor\b", degree)
                or re.search(r"\b(incomplete|expected|pursuing|candidate|withdrawn|not|unfinished|partial|progress)\b", degree)):
            return False
        if label == HIGHEST_DEGREE:
            return text == record['degree']
        return _BOOLEAN.get(text.casefold()) is True
    if record.keys() == {'school'} and isinstance(record['school'], str):
        school = record['school']
        return (re.fullmatch(r'(?:school|college|university)(?: name)?|which (?:four year )?(?:college|university) '
                             r'did you attend|please select your college or university', label)
                and text in (school, re.sub(r', [A-Z]{2,4}$', '', school.partition('|')[0].strip())))
    return label in ('degree', 'major', 'minor', 'discipline') and record == {label: text}


_BOOLEAN = {'yes': True, 'true': True, 'no': False, 'false': False}


def _eligibility(label, text, cited, country):
    """Check jurisdiction and polarity independently of the model's chosen key."""
    if text.lower() not in _BOOLEAN or any(type(v) is not bool for v in cited.values()):
        return False
    scope = {country_name(k.split('.', 2)[2]) for k in cited}
    if len(scope) != 1:
        return False
    region = scope.pop()
    label = label.replace('u.s.', 'us').replace('united states of america', 'united states')
    label = re.sub(r'\b(?:united states|usa)\b', 'us', label).replace(',', '')
    label = re.sub(r'\(e\.g\.[^()]*\)', '', label)
    label = re.sub(r'\b(?:now or (?:will you )?(?:ever )?in the future|now|currently)\b', '', label)
    label = ' '.join(label.split())
    scope = 'us' if region == 'United States' else region.casefold()
    label, explicit = re.subn(rf'\bin (?:the )?{re.escape(scope)}\b', '', label)
    if not explicit:
        if not country or country_name(country) != region:
            return False
        label = re.sub(r'\bin (?:the |this )?(?:country|location)(?: (?:where|for which) you '
                       r'(?:are applying|applied)(?: for this role)?)?\b', '', label)
    label = ' '.join(label.split())
    authorization = cited.get('application.work_authorization.' + region)
    sponsor = cited.get('application.visa_sponsorship.' + region)
    proposed = _BOOLEAN[text.lower()]
    if re.fullmatch(r'(?:do|will) you (?:ever )?(?:need|require) (?:employment )?(?:visa )?sponsorship'
                    r'(?: for (?:employment visa status|work authorization))?(?: to work)?', label):
        return sponsor is proposed
    auth = re.fullmatch(r'(?:are you (?:legally )?(?:authori[sz]ed|eligible)|do you have the legal right) '
                        r'to work(?: legally)?(?: on a full-time basis)?'
                        r'(?P<without> without (?:current or future )?(?:visa )?sponsorship)?', label)
    if not auth or authorization is None:
        return False
    if auth['without']:
        return sponsor is not None and (authorization and not sponsor) is proposed
    return authorization is proposed


def _identity(label, text, fields):
    if not all(isinstance(v, str) and v.strip() for v in fields.values()):
        return False
    if set(fields) == {'first_name', 'last_name'}:
        return (label in ('name', 'full name', 'full legal name', 'legal name')
                and text == fields['first_name'] + ' ' + fields['last_name'])
    if fields.keys() <= {'street_address', 'city', 'state', 'postal_code', 'country'}:
        return _address(label, text, fields)
    if len(fields) != 1:
        return False
    key, value = next(iter(fields.items()))
    label = label.removesuffix(' address').removesuffix(' number').removesuffix(' profile')
    return (key in ('first_name', 'last_name', 'email', 'phone', 'website', 'linkedin_url',
                    'github_url', 'portfolio_url', 'location', 'preferred_first_name')
            and label in (key.replace('_', ' '), key.removesuffix('_url')) and text == value)


def _address(label, text, fields):
    state = fields.get('state', '')
    city = residence_city(fields.get('city', ''), state)
    region = country_name(fields.get('country', ''))
    if 'street_address' in fields and re.fullmatch(
        r'(?:please provide your |current )?(?:full )?home address(?:, including city, state & zip code)?', label
    ):
        if not {'city', 'state', 'postal_code'} <= fields.keys():
            return False
        parts = [fields['street_address'], city, state, fields['postal_code']]
        plain = lambda s: ' '.join(s.replace(',', ' ').split())
        return plain(text) in (plain(' '.join(parts)), plain(' '.join([*parts, region])))
    if state and fields.keys() <= {'state', 'city', 'country'}:
        code = _state(state)
        if code in STATE_ABBREVIATIONS.values() and region in ('', 'United States'):
            if re.fullmatch(r'(?:what )?time ?zone(?: are you in)?', label):
                return any(code in states.split() and text in (name + ' Time', name, name[0] + 'T')
                           for name, states in ZONES.items())
            coast = re.fullmatch(r'do you (?:currently )?(?:live|reside) (?:in|on) (?:the )?'
                                 r'(?:u\.?s\.? )?(east|west) coast(?: region)?', label)
            if coast:
                return _BOOLEAN.get(text.lower()) is (code in COASTS[coast[1]].split())
    if region and len(fields) == 1:
        if re.fullmatch(r'country(?: of residence)?', label):
            return country_name(text) == region
        if re.fullmatch(r'(?:are you|do you) (?:currently )?(?:based|located|live|reside) in (?:the )?(.+)', label):
            return _BOOLEAN.get(text.lower()) is True and country_name(label.split(' in ')[-1].removeprefix('the ')) == region
    if state and len(fields) == 1:
        if label in ('state', 'which state do you reside in'):
            return _state(text) == _state(state)
    if len(fields) == 1:
        if 'postal_code' in fields:
            return label in ('postal code', 'zip code', 'zip') and text == fields['postal_code']
        if 'street_address' in fields:
            return label in ('street address', 'address line 1') and text == fields['street_address']
        return label == 'city' and text == city

    if not re.fullmatch(r'(?:current )?(?:location|city|state)(?: and | & |/)?(?:state|country)?'
                        r'(?: of residence)?|'
                        r'where do you currently reside\? please enter city, state/province/region '
                        r'\(if applicable\), country\.', label):
        return False
    parts = [p.strip() for p in text.split(',')]
    required = {k for k in ('city', 'state', 'country') if re.search(rf'\b{k}\b', label)}
    if label == 'location':
        required.update(fields.keys() & {'country'})
        required = {'city', 'state'}
    if not required or required != fields.keys() or len(parts) != len(fields):
        return False
    order = [k for k in ('city', 'state', 'country') if k in fields]
    if len(order) != len(parts):
        return False
    values = dict(zip(order, parts))
    return (values.get('city', '') == city and _state(values.get('state', '')) == _state(state)
            and country_name(values.get('country', '')) == region)


def _state(value):
    return STATE_ABBREVIATIONS.get(value.title(), value.upper())


def _experience(label, text, cited, facts, today):
    """A role's duration supports total experience, not time spent on a particular skill."""
    threshold = re.fullmatch(r'do you have (?:at least )?(\d{1,2})(?:\+| or more)? years? of '
                             r'(?:professional |work )?experience', label)
    if not threshold and not re.fullmatch(r'(?:how many )?(?:total )?years of '
                                          r'(?:professional |work )?experience(?: do you have)?', label):
        return False
    dates = {f['key'] for f in facts if f['key'].startswith('experience.') and f['key'].endswith(('.start', '.end'))}
    if dates != cited.keys():
        return False
    roles = {f['key'].rsplit('.', 1)[0] for f in facts
             if f['key'].startswith('experience.') and f['key'].endswith(('.start', '.end', '.company', '.title'))}
    intervals = []
    for role in roles:
        start = _end_bounds(cited.get(role + '.start'))
        finish = cited.get(role + '.end')
        end = (today, today) if _plain(finish) in ('present', 'current', 'ongoing', 'now') else _end_bounds(finish)
        if not start or not end or end[1] > today or start[0] > end[1]:
            return False
        intervals.append((start, end))
    # Both extremes of partially specified dates must yield the same completed years.
    minimum = _years([(start[1], end[0]) for start, end in intervals], 366)
    maximum = _years([(start[0], end[1]) for start, end in intervals], 365)
    if threshold:
        required = int(threshold[1])
        return ((minimum >= required and _BOOLEAN.get(text.lower()) is True)
                or (maximum < required and _BOOLEAN.get(text.lower()) is False))
    if bucket := re.fullmatch(r'(\d{1,2})[-–](\d{1,2}) years', text.lower()):
        return int(bucket[1]) <= minimum <= maximum <= int(bucket[2])
    return minimum == maximum and text.lower() in (str(minimum), f'{minimum} years', f'{minimum} year')


def _years(intervals, year_days):
    merged = []
    for start, end in sorted(intervals):
        if start >= end:
            continue
        if merged and start <= merged[-1][1]:
            start, last = merged.pop()
            end = max(last, end)
        merged.append((start, end))
    years = days = 0
    for start, end in merged:
        whole = end.year - start.year - ((end.month, end.day) < (start.month, start.day))
        try:
            anniversary = start.replace(year=start.year + whole)
        except ValueError:  # Feb 29 in a non-leap year
            anniversary = date(start.year + whole, 3, 1)
        years += whole
        days += (end - anniversary).days
    return years + days // year_days
