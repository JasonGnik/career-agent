"""Public posting identities, form controls and required-question coverage."""
from collections.abc import Collection
from dataclasses import dataclass
import re
from typing import Literal
from urllib.parse import parse_qs, unquote, urlsplit

from pydantic import BaseModel, Field, model_validator

GREENHOUSE = {'boards.greenhouse.io', 'job-boards.greenhouse.io',
              'boards.eu.greenhouse.io', 'job-boards.eu.greenhouse.io'}
GREENHOUSE_DATA_CONSENT = 'gdpr_consent_given'
GREENHOUSE_DEMOGRAPHIC_CONSENT = 'gdpr_demographic_data_consent_given'
LEVER = {'jobs.lever.co', 'jobs.eu.lever.co'}
ASHBY = 'jobs.ashbyhq.com'
BOARD = r'[A-Za-z0-9_-]+'
UUID = r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}'
DOM_ATS = Literal['icims', 'smartrecruiters', 'taleo', 'successfactors', 'jobvite', 'bamboohr',
                  'rippling', 'workable', 'oracle', 'paylocity', 'custom']
ATS = Literal['greenhouse', 'lever', 'ashby', 'workday', DOM_ATS]


def uses_dom(ats: ATS) -> bool:
    return ats not in ('greenhouse', 'lever', 'ashby', 'workday')


FieldType = Literal['text', 'textarea', 'email', 'phone', 'date', 'number', 'boolean',
                    'single_select', 'multi_select', 'file', 'hidden', 'location', 'url', 'unsupported']


@dataclass(frozen=True)
class Posting:
    ats: ATS
    board: str
    job_id: str
    host: str
    locale: str = ''
    original_url: str = ''

    @property
    def apply_url(self) -> str:
        if uses_dom(self.ats):
            return self.original_url
        if self.ats == 'workday':
            return f'https://{self.host}/{self.locale}{self.board}/job/{self.job_id}'
        base = f'https://{self.host}/{self.board}'
        if self.ats == 'greenhouse':
            return f'{base}/jobs/{self.job_id}'
        suffix = 'apply' if self.ats == 'lever' else 'application'
        return f'{base}/{self.job_id}/{suffix}'

    @property
    def source_url(self) -> str:
        if uses_dom(self.ats):
            return self.original_url
        if self.ats == 'workday':
            tenant = self.host.split('.')[0]
            return f'https://{self.host}/wday/cxs/{tenant}/{self.board}/job/{self.job_id}'
        if self.ats == 'greenhouse':
            return f'https://boards-api.greenhouse.io/v1/boards/{self.board}/jobs/{self.job_id}?questions=true'
        if self.ats == 'lever':
            api = 'api.eu.lever.co' if self.host == 'jobs.eu.lever.co' else 'api.lever.co'
            return f'https://{api}/v0/postings/{self.board}/{self.job_id}'
        return 'https://jobs.ashbyhq.com/api/non-user-graphql?op=ApiJobPosting'

    @property
    def greenhouse_embed_url(self) -> str:
        return f'https://{self.host}/embed/job_app?for={self.board}&token={self.job_id}'


def parse_posting(url: str, *, board: str = '', saved_id: str = '') -> Posting | None:
    """Company gh_jid links need an independently known tenant. Never fetch the company URL."""
    if not url:
        return None
    try:
        p = urlsplit(url)
        if p.scheme != 'https' or not p.hostname or p.username is not None or p.password is not None or p.port not in (None, 443):
            return None
    except (ValueError, TypeError):
        return None
    host = p.hostname
    if host in GREENHOUSE:
        if m := re.fullmatch(rf'/({BOARD})/jobs/([0-9]+)/?', p.path):
            if (saved_id.startswith('greenhouse:') and saved_id != f'greenhouse:{m[1]}:{m[2]}'
                    or board and board != m[1]):
                raise ValueError('Saved Greenhouse identity conflicts with posting URL')
            # Navigate directly to the current board, including for legacy boards.* links.
            hosted = 'job-' + host if host.startswith('boards.') else host
            return Posting('greenhouse', m[1], m[2], hosted)
    elif host in LEVER:
        if m := re.fullmatch(rf'/({BOARD})/([A-Za-z0-9-]+)(?:/apply)?/?', p.path):
            return Posting('lever', m[1], m[2], host)
    elif host == ASHBY:
        if m := re.fullmatch(rf'/({BOARD})/({UUID})(?:/application)?/?', p.path):
            return Posting('ashby', m[1], m[2], host)
    else:
        ids = parse_qs(p.query).get('gh_jid', [])
        if len(ids) == 1 and re.fullmatch(r'[0-9]+', ids[0]):
            if saved_id.startswith('greenhouse:'):
                m = re.fullmatch(rf'greenhouse:({BOARD}):([0-9]+)', saved_id)
                if not m or m[2] != ids[0] or board and board != m[1]:
                    raise ValueError('Saved Greenhouse identity conflicts with posting URL')
                board = m[1]
            if re.fullmatch(BOARD, board):
                return Posting('greenhouse', board, ids[0], 'job-boards.greenhouse.io')
    return None


