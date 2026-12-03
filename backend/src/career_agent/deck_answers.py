"""Apply-profile overlay, conservative cross-job answer memory and field policies."""
import hashlib
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator

from .application_judgment import normalize, question_category
from .applications import ApplicationProfile, get_application_profile, _original
from .ats_consent import (acknowledgement_yes, accept_authorized_acknowledgement,
                         hispanic_or_latino_question, human_only)
from .ats_drafting import Answer, DECLINE_OPTIONS, LABELS, _choice, draft_evidence, draft_form, required_hispanic_disclosure
from .ats_locations import label_country, posting_country
from .deck_greenhouse import hosted_answer
from .deck_defaults import default_file
from .finder.backlog import company_key
from .finder.salary import AMOUNT, amount
from .models import StrictModel
from .profile_facts import profile_facts


class Location(StrictModel):
    city: str = ''
    state: str = ''
    country: str = ''


class StandardAnswer(StrictModel):
    match: list[str] = Field(min_length=1)
    answer: str | None
    flag: bool = False
    note: str = ''

    @field_validator('match')
    @classmethod
    def check_patterns(cls, patterns):
        for pattern in patterns:
            if not pattern.strip():
                raise ValueError('Standard answer match terms must contain text.')
            try:
                re.compile(pattern, re.I)
            except re.error:
                raise ValueError('Invalid standard answer regex. Escape literal punctuation.') from None
        return patterns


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
    workday_disclosure_consents: list[str] = Field(default_factory=list)
    # Employers the candidate has worked for; answers Workday's "previously worked here" question.
    previous_employers: list[str] = Field(default_factory=list, max_length=50)
    county: str = Field(default='', max_length=100)
    # Second-level choices (in order) when a category such as "Job Board" opens a list of specific sources.
    source_fallbacks: list[str] = Field(default_factory=list, max_length=20)
    # Used only when salary_policy is posting_range and the posting lists no pay.
    salary_floor: int | None = Field(default=None, ge=0)
    salary_estimate_low: int | None = Field(default=None, ge=0)
    salary_estimate_high: int | None = Field(default=None, ge=0)
    resume_pdf: str | None = None
    standard_answers: list[StandardAnswer] = Field(default_factory=list)

    # ApplicationProfile trims strings. Structured location is normalized after validation.
    @classmethod
    def clean(cls, value):
        return value.strip() if isinstance(value, str) else value


def private_profile(path):
    return ApplyProfile.model_validate_json(path.read_text(encoding='utf-8')) if path.is_file() else ApplyProfile()


def load_profile(store, scope, today=None):
    root = store.app_path.parent.resolve()
    path = root / 'apply-profile.json'
    defaults = ApplyProfile.model_validate_json(default_file('apply-profile.json').read_text())
    private = private_profile(path)
    supplied_defaults = defaults.model_dump(exclude_unset=True)
    supplied_defaults.update(private.model_dump(exclude_unset=True))
    patterns = {pattern for rule in private.standard_answers for pattern in rule.match}
    supplied_defaults['standard_answers'] = [
        *private.standard_answers,
        *(rule.model_copy(update={'match': remaining}) for rule in defaults.standard_answers
          if (remaining := [pattern for pattern in rule.match if pattern not in patterns])),
    ]
    cfg = ApplyProfile.model_validate(supplied_defaults)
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
    # Do not import stored/interview EEO answers. Only the private Hispanic or Latino
    # fact may be used, and only for a required question with no decline option.
    private_eeo = {}
    if value := (cfg.eeo or {}).get('hispanic_or_latino'):
        private_eeo['hispanic_or_latino'] = value
    profile.update(start_date=((today or date.today()) + timedelta(days=cfg.start_date_offset_days)).isoformat(),
                   salary_expectation=None, eeo=private_eeo)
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
    return bool(re.search(r'cover[\s_-]*letter', field.label + ' ' + field.name, re.I))


def writable_letter(field):
    return field.type in ('file', 'text', 'textarea') and cover_field(field) and not field.survey and not human_only(field)


