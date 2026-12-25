"""Read public ATS schemas. The sole POST is Ashby's fixed read-only GraphQL query."""
from collections import Counter
import json
from pathlib import Path

import httpx

from .ats_locations import posting_locations
from .ats_lever import lever_field, parse_lever_html
from .ats_schema import GREENHOUSE_DATA_CONSENT, GREENHOUSE_DEMOGRAPHIC_CONSENT, ApplicationForm, FieldType, FormField, Option, Posting, parse_posting

ASHBY_QUERY = Path(__file__).with_name('ApiJobPosting.graphql').read_text(encoding='utf-8')
GREENHOUSE_TYPES: dict[str, FieldType] = {'input_text': 'text', 'textarea': 'textarea', 'input_file': 'file',
    'input_hidden': 'hidden', 'multi_value_single_select': 'single_select', 'multi_value_multi_select': 'multi_select'}
ASHBY_TYPES: dict[str, FieldType] = {'String': 'text', 'Email': 'email', 'File': 'file', 'Phone': 'phone',
    'Location': 'location', 'Date': 'date', 'Boolean': 'boolean', 'LongText': 'textarea',
    'ValueSelect': 'single_select', 'MultiValueSelect': 'multi_select', 'Number': 'number', 'Url': 'url'}


def greenhouse_consent(payload: dict) -> FormField | None:
    company = payload.get('company_name')
    entries = payload.get('data_compliance') or []
    if (payload.get('language') != 'en' or not isinstance(company, str) or not company.strip()
            or not isinstance(entries, list) or len(entries) != 1):
        return None
    policy = entries[0]
    if not isinstance(policy, dict):
        return None
    if policy.get('type') != 'gdpr':
        return None
    days = policy.get('retention_period')
    flags = ('requires_consent', 'requires_processing_consent', 'requires_retention_consent')
    demographic = policy.get('demographic_data_consent_applies')
    if (demographic is True and (payload.get('demographic_questions') or {}).get('questions')
            and all(policy.get(k) is False for k in flags)):
        key = GREENHOUSE_DEMOGRAPHIC_CONSENT
        label = (f'By checking this box, I consent to {company.strip()} collecting, storing, and processing '
                 'my responses to the demographic data surveys above.')
    elif demographic is False and type(days) is int and days > 0 and all(policy.get(k) is True for k in flags):
        key = GREENHOUSE_DATA_CONSENT
        label = (f'{company.strip()} has my consent to collect, store, and process my data for the purpose '
                 f'of considering me for employment, and for up to {days} days thereafter.')
    else:
        return None
    return FormField(id=key, name=key, control_id=key + '_1', type='multi_select', raw_type='checkbox', label=label,
                     options=[Option(value='1', label='I consent')], section='Data privacy', required=True)


def greenhouse_fields(payload: dict) -> list[FormField]:
    fields = []
    sections = [(k, payload.get(k) or [], False) for k in ('questions', 'location_questions')]
    for block in payload.get('compliance') or []:
        sections.append((block['type'], block['questions'], True))
    for section, questions, survey in sections:
        for q in questions:
            for control in q['fields']:
                name, raw = control['name'], control['type']
                kind = GREENHOUSE_TYPES.get(raw, 'unsupported')
                if kind == 'text' and name in ('email', 'phone', 'location'):
                    kind = name
                fields.append(FormField(id=name, name=name, label=q['label'].strip(), type=kind, raw_type=raw,
                    required=False if q.get('required') is None else q['required'], file_upload=kind == 'file', section=section, survey=survey,
                    description=q.get('description') or '', placeholder=control.get('placeholder') or '',
                    options=[Option(value=str(o['value']), label=o['label'])
                    for o in control.get('values', [])], alternative_group=q['fields'][0]['name'] if len(q['fields']) > 1 else ''))
    for q in (payload.get('demographic_questions') or {}).get('questions', []):
        key = str(q['id'])
        fields.append(FormField(id=key, name=key, label=q['label'], raw_type=q['type'],
            type=GREENHOUSE_TYPES.get(q['type'], 'unsupported'), required=False if q.get('required') is None else q['required'], survey=True,
            section='demographic_questions', options=[Option(value=str(o['id']), label=o['label']) for o in q['answer_options']]))
    if (consent := greenhouse_consent(payload)) and not any(f.name == consent.name for f in fields):
        fields.append(consent)
    return fields