def parse_deck_posting(url: str) -> Posting | None:
    """Workday support is specific to the application deck browser."""
    posting = parse_posting(url)
    if posting or not url:
        return posting
    try:
        p = urlsplit(url)
        if (p.scheme != 'https' or p.username is not None or p.password is not None or p.port not in (None, 443)
                or not re.fullmatch(r'[a-z0-9-]+(?:\.wd\d+)?\.myworkdayjobs\.com', p.hostname or '')):
            return None
    except (TypeError, ValueError):
        return None
    path = re.sub(r'/apply(?:/(?:applyManually|autofillWithResume))?/?$', '', p.path)
    match = re.fullmatch(rf'/([a-z]{{2}}-[A-Z]{{2}}/)?({BOARD})/job/([\w%.~+()-]+(?:/[\w%.~+()-]+)*)/?', path)
    if match and all(unquote(part) not in ('.', '..') and not re.search(r'[/\\%\x00-\x1f]', unquote(part))
                     for part in match[3].split('/')):
        return Posting('workday', match[2], match[3], p.hostname, match[1] or '')
    return None


class Option(BaseModel):
    value: str
    label: str


class FormField(BaseModel):
    id: str
    name: str
    label: str
    type: FieldType
    required: bool
    options: list[Option] = Field(default_factory=list)
    file_upload: bool = False
    raw_type: str
    control_id: str = ''
    data_qa: str = ''
    section: str = ''
    description: str = ''
    placeholder: str = ''
    survey: bool = False
    accept: str = ''
    alternative_group: str = ''


class ApplicationForm(BaseModel):
    ats: ATS
    board: str
    job_id: str
    title: str
    country: str = ''
    locations: list[str] = Field(default_factory=list)
    risk_flags: list[str] = Field(default_factory=list)
    apply_url: str
    source_url: str
    fields: list[FormField]
    greenhouse_embedded: bool = False

    @property
    def browser_url(self) -> str:
        if not self.greenhouse_embedded:
            return self.apply_url
        posting = parse_posting(self.apply_url)
        if (not posting or posting.ats != self.ats or posting.ats != 'greenhouse'
                or posting.board != self.board or posting.job_id != self.job_id):
            raise ValueError('Invalid embedded Greenhouse posting identity.')
        return posting.greenhouse_embed_url

    @model_validator(mode='after')
    def distinct_fields(self):
        if (not self.fields and self.ats != 'workday') or len({f.id for f in self.fields}) != len(self.fields):
            raise ValueError('Empty form or duplicate field identity')
        return self


def required_groups(fields: list[FormField]) -> list[set[str]]:
    groups: dict[str, set[str]] = {}
    for f in fields:
        if f.required and f.type != 'hidden':
            groups.setdefault(f.alternative_group or f.id, set()).add(f.id)
    return list(groups.values())


def reviewed_form(reviewed: ApplicationForm, fresh: ApplicationForm, *,
                  keep_preceding: Collection[str] = (), allow_new_required=False) -> ApplicationForm | None:
    """Bind fresh selectors to reviewed IDs. Retained answers must mean exactly the same thing."""
    if reviewed.model_dump(exclude={'fields','risk_flags'}) != fresh.model_dump(exclude={'fields','risk_flags'}):
        return None

    def stable(field):
        if reviewed.ats != 'ashby':
            return field
        key = re.sub(rf'^{UUID}_', '', field.control_id)
        return field.model_copy(update={k: key for k in ('control_id', 'id', 'name')
                                        if getattr(field, k) == field.control_id})

    previous = {stable(f).id: (i, f) for i, f in enumerate(reviewed.fields)}
    current = [stable(f).id for f in fresh.fields]
    if len(previous) != len(reviewed.fields) or len(set(current)) != len(current):
        return None
    reviewed_ids = {f.id for f in reviewed.fields}
    fields = []
    last_index = -1
    for index, new in enumerate(fresh.fields):
        prior = previous.get(current[index])
        if prior is None:
            if new.id in reviewed_ids or (new.required and new.type != 'hidden' and not allow_new_required):
                return None
            fields.append(new)
            continue
        old_index, old = prior
        if reviewed.ats != 'ashby' and old_index < last_index:
            return None
        last_index = old_index
        expected = stable(old)
        if allow_new_required and new.required and not old.required:
            expected = expected.model_copy(update={'required': True})
        if expected != stable(new):
            return None
        if old.id in keep_preceding:
            before = stable(reviewed.fields[old_index - 1]).id if old_index else None
            if before != (current[index - 1] if index else None):
                return None
        fields.append(new.model_copy(update={'id': old.id}))
    if len({field.id for field in fields}) != len(fields):
        return None
    return fresh.model_copy(update={'fields': fields})


def coverage(fields: list[FormField], answered: set[str]) -> dict:
    required = required_groups(fields)
    count = sum(bool(group & answered) for group in required)
    return {'answered_required': count, 'required_fields': len(required),
            'field_coverage': count / len(required) if required else 1.0}
