"""Offline gap interview. Each answer supports only the question the user answered."""
from datetime import date
from decimal import Decimal
import re
from urllib.parse import urlsplit

from .filters import contains_term
from .profile_import import is_linkedin_profile
from .profile_projection import application_evidence, country_name, usable

DECLINE = 'Decline to answer'
RULES = {
    'willing_any_location': ('Willing to work in office or any location', 'Answer yes to commuting, relocation, travel and schedule requests.'),
    'accept_compensation': ('Accept posted compensation', 'Answer yes to pay ranges. Salary amounts still use the estimate.'),
    'agree_acknowledgements': ('Agree to acknowledgements and consents', 'Answer yes to certifications, privacy terms, messages, background checks and drug tests.'),
    'no_referrals': ('No referral or family connection', 'Answer no to employee relationships and referrals.'),
    'no_conflicts': ('No conflicts of interest', 'Answer no to conflicts and flag restrictive agreement assumptions for review.'),
    'draft_unverified': ('Draft missing answers', 'Suggest answers to experience questions and essays for your review.'),
}

# The prompt gives units and a clear input format rather than guessing what the user meant.
PROMPTS = {
    'criteria.target_roles': 'Which roles are you looking for? List titles separated by semicolons.',
    'criteria.locations': 'Which locations would you consider? Separate locations with semicolons, keeping city and state together.',
    'criteria.remote': 'Which workplaces would you consider? Choose remote, hybrid, or onsite, or a combination.',
    'criteria.salary_floor': 'What is your minimum annual base salary? Include currency, for example USD 140,000 ($ alone means USD).',
    'criteria.travel_limit': 'What is the maximum travel percentage you would accept, for example 20%?',
    'criteria.start_date': 'What is your earliest start date (YYYY-MM-DD)?',
    'criteria.company_sizes': 'Which company sizes do you prefer? List employee ranges or size labels separated by semicolons.',
    'criteria.deal_breakers': 'Which keywords in a posting are deal-breakers? Separate them with semicolons, or answer none.',
    'criteria.industries': 'Optional: which industries would you prefer? Separate them with semicolons, or answer none.',
    'application.work_countries': 'Which countries should applications list as places you intend to work from? Separate countries with semicolons.',
    'application.willing_to_relocate': 'Are you willing to relocate? Answer yes or no.',
    'application.has_restrictive_agreement': 'Are you currently subject to any non-compete or non-solicitation agreement? Answer yes, no, or skip.',
    'application.notice_period': 'What notice period should an application report?',
    'application.salary_expectation': 'What annual base salary expectation, if any, should an application report? Include currency ($ alone means USD).',
    'application.current_company': 'What is your current company, if any?',
    'identity.linkedin_url': 'What LinkedIn profile URL should an application use, if any?',
    'identity.github_url': 'What GitHub profile URL should an application use, if any?',
    'identity.portfolio_url': 'What portfolio URL should an application use, if any?',
    'identity.website': 'What personal website URL should an application use, if any?',
}
for field, label in [('gender', 'gender'), ('race', 'race'), ('ethnicity', 'ethnicity'),
                     ('veteran', 'veteran status'), ('disability', 'disability status')]:
    PROMPTS[f'application.eeo.{field}'] = (
        f'Optional: which {label} answer should an application use when it offers your choice? '
        'You may explicitly choose “Decline to answer”.'
    )

LIST_KEYS = {
    'criteria.target_roles', 'criteria.locations', 'criteria.remote', 'criteria.company_sizes',
    'criteria.deal_breakers', 'criteria.industries', 'application.work_countries',
}
MONEY_KEYS = {'criteria.salary_floor', 'application.salary_expectation'}
DECLINE_WORDS = {'decline', 'decline to answer', 'prefer not to answer', 'skip'}
PARTS = ('situation', 'task', 'action', 'result')


def known_values(facts):
    """Filter once so downstream comparison never uses a contested or weak value."""
    return {f['key']: f['value'] for f in facts if f['status'] == 'active' and usable(f)}