def ashby_fields(payload: dict) -> list[FormField]:
    fields = []
    forms = [payload['applicationForm'], *(payload.get('surveyForms') or [])]
    for index, form in enumerate(forms):
        survey = index > 0
        for section in form['sections']:
            for entry in section['fieldEntries']:
                control = entry['field']
                key = control.get('path') or entry['id']
                raw = control['type']
                fields.append(FormField(id=key, name=key, control_id=entry['id'], label=control['title'],
                    type='hidden' if section.get('isHidden') or entry.get('isHidden') else ASHBY_TYPES.get(raw, 'unsupported'),
                    raw_type=raw, required=entry['isRequired'], file_upload=raw == 'File',
                    survey=survey, section=section.get('title') or ('Survey' if survey else 'Application'),
                    options=[Option(value=str(o['value']), label=o['label']) for o in control.get('selectableValues') or []],
                    description=entry.get('descriptionHtml') or control.get('descriptionHtml') or '',
                    placeholder=control.get('placeholder') or ''))
    counts = Counter(f.name for f in fields)
    for f in fields:
        if counts[f.name] > 1:
            f.id = f.control_id
    return fields


def normalize_form(posting: Posting, payload: dict, lever_form: str | list[dict] | None = None) -> ApplicationForm:
    if str(payload['id']) != posting.job_id:
        raise ValueError('Public response belongs to another posting')
    title = payload['text'] if posting.ats == 'lever' else payload['title']
    if posting.ats == 'greenhouse':
        fields = greenhouse_fields(payload)
    elif posting.ats == 'ashby':
        fields = ashby_fields(payload)
    else:
        if not isinstance(lever_form, (list, str)) or parse_posting(payload['applyUrl']) != posting:
            raise ValueError('Lever form missing or belongs to another posting')
        fields = parse_lever_html(lever_form) if isinstance(lever_form, str) else [lever_field(r) for r in lever_form]
    return ApplicationForm(ats=posting.ats, board=posting.board, job_id=posting.job_id, title=title,
        country=(payload.get('country') or '') if posting.ats == 'lever' else '',
        locations=posting_locations(posting.ats, payload),
        source_url=posting.source_url, apply_url=posting.apply_url, fields=fields)


class PostingClosed(ValueError):
    """An authoritative response from the public posting endpoint."""


def posting_payload(posting: Posting, client: httpx.Client, *, get_only=False) -> dict:
    if parse_posting(posting.apply_url) != posting:
        raise ValueError('Invalid public posting identity')
    if posting.ats == 'ashby':
        variables = {'organizationHostedJobsPageName': posting.board, 'jobPostingId': posting.job_id}
        query = {'operationName': 'ApiJobPosting', 'query': ASHBY_QUERY}
        headers = {'Origin': 'https://jobs.ashbyhq.com', 'Referer': posting.apply_url}
        if get_only:
            response = client.get(posting.source_url, headers=headers, params={
                **query, 'op': 'ApiJobPosting', 'variables': json.dumps(variables)})
        else:
            response = client.post(posting.source_url, headers=headers, json={**query, 'variables': variables})
        body = response.raise_for_status().json()
        if body.get('errors') or 'jobPosting' not in (body.get('data') or {}):
            raise ValueError('Ashby could not return this posting and its form')
        if body['data']['jobPosting'] is None:
            raise PostingClosed('Ashby no longer lists this posting.')
        return body['data']['jobPosting']
    response = client.get(posting.source_url)
    if response.status_code in (404, 410):
        raise PostingClosed('The employer no longer lists this posting.')
    payload = response.raise_for_status().json()
    if posting.ats == 'lever' and (str(payload['id']) != posting.job_id or parse_posting(payload['applyUrl']) != posting):
        raise ValueError('Lever apply URL does not match this posting')
    return payload


def read_form(posting: Posting, *, transport: httpx.BaseTransport | None = None, get_only=False) -> ApplicationForm:
    """Fetch only validated board URLs. Do not follow redirects or trust returned destinations."""
    with httpx.Client(transport=transport, timeout=15, follow_redirects=False) as client:
        payload = posting_payload(posting, client, get_only=get_only)
        html = client.get(posting.apply_url).raise_for_status().text if posting.ats == 'lever' else None
        return normalize_form(posting, payload, html)
