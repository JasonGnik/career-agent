"""The model describes source fields. The importer owns the profile key format."""
import re
from typing import Literal, get_args

from pydantic import Field, ValidationError

from .models import StrictModel
from .profile_import import _slug
from .profile_projection import CONTACT_FIELDS, ContactField


ProfileField = Literal['headline', 'summary']
RoleField = Literal['company', 'title', 'start', 'end', 'location', 'bullet']
SchoolField = Literal['school', 'degree', 'dates']
NamedCategory = Literal['skills', 'certifications', 'languages', 'links']
SKILL_CATEGORIES = ('named_entry', 'skill', 'skills', 'technologies')


class QuotedValue(StrictModel):
    value: str
    quote: str


class Identity(QuotedValue):
    category: Literal['identity']
    field: ContactField


class Profile(QuotedValue):
    category: Literal['profile']
    field: ProfileField


class Experience(QuotedValue):
    category: Literal['experience']
    company: str
    title: str
    field: RoleField


class Education(QuotedValue):
    category: Literal['education']
    school: str
    field: SchoolField


class NamedEntry(StrictModel):
    category: NamedCategory
    name: str = Field(description='Copy the complete entry, including any proficiency. For links, copy the URL.')
    quote: str
    value: str | None = Field(default=None, description='Omit when name is the full value. Otherwise copy the qualified entry or URL.')


Observation = Identity | Profile | Experience | Education | NamedEntry


class Extraction(StrictModel):
    facts: list[Observation]


TOOL = dict(name='extract_profile_facts', description='Return quoted fields from the supplied document.',
            input_schema=Extraction.model_json_schema())
# Dispatch each row independently so a single invalid entry cannot discard its siblings.
MODELS = {'experience': Experience, 'education': Education, 'identity': Identity, 'profile': Profile,
          **dict.fromkeys(get_args(NamedCategory), NamedEntry)}


class LegacyEntry(QuotedValue):
    category: str
    key: str


def _named_key(category, value):
    return f'{category}.{_slug(value.split(" (")[0])}'


def _role_key(role, field, value):
    suffix = f'bullet.{_slug(value)}' if field == 'bullet' else field
    return f'experience.{role}.{suffix}'


def _legacy_key(item, value):
    category = item.category
    path = item.key.strip().removeprefix(category + '.')
    # Earlier responses could put interests from a combined Skills & Interests
    # section into a skills/profile row with an explicit interests-* key.
    if category in ('skills', 'profile') and path.startswith(('interests-', 'interests.')):
        raise ValueError('Interests have no supported profile field')
    if category == 'experience':
        role, _, field = path.partition('.')
        if re.fullmatch(r'bullet\.[\w-]+', field):
            field = 'bullet'
        if not re.fullmatch(r'[\w-]+~[\w-]+', role) or field not in get_args(RoleField):
            raise ValueError('Experience key requires company~title and a supported field')
        return _role_key(role, field, value)
    if category == 'education':
        school, _, field = path.partition('.')
        if not re.fullmatch(r'[\w-]+', school) or field not in get_args(SchoolField):
            raise ValueError('Education key requires a school and a supported field')
        return f'education.{school}.{field}'
    if category in ('identity', 'profile'):
        allowed = CONTACT_FIELDS if category == 'identity' else get_args(ProfileField)
        if path not in allowed:
            raise ValueError(f'Unsupported {category} field')
        return f'{category}.{path}'
    if not re.fullmatch(r'[\w-]+', path):
        raise ValueError(f'Invalid {category} key')
    return _named_key(category, value)


def _subject_slug(item, field, value, document):
    subject = ' '.join(getattr(item, field).split())
    if not subject or subject not in document:
        raise ValueError(f'{item.category.capitalize()} {field} absent from document')
    if field == item.field and subject != value:
        raise ValueError(f'{item.category.capitalize()} {field} disagrees with value')
    return _slug(subject)


def observation_fields(proposal, document):
    """Return (key, value, proposed quote). Document and subject comparisons fold whitespace only."""
    if not isinstance(proposal, dict):
        raise ValueError('Observation must be an object')
    category = proposal.get('category')
    if category in SKILL_CATEGORIES:
        proposal = dict(proposal, category='skills')
        if proposal.get('field') in SKILL_CATEGORIES:
            del proposal['field']
        if isinstance(proposal.get('key'), str):
            proposal['key'] = proposal['key'].removeprefix(f'{category}.')
        elif 'name' not in proposal:
            proposal['name'] = proposal.get('value')
        category = 'skills'
    elif category == 'summary':
        proposal = dict(proposal, category='profile', field='summary')
        category = 'profile'
    if category == 'interests':
        raise ValueError('Interests have no supported profile field')
    if not isinstance(category, str) or category not in MODELS:
        raise ValueError('Unsupported observation category')
    legacy = 'key' in proposal and not (proposal.keys() & {'field', 'company', 'title', 'school', 'name'})
    try:
        if legacy:
            item = LegacyEntry.model_validate(proposal)
        else:
            item = MODELS[category].model_validate({k: v for k, v in proposal.items() if k != 'key'})
    except ValidationError as exc:
        error = exc.errors(include_input=False, include_url=False)[0]
        field = error['loc'][0]
        if error['type'] == 'missing':
            raise ValueError(f'Missing {category} field: {field}') from None
        if error['type'] == 'literal_error':
            raise ValueError(f'Unsupported {category} field') from None
        raise ValueError(f'Invalid {category} observation') from None

    literal = item.name if isinstance(item, NamedEntry) and item.value is None else item.value
    value = ' '.join(literal.split())
    if not value:
        raise ValueError('Empty observation value')
    if isinstance(item, LegacyEntry):
        key = _legacy_key(item, value)
    elif isinstance(item, NamedEntry):
        name = ' '.join(item.name.split())
        if not name or (name != value and name not in (document if category == 'links' else value)):
            raise ValueError(f'Unsupported {category} subject name')
        key = _named_key(category, value)
    elif isinstance(item, Experience):
        company = _subject_slug(item, 'company', value, document)
        title = _subject_slug(item, 'title', value, document)
        key = _role_key(f'{company}~{title}', item.field, value)
    elif isinstance(item, Education):
        school = _subject_slug(item, 'school', value, document)
        key = f'education.{school}.{item.field}'
    else:
        key = f'{category}.{item.field}'
    return key, value, item.quote