def _roles(values):
    roles = {}
    for key, value in values.items():
        if not key.startswith('experience.'):
            continue
        prefix, sep, field = key.removeprefix('experience.').partition('.')
        if sep:
            roles.setdefault(prefix, {})[field] = value
    return roles


def _number(text):
    # A year on its own does not establish that the result was measured.
    return bool(re.search(r'(?<!\w)(?!(?:19|20)\d{2}\b)\d+(?:[.,]\d+)*(?!\w)|\d+(?:\.\d+)?[kKmM%]\b', text))


def _quantified_bullet(text):
    outcome = re.search(r'\b(reduc\w+|increas\w+|improv\w+|cut|saved?|grew|rais\w+|achiev\w+|'
                        r'eliminat\w+|boost\w+|accelerat\w+|delivered|generated|shipped|shorten\w+|lower\w+)\b',
                        text, re.I)
    measured = re.search(r'\b\d+(?:\.\d+)?%\s+(?:uptime|accuracy|retention|improvement|reduction|growth)\b',
                         text, re.I)
    return bool(measured or (outcome and _number(text)))


def _role_questions(values, roles):
    for role_id, role in roles.items():
        label = ' at '.join(str(role[k]) for k in ('title', 'company') if role.get(k)) or role_id
        prefix = f'stories.{role_id}'
        story = values.get(f'{prefix}.narrative')
        bullets = [str(v) for k, v in role.items() if k.startswith('bullet.')]
        if not story:
            if not any(_quantified_bullet(b) for b in bullets):
                yield f'{prefix}.narrative', (f'For {label}, describe a STAR story using Situation:, Task:, '
                                              'Action:, and Result:. Include a measured outcome if you have one.')
            continue
        parts = story if isinstance(story, dict) else {'narrative': story}
        result = values.get(f'{prefix}.result') or parts.get('result')
        if not _number(str(result or parts.get('narrative', ''))):
            yield f'{prefix}.metric', (f'For {label}, what number illustrates the result? '
                                       'You can decline if it was not measured.')
        for part in PARTS:
            if part == 'result' and _quantified_bullet(str(values.get(f'{prefix}.metric', ''))):
                continue
            if not parts.get(part):
                prompt = f'For the story about {label}, what was the {part}?'
                if part == 'result':
                    prompt += ' Include a concrete number if one was measured.'
                yield f'{prefix}.{part}', prompt


def _skill_questions(values, roles):
    evidence = []
    for key, value in values.items():
        if '.bullet.' in key or key.startswith('stories.'):
            evidence.extend(value.values() if isinstance(value, dict) else [str(value)])
    for key, skill in values.items():
        if not key.startswith('skills.') or not isinstance(skill, str):
            continue
        if any(isinstance(text, str) and contains_term(text, skill) for text in evidence):
            continue
        references = ', '.join(str(r['company']) for r in roles.values() if r.get('company'))
        prompt = f'Where and how did you use {skill}? Name the role or story and describe your use.'
        if references:
            prompt += f' Your roles include {references}.'
        else:
            prompt += ' You can also begin with “Project: project name” on a separate line.'
        yield 'skill_evidence.' + key.removeprefix('skills.'), prompt


def _questions(facts, values, countries):
    roles = _roles(values)
    yield from _role_questions(values, roles)
    yield from _skill_questions(values, roles)
    evidence = application_evidence(facts)
    for key, prompt in PROMPTS.items():
        if key in ('application.current_company', 'identity.linkedin_url') and key.split('.')[1] in evidence:
            continue
        if key == 'application.work_countries' and countries:
            continue
        yield key, prompt
    for country in dict.fromkeys(country_name(c) for c in (*countries, *values.get('application.work_countries', []))):
        yield f'application.work_authorization.{country}', f'Are you currently authorized to work in {country}? Answer yes or no.'
        yield f'application.visa_sponsorship.{country}', f'Will you need employer visa sponsorship in {country}, now or in the future? Answer yes or no.'