def memory_key(field, company):
    """Stable personal facts and reusable screening answers travel between employers."""
    q = normalize(field.label).rstrip('?.: ')
    if (field.type in ('hidden', 'unsupported', 'file', 'date') or human_only(field) or field.survey
            or cover_field(field) or company.casefold() in q
            or re.search(r'\b(why|here|us at|this company|this employer|this role|this position|'
                         r'above|previous answer|when|availability|start date|available|'
                         r'sponsor|authorization)\b', q)):
        return None
    q = re.sub(r'^please\s+', '', q)
    q = re.sub(r'^tell us about (?:a|an) ', 'describe a ', q)
    canonical = LABELS.get(q) or re.sub(r'[^\w]+', ' ', q).strip()
    return hashlib.sha256(canonical.encode()).hexdigest()


def standard(value, reason, source='standard answer'):
    return Answer(value=value, reason=reason, source=source, needs_review=False)


def matching_rule(question, rules):
    return next((rule for rule in rules if any(re.search(pattern, question, re.I) for pattern in rule.match)), None)


def travel_limit(question):
    return re.fullmatch(r'are you willing and able to travel up to (\d+)\s*%', question.rstrip(' ?'))


def configured_answer(field, question, rules, *, ats=''):
    if field.file_upload or cover_field(field):
        return None
    rule = matching_rule(question, rules)
    if rule:
        value = (rule.answer or '').strip()
        if not value:
            if rule.flag or field.required:
                return Answer(source='standard answer', reason='Needs your answer: ' + (rule.note or field.label))
            return Answer(source='standard answer', reason=rule.note or 'Left blank by your profile.', needs_review=False)
        limit = travel_limit(question)
        limit_yes = (ats in ('greenhouse', 'lever', 'ashby') and field.type in ('boolean', 'single_select')
                     and limit and re.fullmatch(rf'up to {limit[1]}\s*%', normalize(value)))
        if limit_yes:
            value = 'Yes'
        if field.type in ('single_select', 'multi_select'):
            labels = [(normalize(o.label), o.value) for o in field.options if o.value]
            answer = normalize(value)
            choices = [v for label, v in labels if label == answer]
            if not choices and not limit_yes:
                choices = [v for label, v in labels if label.startswith(answer)]
            value = (choices if field.type == 'multi_select' else choices[0]) if len(choices) == 1 else None
        else:
            value = _choice(field, value)
        if value is None:
            return Answer(source='standard answer', reason='Needs your answer: no unique matching option.')
        return Answer(value=value, source='standard answer', needs_review=rule.flag,
                      reason=rule.note or 'Matched a standard answer.')
    return None


def survey_answer(field, profile, *, ats):
    if not field.required:
        return Answer(reason='Optional self-identification is left blank.', needs_review=False)
    declines = DECLINE_OPTIONS if ats == 'workday' else DECLINE_OPTIONS | {'undeclared', 'decline to state', 'not declared'}
    choices = [o.value for o in field.options if normalize(o.label).strip(' .') in declines]
    if len(choices) == 1:
        return standard(choices if field.type == 'multi_select' else choices[0], 'Required survey decline option.', 'job_answer')
    eligible = (hispanic_or_latino_question(field.label) if ats == 'workday' else required_hispanic_disclosure(field))
    if eligible and (value := (profile.get('eeo') or {}).get('hispanic_or_latino')):
        if picked := _choice(field, value):
            return standard(picked, 'Private EEO answer used because this required question has no decline option.',
                            'profile.eeo.hispanic_or_latino')
    return Answer(reason='No unique decline option.')


def posting_salary(job):
    if job.get('salary'):
        return job['salary']
    # Keep currency and period; multiple location bands need a personal choice.
    currency_first = rf'(?:USD\s*\$?|US\$|\$|CAD\s*\$?|EUR\s*|€|£)\s*{AMOUNT}\s*(?:[-–—]|to)\s*[$€£]?\s*{AMOUNT}'
    currency_last = rf'{AMOUNT}\s*(?:[-–—]|to)\s*{AMOUNT}\s+(?:USD|US\$|CAD|EUR|GBP|€|£)'
    band = rf'(?:{currency_first}|{currency_last})'
    period = r'(?:\s*(?:/|per\s+|a\s+)?(?:hour|year|annum|annually|hourly|yearly|annual)\b)?'
    lines = re.split(r'\n|(?<=[.!?])\s+', job.get('description', ''))
    pay_lines = [line for line in lines if re.search(r'\b(?:salary|compensation|base pay|hourly rate|pay range|annual pay)\b',
                                                     line, re.I) or re.fullmatch(band + period, line.strip(), re.I)]
    ranges = re.findall(band + period, '\n'.join(pay_lines), re.I)
    return ranges[0] if len(ranges) == 1 else ''


