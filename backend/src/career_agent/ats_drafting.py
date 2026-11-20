"""Draft from explicit facts and saved answers. Keep the evidence decision for each field."""
from collections import Counter
from collections.abc import Callable
import re

from pydantic import BaseModel, Field

from .application_judgment import confirmed_equivalent, normalize, question_category
from .ats_schema import ApplicationForm, FormField, coverage
from .writing import check_numbers


class Answer(BaseModel):
    value: str | list[str] | None = None
    source: str = ''
    needs_review: bool = True
    reason: str = 'No matching candidate fact or saved answer.'
    evidence: list[dict] = Field(default_factory=list)


class Draft(BaseModel):
    answers: dict[str, Answer]
    required_fields: int
    answered_required: int
    field_coverage: float


LABELS = {
    'name': 'full_name', 'full name': 'full_name', 'legal name': 'full_name',
    'first name': 'first_name', 'last name': 'last_name', 'email': 'email', 'email address': 'email',
    'phone': 'phone', 'phone number': 'phone', 'location': 'location', 'current location': 'location',
    'where are you currently located': 'location', 'city': 'city', 'state': 'state', 'country': 'country',
    'please select the country where you currently reside': 'country', 'current company': 'current_company',
    'street address': 'street_address', 'address': 'street_address', 'zip code': 'postal_code', 'postal code': 'postal_code',
    'linkedin profile': 'linkedin_url', 'linkedin url': 'linkedin_url', 'linkedin': 'linkedin_url',
    'github url': 'github_url', 'github': 'github_url', 'github profile': 'github_url',
    'portfolio url': 'portfolio_url', 'portfolio': 'portfolio_url', 'website': 'website', 'other website': 'website',
    'personal website': 'website', 'other website url': 'website', 'start date': 'start_date',
    'earliest start date': 'start_date', 'when can you start a new role': 'start_date',
    'when are you available to start': 'start_date', 'available start date': 'start_date',
    'are you open to relocation': 'willing_to_relocate', 'willing to relocate': 'willing_to_relocate',
    'when can you start': 'start_date', 'are you willing to relocate': 'willing_to_relocate',
}
NAME_KEYS = {'_systemfield_name': 'full_name', '_systemfield_email': 'email', 'first_name': 'first_name',
             'last_name': 'last_name', 'email': 'email', 'phone': 'phone', 'name': 'full_name',
             'org': 'current_company', 'location': 'location'}
COUNTRY_ALIASES = {'us': 'united states', 'usa': 'united states', 'u.s.': 'united states',
                   'united states of america': 'united states', 'uk': 'united kingdom'}


def _eligibility(question: str, profile: dict, job: dict) -> tuple[str, str] | None:
    """Match a positive, single-issue question with an explicitly scoped country fact."""
    patterns = {
        'work_authorization': r'are you (?:currently |legally )*(?:authorized|authorised|eligible) to work in (.+)',
        'visa_sponsorship': r'(?:will you now or in the future|do you now or will you in the future|do you) require (?:visa sponsorship|sponsorship for employment visa status)(?: to work)? in (.+)',
    }
    local_scope = {
        'work authorization': 'work_authorization', 'visa sponsorship': 'visa_sponsorship',
        'do you require visa sponsorship': 'visa_sponsorship',
        'do you require visa sponsorship now or in the future': 'visa_sponsorship',
        'are you legally authorized to work in this country': 'work_authorization',
    }
    if key := local_scope.get(question):
        question = ('are you authorized to work in this country' if key == 'work_authorization'
                    else 'do you require visa sponsorship in this country')
    for key, pattern in patterns.items():
        match = re.fullmatch(pattern, question)
        if not match:
            continue
        country = match[1].removeprefix('the ')
        if country in ('country where the job is located', 'country where this role is based', 'this country', 'this location'):
            country = normalize(job.get('country') or job.get('location') or '')
        country = COUNTRY_ALIASES.get(country, country)
        for region, value in profile.get(key, {}).items():
            if COUNTRY_ALIASES.get(normalize(region), normalize(region)) == country:
                return f'profile.{key}.{region}', 'Yes' if value else 'No'
    return None


