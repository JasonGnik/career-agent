"""Apply-profile overlay, conservative cross-job answer memory and field policies."""
import hashlib
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Literal

from pydantic import Field

from .application_judgment import normalize, question_category
from .applications import ApplicationProfile, get_application_profile, _original
from .ats_consent import human_only
from .ats_drafting import Answer, DECLINE_OPTIONS, LABELS, _choice, draft_evidence, draft_form
from .ats_locations import posting_country
from .finder.salary import AMOUNT, amount
from .models import StrictModel
from .profile_facts import profile_facts


class Location(StrictModel):
    city: str = ''
    state: str = ''
    country: str = ''


class ApplyProfile(ApplicationProfile):
    location: Location | str | None = None
    linkedin_url: str | None = None
    github_url: str | None = None
    website: str | None = None
    work_authorized_us: bool | None = Field(default=None, strict=True)
    needs_sponsorship: bool | None = Field(default=None, strict=True)
    start_date_offset_days: int = Field(default=14, ge=0, le=730)
    salary_policy: Literal['posting_range'] = 'posting_range'
    fallback_salary_text: str = ''
    eeo_policy: Literal['decline'] = 'decline'
    resume_pdf: str | None = None

    # ApplicationProfile trims strings. Structured location is normalized after validation.
    @classmethod
    def clean(cls, value):
        return value.strip() if isinstance(value, str) else value


def load_profile(store, scope, today=None):
    root = store.app_path.parent.resolve()
    path = root / 'apply-profile.json'
    cfg = ApplyProfile.model_validate_json(path.read_text()) if path.is_file() else ApplyProfile()
    profile = get_application_profile(store, scope)
    supplied = cfg.model_dump(exclude_unset=True, include=set(ApplicationProfile.model_fields))
    location = supplied.pop('location', ...)
    profile.update({k: '' if v is None else v for k, v in supplied.items()})
    if location is not ...:
        for key in ('city', 'state', 'country'):
            profile[key] = location.get(key, '') if isinstance(location, dict) else ''
        profile['location'] = ', '.join(filter(None, (profile['city'], profile['state'], profile['country']))) if isinstance(location, dict) else location or ''
    for key, value in [('work_authorization', cfg.work_authorized_us), ('visa_sponsorship', cfg.needs_sponsorship)]:
        if value is not None:
            profile[key] = {**profile.get(key, {}), 'United States': value}
    profile.update(start_date=((today or date.today()) + timedelta(days=cfg.start_date_offset_days)).isoformat(),
                   salary_expectation=None, eeo={})
    files = {}
    if cfg.resume_pdf:
        pdf = Path(cfg.resume_pdf)
        if (pdf.is_absolute() and pdf.resolve().is_relative_to(root) and pdf.suffix.lower() == '.pdf'
                and not pdf.is_symlink() and pdf.is_file() and pdf.stat().st_size <= 5_000_000):
            files['resume'] = str(pdf.resolve())
    else:
        selected = store.get(scope, 'settings', 'finder_resume') or {}
        document = store.get(scope, 'document', selected.get('document_id')) or {}
        original = _original(store, document)
        if original and original.get('media_type') == 'application/pdf':
            files['resume'] = str(root / 'uploads' / original['storage_key'])
    return profile, files, cfg


def cover_field(field):
    return 'cover letter' in normalize(field.label) or field.name.startswith('cover_letter')


def memory_key(field, company):
    """Only stable personal facts and generic project questions travel between employers."""
    q = normalize(field.label).rstrip('?.: ')
    if (field.type in ('hidden', 'unsupported', 'file', 'date') or human_only(field) or field.survey
            or cover_field(field) or company.casefold() in q or question_category(q) != 'qualification'
            or re.search(r'\b(why|here|us at|our|this|role|position|company|employer|above|previous answer|'
                         r'when|availability|start date|available|sponsor|authorization)\b', q)):
        return None
    q = re.sub(r'^please\s+', '', q)
    q = re.sub(r'^tell us about (?:a|an) ', 'describe a ', q)
    canonical = LABELS.get(q) or re.sub(r'[^\w]+', ' ', q).strip()
    return hashlib.sha256(canonical.encode()).hexdigest()