def _question_identity(key):
    # PR2 saved eligibility keyed by both country names and abbreviations.
    for prefix in ('application.work_authorization.', 'application.visa_sponsorship.'):
        if key.startswith(prefix):
            return prefix + country_name(key.removeprefix(prefix)).casefold()
    return key


def next_questions(facts, *, countries=(), limit=None):
    """Only return unresolved questions. Declining is a durable, explicit answer."""
    values = known_values(facts)
    done = set(values) | {f['key'] for f in facts if f.get('status') in ('declined', 'conflict')}
    weak = {f['key'] for f in facts if f.get('status', 'active') == 'active' and f['key'] not in done}
    result = []
    done = {_question_identity(key) for key in done}
    for key, prompt in _questions(facts, values, countries):
        if _question_identity(key) in done:
            continue
        result.append({'id': key, 'category': key.split('.')[0], 'prompt': prompt,
                       'needs_clarification': key in weak})
    return result if limit is None else result[:limit]


def _money(text):
    """Only one amount and one agreed currency can support a salary answer."""
    currency = r'USD|CAD|GBP|EUR|\$|£|€'
    amount = r'(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?'
    match = re.fullmatch(rf'(?:({currency})\s*)?({amount})\s*([kK]?)\s*({currency})?'
                         r'(?:\s*(?:annually|annual|per year|/year))?', text, re.I)
    if not match:
        return None
    symbols = {'$': 'USD', '£': 'GBP', '€': 'EUR'}
    codes = {symbols.get(s, s.upper()) for s in (match[1], match[4]) if s}
    number = Decimal(match[2].replace(',', '')) * (1000 if match[3] else 1)
    if len(codes) == 1 and 0 <= number <= 10_000_000 and number == int(number):
        return {'amount': int(number), 'currency': codes.pop()}
    return None


def _list_answer(key, text):
    if text.casefold() in {'none', 'any', 'no preference', 'no preferences'} and key != 'application.work_countries':
        return []
    # A comma in “Austin, TX” identifies one location. Its prompt uses semicolons.
    separator = r'[;\n]' if key in ('criteria.locations', 'criteria.company_sizes') else r'[,;\n]'
    if key == 'criteria.remote':
        separator = r'\s*(?:[,;/\n]|\band\b|\bor\b)\s*'
    items = list(dict.fromkeys(s.strip() for s in re.split(separator, text, flags=re.I) if s.strip()))
    if not items or len(items) > 30 or any(len(s) > 200 for s in items):
        return None
    if key == 'criteria.remote':
        items = [s.lower().replace('on-site', 'onsite') for s in items]
        if not set(items) <= {'remote', 'hybrid', 'onsite'}:
            return None
    if key == 'application.work_countries':
        items = [country_name(s) for s in items]
        if any(not re.fullmatch(r"[^\W\d_][^\W\d_ '\-]*(?:[ '\-][^\W\d_]+)*", s) for s in items):
            return None
    return items


def _story(text):
    story = {'narrative': text}
    markers = list(re.finditer(r'(?<!\w)(situation|task|action|result)\s*:\s*', text, re.I))
    for index, marker in enumerate(markers):
        end = markers[index + 1].start() if index + 1 < len(markers) else len(text)
        story[marker[1].casefold()] = text[marker.end():end].strip()
    return story


def _skill_evidence(text, values):
    links = []
    roles = _roles(values)
    for role_id, role in roles.items():
        if any(contains_term(text, str(role[k])) for k in ('company', 'title') if role.get(k)):
            links.append('experience.' + role_id)
    if len(links) == 1:
        role = roles[links[0].removeprefix('experience.')]
        remainder = text
        for field in ('company', 'title'):
            if role.get(field):
                remainder = re.sub(re.escape(str(role[field])), '', remainder, flags=re.I)
        if len(re.findall(r'\b\w+\b', remainder)) >= 3:
            return {'description': text, 'roles': links}
    project = re.match(r'project:[ \t]*([^\n]+)\n\s*\S', text, re.I)
    if project:
        return {'description': text, 'project': project[1].strip()}
    return None