def _fact(field: FormField, profile: dict, job: dict) -> tuple[str, str] | None:
    q = normalize(field.label).rstrip('?.: ')
    for label, value in profile.get('answers', {}).items():
        if value.strip() and (label == field.id or field.label and normalize(label) == normalize(field.label)):
            return 'saved_answer', value.strip()
    equivalent = confirmed_equivalent(profile, field.label, job)
    if equivalent and (equivalent[0] in profile.get('answers', {}) or equivalent[0] == 'Saved LinkedIn profile URL'
                       or equivalent[0] == 'Confirmed US work authorization and no sponsorship requirement'):
        return 'confirmed_equivalent', equivalent[1]
    key = LABELS.get(q) or NAME_KEYS.get(field.name)
    if key == 'full_name':
        if all(profile.get(k) for k in ('first_name', 'last_name')):
            return 'profile.full_name', profile['first_name'] + ' ' + profile['last_name']
    elif key:
        value = profile.get(key)
        if isinstance(value, bool):
            return 'profile.' + key, 'Yes' if value else 'No'
        if isinstance(value, str) and value.strip():
            return 'profile.' + key, value.strip()
    return _eligibility(q, profile, job)


def _choice(field: FormField, value: str) -> str | list[str] | None:
    if field.type == 'boolean':
        return {'yes': 'Yes', 'no': 'No', 'true': 'Yes', 'false': 'No'}.get(normalize(value))
    if field.type not in ('single_select', 'multi_select'):
        return value
    # Allow an exact option containing a comma. Use newlines for multiple saved choices.
    selected = []
    for entry in value.splitlines():
        matches = [o for o in field.options if o.value and normalize(entry) in (normalize(o.label), normalize(o.value))]
        if len(matches) != 1:
            return None
        selected.append(matches[0].value)
    if field.type == 'multi_select':
        return selected
    return selected[0] if len(selected) == 1 else None


def draft_form(form: ApplicationForm, profile: dict, files: dict[str, str], *, job: dict | None = None,
               job_answers: dict[str, str] | None = None,
               assess: Callable[[list[str]], list[dict]] | None = None) -> Draft:
    """File values are attachment roles, never an employer- or model-supplied path."""
    answers: dict[str, Answer] = {}
    prose = []
    job = dict(job or {})
    if form.country:
        job['country'] = form.country
    labels = Counter(normalize(f.label) for f in form.fields if not f.survey and f.type != 'hidden')
    for f in form.fields:
        answer = Answer()
        if f.type in ('hidden', 'unsupported'):
            answer = Answer(reason='Employer-managed or unsupported control.', needs_review=f.type != 'hidden')
        elif f.survey or question_category(f.label) == 'demographic':
            answer = Answer(reason='Personal survey question left for the candidate.')
            # Only a direct answer saved for this application can populate a survey.
            explicit = (job_answers or {}).get(f.id) or (job_answers or {}).get(f.label)
            if explicit and (selected := _choice(f, explicit)) is not None:
                answer = Answer(value=selected, source='job_answer', reason='Explicit answer for this job.', needs_review=True)
        elif f.file_upload:
            label = re.sub(r'^(?:please )?(?:upload|attach|provide) (?:your |a )?', '', normalize(f.label))
            role = None
            if f.name in ('resume', '_systemfield_resume') or label in ('resume', 'resume/cv', 'cv', 'résumé'):
                role = 'resume'
            elif f.name == 'cover_letter' or label == 'cover letter':
                role = 'cover_letter'
            if role and role in files:
                answer = Answer(value=role, source='document', reason=files[role], needs_review=False)
        elif (not f.label or labels[normalize(f.label)] > 1 or normalize(f.label) in ('yes','no','other')) and f.id not in profile.get('answers', {}):
            answer = Answer(reason='No unique question label. A field-specific answer is needed.')
        elif fact := _fact(f, profile, job):
            source, text = fact
            value = _choice(f, text)
            if value is not None:
                answer = Answer(value=value, source=source, needs_review=False, reason='Matched supplied answer.')
            else:
                answer = Answer(reason='Saved answer does not uniquely match an offered option.')
        elif (f.type in ('text', 'textarea') and f.label and not f.alternative_group
              and question_category(f.label) in ('qualification', 'motivation')
              and re.search(r'\b(why|describe|tell us|what interests|what is something)\b', f.label, re.I)):
            prose.append(f)
        answers[f.id] = answer
    if assess and prose:
        judgments = {j['question']: j for j in assess(list(dict.fromkeys(f.label for f in prose)))}
        for f in prose:
            j = judgments.get(f.label, {})
            if (j.get('status') == 'supported' and j.get('citation_check') and j.get('evidence')
                    and not j.get('omitted_unverified_citations') and j.get('answer')):
                try:
                    check_numbers(j['answer'], j['evidence'])
                except ValueError:
                    answers[f.id] = Answer(reason='Proposed numbers were missing from the cited evidence.')
                    continue
                answers[f.id] = Answer(value=j['answer'], source='model_judgment', reason=j['explanation'],
                                       evidence=j['evidence'], needs_review=True)
    return Draft(answers=answers, **coverage(form.fields, {k for k, a in answers.items() if a.value is not None}))