def standard(value, reason, source='standard answer'):
    return Answer(value=value, reason=reason, source=source, needs_review=False)


def posting_salary(job):
    if job.get('salary'):
        return job['salary']
    # Keep currency and period; multiple location bands need a personal choice.
    band = rf'(?:USD\s*\$?|US\$|\$|CAD\s*\$?|EUR\s*|€|£)\s*{AMOUNT}\s*(?:[-–—]|to)\s*[$€£]?\s*{AMOUNT}'
    lines = re.split(r'\n|(?<=[.!?])\s+', job.get('description', ''))
    pay_lines = [line for line in lines if re.search(r'\b(?:salary|base pay|hourly rate|pay range|annual pay)\b', line, re.I)]
    ranges = re.findall(band + r'(?:\s*(?:/|per\s+|a\s+)?(?:hour|year|annum|annually|hourly|yearly)\b)?',
                        '\n'.join(pay_lines), re.I)
    return ranges[0] if len(ranges) == 1 else ''


def draft_answers(store, scope, form, job, profile, files, cfg):
    facts = draft_evidence(profile_facts(store, scope), profile)
    draft = draft_form(form, profile, files, job={**job, 'country': posting_country(form)}, fact_evidence=facts)
    questions = []
    for f in form.fields:
        a = draft.answers[f.id]
        q = normalize(f.label)
        category = question_category(q)
        if f.type in ('unsupported', 'hidden') or human_only(f):
            continue
        if f.survey or category == 'demographic':
            a = Answer(reason='Optional self-identification is left blank.', needs_review=False)
            if f.required:
                choices = [o.value for o in f.options if normalize(o.label).strip(' .') in DECLINE_OPTIONS]
                a = (standard(choices if f.type == 'multi_select' else choices[0], 'Required survey decline option.', 'job_answer')
                     if len(choices) == 1 else Answer(reason='No unique decline option.'))
        elif category == 'salary':
            a = Answer(reason=cfg.fallback_salary_text or 'Confirm a salary expectation for this question.')
            salary = posting_salary(job)
            band = re.search(rf'({AMOUNT})\s*(?:[-–—]|to)\s*[$€£]?\s*({AMOUNT})', salary, re.I)
            expectation = re.search(r'expect|desired|seeking|target|requested|looking for|requirement', q)
            if band and expectation and not re.search(r'history|previous|current salary|earned', q):
                if f.type in ('text','textarea'):
                    a = standard(salary, 'Copied the advertised pay range and units.')
                elif f.type == 'number' and not any(re.search(term, q, re.I) and not re.search(term, salary, re.I)
                        for term in (r'annual|year', r'hour', r'\bUSD\b',r'\bCAD\b',r'\bEUR\b',r'\bGBP\b')):
                    midpoint = round((amount(band[1]) + amount(band[2])) / 2)
                    a = standard(str(midpoint), f'Midpoint of the advertised range {salary}.')
        elif f.file_upload or cover_field(f):
            pass
        else:
            key = memory_key(f, job['company'])
            memory = store.get(scope, 'apply_answer', key) if key else None
            if memory and (choice := _choice(f, memory['answer'])) is not None:
                a = standard(choice, 'Approved for ' + memory['question'], 'answer memory')
                a.evidence = [dict(finder_id=memory['finder_id'], question=memory['question'],
                                   approved_at=memory['approved_at'])]
            if a.value is None and f.type in ('text', 'textarea') and category in ('qualification','motivation') and re.search(
                    r'\b(why|describe|tell us|what interests|share an example|walk us through|'
                    r'how (?:do|did|would) you|what (?:draws|attracts|motivates)|summarize your experience)\b', q):
                questions.append(f)
        draft.answers[f.id] = a
    return draft.answers, questions