def _parse_value(key, text, values):
    if key in MONEY_KEYS:
        return _money(text)
    if key in LIST_KEYS:
        return _list_answer(key, text)
    if key == 'criteria.travel_limit':
        match = re.fullmatch(r'(?:(?:up to|no more than|at most|max(?:imum)?(?: of)?)\s+)?'
                             r'(\d{1,3})\s*(?:%|percent)(?:\s+travel)?', text, re.I)
        return int(match[1]) if match and int(match[1]) <= 100 else None
    if key in ('identity.date_of_birth', 'criteria.start_date'):
        try:
            if re.fullmatch(r'\d{4}-\d{2}-\d{2}', text):
                day = date.fromisoformat(text)
                if key == 'identity.date_of_birth' and day >= date.today():
                    return None
                return day.isoformat()
        except ValueError:
            pass
        return None
    if key == 'application.answer_preferences.gpa':
        return text if re.fullmatch(r'\d{1,3}(?:\.\d{1,4})?', text) and float(text) <= 100 else None
    if (key.startswith(('application.work_authorization.', 'application.visa_sponsorship.'))
            or key.removeprefix('application.answer_preferences.') in (*RULES, 'criminal_history', 'ever_held_clearance', 'over_18')
            or key in ('application.willing_to_relocate', 'application.has_restrictive_agreement', 'application.cover_letters')):
        return {'yes': True, 'no': False}.get(text.casefold().rstrip('.'))
    if key == 'identity.linkedin_url':
        url = text if '://' in text else 'https://' + text
        return url if is_linkedin_profile(url) else None
    if key in ('identity.github_url', 'identity.portfolio_url', 'identity.website'):
        try:
            url = urlsplit(text)
            if url.scheme.lower() in ('http', 'https') and url.hostname and not re.search(r'\s', text):
                return text
        except ValueError:
            pass
        return None
    if key.startswith('stories.'):
        if key.endswith('.narrative'):
            return _story(text)
        if key.endswith('.metric') and not _number(text):
            return None
    if key.startswith('skill_evidence.'):
        return _skill_evidence(text, values)
    return text


def answer_question(facts, question_id, answer, *, countries=()):
    """Validate the actual pending question before giving the answer a fact path."""
    if not isinstance(answer, str) or not answer.strip() or len(answer) > 4000:
        raise ValueError('Interview answers must contain 1–4000 characters.')
    if question_id not in {q['id'] for q in next_questions(facts, countries=countries)}:
        raise ValueError('This question is no longer pending in the current profile.')
    return _answer_fact(facts, question_id, answer, 'interview')


def parsed_edit(facts, key, answer):
    """Apply the same units and country scope to later user corrections."""
    if key not in PROMPTS and key != 'identity.date_of_birth' and not key.startswith((
            'application.answer_preferences.', 'application.eeo.', 'stories.', 'skill_evidence.', 'application.work_authorization.',
            'application.visa_sponsorship.')):
        return None
    if not isinstance(answer, str) or not answer.strip() or len(answer) > 4000:
        raise ValueError('Enter an answer of 1–4000 characters.')
    return _answer_fact(facts, key, answer, 'user_edit')


def _answer_fact(facts, question_id, answer, source_kind):
    text = answer.strip()
    declined = text.casefold() in DECLINE_WORDS or (
        text.casefold() == 'none' and
        (question_id in MONEY_KEYS or question_id.startswith('identity.') or question_id == 'application.current_company'))
    if declined:
        value = DECLINE if question_id.startswith('application.eeo.') and text.casefold() != 'skip' else None
    else:
        value = _parse_value(question_id, text, known_values(facts))
    return {'category': question_id.split('.')[0], 'key': question_id, 'value': value,
            'source_kind': source_kind, 'source_ref': question_id, 'quote': answer,
            'confidence': 1.0 if declined or value is not None else 0.0,
            'status': 'declined' if declined else 'active'}