def estimated_salary(cfg):
    """Market midpoint band for entry/associate roles when a posting lists no pay. None if unset."""
    low, high, floor = cfg.salary_estimate_low, cfg.salary_estimate_high, cfg.salary_floor or 0
    if not low or not high or high < low:
        return None
    low, high = max(low, floor), max(high, floor)
    return low, high


def profile_draft(form, job, profile, files, evidence, *, use_drafted_country=True):
    country = posting_country(form)
    if not country and not form.country and all(site.strip().casefold() in ('','remote','unknown') for site in form.locations):
        country = label_country(job.get('location') or '')
    return draft_form(form, profile, files, job={**job, 'country': country}, fact_evidence=evidence,
                      use_drafted_country=use_drafted_country)


def refresh_profile_answers(form, job, answers, load_candidate):
    """Fill matching blanks and reconcile saved private disclosures with the fill policy."""
    pending = []
    for field in form.fields:
        stored = answers.get(field.id) or {}
        if stored.get('source') == 'profile.eeo.hispanic_or_latino' and not required_hispanic_disclosure(field):
            answer = (Answer(reason='This field requires a personal acknowledgement or consent on the employer form.')
                      if human_only(field) else survey_answer(field, {}, ats=form.ats))
            answers[field.id] = answer.model_dump()
        elif (field.type not in ('hidden', 'unsupported', 'file') and not field.alternative_group
              and not stored.get('value') and stored.get('source') != 'job_answer'):
            pending.append(field)
    if not pending or (candidate := load_candidate()) is None:
        return
    profile, cfg, evidence = candidate
    # An older card's selected work country can differ from a newly drafted one.
    drafted = profile_draft(form, job, profile, {}, evidence, use_drafted_country=False).answers
    for field in pending:
        answer = drafted[field.id]
        if hispanic_or_latino_question(field.label) and not human_only(field):
            answers[field.id] = survey_answer(field, profile, ats=form.ats).model_dump()
            continue
        elif travel_limit(normalize(field.label)) and not human_only(field):
            stored = answers.get(field.id) or {}
            reason = stored.get('reason') or ''
            if (re.search(r"\b(?:undecided|not (?:yet )?decided|hasn['’]t decided)\b", reason, re.I)
                    or (stored.get('source') == 'standard answer'
                        and reason != 'Needs your answer: no unique matching option.')):
                continue  # Keep a specific decision to ask the candidate on this card.
            answer = configured_answer(field, normalize(field.label), cfg.standard_answers, ats=form.ats)
            if answer and answer.value:
                answers[field.id] = answer.model_dump()
            continue
        if answer.value and (answer.source in ('profile.city', 'profile.has_restrictive_agreement')
                             or answer.source.startswith(('profile.work_authorization.', 'profile.visa_sponsorship.'))):
            answers[field.id] = answer.model_dump()


def draft_answers(store, scope, form, job, profile, files, cfg, education_facts=(), authorized=False):
    rows = profile_facts(store, scope)
    facts = draft_evidence(rows, profile)
    selected_ids = {f['id'] for f in education_facts if f['key'].startswith('education.')}
    education = [{k: row[k] for k in ('id','key','value','quote','source_kind','source_ref')}
                 for row in rows if row['id'] in selected_ids]
    draft = profile_draft(form, job, profile, files, facts)
    questions = []
    for f in form.fields:
        a = draft.answers[f.id]
        q = normalize(f.label)
        category = question_category(q)
        if f.type in ('unsupported', 'hidden'):
            continue
        if human_only(f):
            if authorized and accept_authorized_acknowledgement(f) and (value := acknowledgement_yes(f)):
                kind = accept_authorized_acknowledgement(f)
                reason = {
                    'certification': 'Application certification authorized by Accepting this card.',
                    'data_processing': 'Data-processing / terms consent authorized by Accepting this card.',
                    'privacy': 'Privacy policy acknowledgement authorized by Accepting this card.',
                }[kind]
                a = standard(value, reason, 'accept authorization')
                draft.answers[f.id] = a
            continue
        # "Are you at least 18?" is legal work eligibility, not an age self-identification survey.
        eligibility_age = re.search(r'\b(?:at least|over|older than) (?:the age of )?1[68]\b|\b1[68] years of age or older|legal working age', q)
        if (f.survey or (category == 'demographic' and not eligibility_age)
                or (form.ats != 'workday' and hispanic_or_latino_question(f.label))):
            a = survey_answer(f, profile, ats=form.ats)
        elif (configured := configured_answer(f, q, cfg.standard_answers, ats=form.ats)) is not None:
            a = configured
        elif (re.search(r'\b(?:previously|ever|before)\b', q) and
              re.search(r'\b(?:worked|employed)\b.*\b(?:here|us|this (?:company|employer)|our company|'
                        rf'{re.escape(normalize(job["company"]))})\b', q)):
            worked = company_key(job['company']) in {company_key(name) for name in cfg.previous_employers}
            a = standard(_choice(f, 'Yes' if worked else 'No'), 'Previous employers listed in profile.',
                         'profile.previous_employers')
        elif form.ats == 'greenhouse' and (f.raw_type == 'phone_country' or f.section == 'Education'):
            a = hosted_answer(f, profile, education)
        elif category == 'salary':
            a = Answer(reason=cfg.fallback_salary_text or 'Confirm a salary expectation for this question.')
            salary = posting_salary(job)
            band = re.search(rf'({AMOUNT})\s*(?:[-–—]|to)\s*[$€£]?\s*({AMOUNT})', salary, re.I)
            expectation = re.search(r'expect|desired|seeking|target|requested|looking for|requirement|hop(?:ing|e) for', q)
            estimated = False
            if (not band and expectation and f.required and
                    (f.type == 'number' or re.search(r'\b(?:number|numeric|amount|figure|range)\b', q)) and
                    not re.search(r'history|previous|current salary|earned', q)):
                if estimate := estimated_salary(cfg):
                    low, high = estimate
                    salary = f'${low:,}–${high:,}'
                    band = re.search(rf'({AMOUNT})\s*(?:[-–—]|to)\s*[$€£]?\s*({AMOUNT})', salary)
                    estimated = True
            if band and expectation and not re.search(r'history|previous|current salary|earned', q):
                reason = ('Used your saved fallback salary range because the posting listed no pay range.'
                          if estimated else 'Used the advertised pay range: ' + salary)
                if f.type in ('text','textarea'):
                    value = salary
                    if re.fullmatch(rf'(?:USD\s*\$?|US\$)\s*{re.escape(band[0])}\s*(?:/|per\s+)?'
                                    r'(?:year|annum|annual(?:ly)?)?', salary.strip(), re.I):
                        value = '–'.join('$' + format(amount(v), ',.2f').rstrip('0').rstrip('.') for v in band.groups())
                    a = standard(value, reason)
                elif f.type == 'number':
                    units = 'USD per year' if estimated else salary
                    if not any(re.search(term, q, re.I) and not re.search(term, units, re.I)
                               for term in (r'annual|year', r'hour', r'\bUSD\b', r'\bCAD\b', r'\bEUR\b', r'\bGBP\b')):
                        midpoint = round((amount(band[1]) + amount(band[2])) / 2)
                        if cfg.salary_floor and midpoint < cfg.salary_floor and not re.search(r'hour|CAD|EUR|GBP', units, re.I):
                            a = Answer(reason='The advertised midpoint is below your saved salary floor.')
                        else:
                            origin = 'estimated' if estimated else 'advertised'
                            a = standard(str(midpoint), f'Midpoint of the {origin} range {salary}.')
                if estimated and a.value:
                    a = a.model_copy(update={'needs_review': True})
        elif f.file_upload or cover_field(f):
            pass
        else:
            key = memory_key(f, job['company'])
            memory = store.get(scope, 'apply_answer', key) if key else None
            if memory and (choice := _choice(f, memory['answer'])) is not None:
                a = standard(choice, 'Approved for ' + memory['question'], 'answer memory')
                a.evidence = [dict(finder_id=memory['finder_id'], question=memory['question'],
                                   approved_at=memory['approved_at'])]
            if a.value is None and f.type in ('text', 'textarea') and (category == 'motivation' or re.search(
                    r'\b(?:anything else|additional (?:information|comments)|why (?:this|our|us))\b', q)
                    or category == 'qualification' and re.search(
                    r'\b(why|describe|tell us|what interests|share an example|walk us through|'
                    r'how (?:do|did|would) you|what (?:draws|attracts|motivates)|summarize your experience)\b', q)):
                questions.append(f)
        draft.answers[f.id] = a
    return draft.answers, questions
