"""Apply-profile overlay, conservative cross-job answer memory and field policies."""
import hashlib
import html
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Literal

from pydantic import Field, PrivateAttr, ValidationError, field_validator

from .application_judgment import normalize, question_category
from .applications import ApplicationProfile, get_application_profile, _original, _write
from .ats_consent import (acknowledgement_yes, accept_authorized_acknowledgement,
                         hispanic_or_latino_question, human_only)
from .ats_drafting import (Answer, DECLINE_OPTIONS, LABELS, US, _choice, _country_answer, _eligibility_scope, _profile_choice,
                           draft_evidence, draft_form, required_hispanic_disclosure, sponsorship_scope)
from .ats_locations import label_country, posting_country, work_site_label
from .ats_schema import ApplicationForm
from .deck_greenhouse import hosted_answer
from .deck_defaults import default_file
from .finder.salary import AMOUNT, amount
from .models import StrictModel
from .posting_guard import clean_posting
from .profile_facts import profile_facts
from .profile_projection import country_name, usable

CONTRACTUAL_OBLIGATIONS = 'contractual-obligations-interfere-with-joining'
EXPORT_ELIGIBILITY = 'deemed-export-license-eligibility'
EXPORT_QUESTION = re.compile(
    r'(?:based on the (?:below|following) information,? )?'
    r'(?:(?:would|do|can) you meet the (?:eligibility )?requirements for|are you eligible for) '
    r'a deemed export licen[cs]e(?: (?:in order )?to access ear\s*-?\s*controlled technology)?')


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
    _private_rule_count: int | None = PrivateAttr(default=None)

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
    cfg._private_rule_count = len(private.standard_answers)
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


def question_context(field):
    return normalize(html.unescape(re.sub(r'<[^>]*>', ' ', field.description)))


def screening_key(field, company):
    """Only merge variants whose answer has the same meaning across forms."""
    q = normalize(field.label).rstrip('?.: ')
    if field.type not in ('boolean', 'single_select', 'multi_select') or field.survey:
        return None
    employer = normalize(company)
    description = question_context(field)
    us = r'(?:the united states(?: of america)?|(?:the )?u\.?s\.?a?\.?)'
    if limit := travel_limit(q):
        key = f'travel:{limit["kind"]}:{int(limit["limit"])}'
    elif re.fullmatch(r'(?:can|will) you (?:be able to )?provide (?:verification|proof|documentation) '
                      r'of (?:both )?your identity and (?:your )?(?:authorization to work|work authorization) '
                      rf'in {us}(?:,? (?:as required by law|to the extent required by law))?', q):
        key = 'verify-identity-and-work-authorization:us'
    elif EXPORT_QUESTION.fullmatch(q):
        if q.startswith('based on ') and not description:
            return None
        key = EXPORT_ELIGIBILITY
    elif (m := re.fullmatch(
            r'do you (?:currently )?have any contractual obligations'
            r'(?:, agreements, relationships,? or commitments to another person or entity)? '
            r'that (?:would|could) (?:impact, impede or interfere with|'
            r'interfere with|affect|prevent) your ability to (?:join|work for) (.+)', q
    )) and employer:
        target = m[1]
        if target in ('any employer', 'an employer', 'a new employer'):
            key = CONTRACTUAL_OBLIGATIONS
        elif target == employer or target in ('us', 'our company', 'this employer'):
            key = CONTRACTUAL_OBLIGATIONS + ':' + employer
        else:
            return None
    elif employer and previous_employment_question(field, q, employer):
        key = 'previous-employment:' + employer
    elif employer and re.fullmatch(
            r'(?:please )?confirm (?:your understanding|that you understand) (?:that )?'
            r'this (?:role|position) requires cjis clearance'
            r'(?: \(https://www\.fbi\.gov/services/cjis\) across all 50 states for the entire time you are '
            r'employed in this role\. your selection for this role and continued employment with '
            rf'{re.escape(normalize(company))} is contingent upon maintaining this clearance)?', q
    ):
        key = 'cjis-requirement:' + employer + ':' + q
    else:
        return None
    # The matched wording is a screening fact or acknowledgement. Other text on
    # the control can still add consent or otherwise change the answer's meaning.
    duplicate_text = {attr: '' for attr in ('name', 'id') if normalize(getattr(field, attr)) == normalize(field.label)}
    if not human_only(field.model_copy(update={'label': '', **duplicate_text})):
        return key + ('\n' + description if description else '')
    return None


def previous_employment_question(field, question, employer):
    if field.name.removeprefix('formField-') == 'candidateIsPreviousWorker':
        return True
    phrasing = re.fullmatch(
        r'(?:have you (?:ever )?(?:previously )?(?:been (?:previously )?employed|worked)|'
        r'(?:are|were) you an? (?:former|previous) (?:employee|worker))'
        r'(?: (?:by|at|for|of) (.+?)(?: as an employee)?| (here))?',
        question.removesuffix(' before'))
    if not phrasing:
        return False
    target = phrasing[1] or phrasing[2] or 'here'
    return target == employer or target in (
        'us', 'here', 'our company', 'this employer', 'this company')


def answer_key(text):
    return hashlib.sha256(text.encode()).hexdigest()


def label_key(q):
    q = re.sub(r'^please\s+', '', q)
    q = re.sub(r'^tell us about (?:a|an) ', 'describe a ', q)
    return answer_key(LABELS.get(q) or re.sub(r'[^\w]+', ' ', q).strip())


def eligibility_key(field, company, country):
    if (field.type not in ('boolean', 'single_select', 'text', 'textarea') or field.survey
            or field.file_upload or question_context(field) or human_only(field)):
        return None
    q = normalize(field.label).rstrip('?.: ')
    if sponsorship := sponsorship_scope(q, normalize(company), country):
        when, region, explain_yes = sponsorship
        if explain_yes and field.type not in ('text', 'textarea'):
            return None
        resolved = label_country(region)
        region = resolved if resolved.casefold() == country_name(region).casefold() else ''
        return f'visa_sponsorship:{region}:{when}' if region else None
    if scope := _eligibility_scope(q, normalize(company), posting_country=country):
        fact, named = scope
        if fact == 'work_authorization' and q.endswith(' now and in the future'):
            return None
        region = label_country(named) if named else country
        if region and (not named or region.casefold() == country_name(named).casefold()):
            return f'{fact}:{region}' + (':both' if fact == 'visa_sponsorship' else '')
    return None


def memory_key(field, company, requisition='', *, country='', reuse_eligibility=True):
    q = normalize(field.label).rstrip('?.: ')
    if (field.type in ('hidden', 'unsupported', 'file', 'date') or field.survey
            or field.file_upload or cover_field(field) or not q or question_category(q) == 'demographic'):
        return None
    if key := screening_key(field, company):
        return answer_key(key)
    if reuse_eligibility and (key := eligibility_key(field, company, country)):
        return answer_key(key)
    if human_only(field):
        return None
    if (company and re.search(rf'\b{re.escape(normalize(company))}\b', q)
            or question_context(field)
            or question_category(q) in ('legal', 'motivation', 'salary') or motivation_question(field, company)
            or re.search(r'\b(why|here|us at|(?:this|our) (?:company|employer|organi[sz]ation)|this role|this position|'
                         r'above|previous answer|where the job is located|when|availability|start date|available|'
                         r'requirements?|(?:former|prior|previous) (?:employee|worker|employment)|'
                         r'(?:ever|previously) (?:been |been previously )?(?:employed|worked))\b', q)
            or re.search(r'\b(?:worked|employed)\b.*\b(?:us|our|before)\b', q)):
        if not requisition:
            return None
        q = f'{normalize(company)}\n{requisition}\n{q}\n{question_context(field)}'
    return label_key(q)


def standard(value, reason, source='standard answer'):
    return Answer(value=value, reason=reason, source=source, needs_review=False)


def matching_rule(question, rules):
    return next((rule for rule in rules if any(re.search(pattern, question, re.I) for pattern in rule.match)), None)


def travel_limit(question):
    return re.fullmatch(r'are you (?P<kind>willing and able|willing|able) to travel up to '
                        r'(?P<limit>\d+)\s*(?:%|percent)', question.rstrip(' ?'))


def configured_answer(field, question, rules, *, ats=''):
    if field.file_upload or cover_field(field):
        return None
    source_question = re.sub(r'^(?:where|how) did you (?:first )?hear about\b', 'how did you hear about', question)
    rule = matching_rule(question, rules) or matching_rule(source_question, rules)
    if rule:
        value = (rule.answer or '').strip()
        if not value:
            if rule.flag or field.required:
                return Answer(source='standard answer', reason='Needs your answer: ' + (rule.note or field.label))
            return Answer(source='standard answer', reason=rule.note or 'Left blank by your profile.', needs_review=False)
        limit = travel_limit(question)
        limit_yes = (ats in ('greenhouse', 'lever', 'ashby') and field.type in ('boolean', 'single_select')
                     and limit and limit['kind'] != 'able' and not field.description
                     and re.fullmatch(rf'up to {limit["limit"]}\s*%', normalize(value)))
        if limit_yes:
            value = 'Yes'
        if field.type in ('single_select', 'multi_select'):
            labels = [(normalize(o.label), o.value) for o in field.options if o.value]
            answer = normalize(value)
            choices = [v for label, v in labels if label == answer]
            if not choices and not limit_yes:
                choices = [v for label, v in labels if label.startswith(answer)]
            if not choices and answer == 'job board' and source_question.startswith('how did you hear about '):
                choices = [v for label, v in labels if re.match(
                    r'^(?:other job boards?\b|job posting on .+\bother job boards?\b|career platform \()', label)]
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


def eligibility_country(form, job):
    country = posting_country(form)
    if country or form.country:
        return country
    location = job.get('location') or ''
    sites = re.split(r'[;/|]', location)
    # A label can contain several sites, including a known foreign site alongside
    # an unreadable one. Keep that evidence when considering the Finder fallback.
    components = [part.strip() for site in [*form.locations, *sites]
                  for part in re.split(r'[,;/|\n]|\s+(?:or|and|&)\s+', site, flags=re.I)]
    known = {label_country(part) for part in [*form.locations, *sites, *components]} - {''}
    broad_regions = {'africa', 'asia', 'apac', 'emea', 'europe', 'global', 'latam', 'north america', 'worldwide'}
    if known - {'United States'} or any(work_site_label(part).casefold() in broad_regions for part in components):
        return ''
    if any(re.fullmatch(rf'\s*(?:remote[\s,:-]*(?:in )?)?(?:the )?{US}(?:[\s:-]+remote|\s*\(remote\))?\s*', part, re.I)
           for part in re.split(r'[,;/|]', location)):
        return 'United States'
    if all(site.strip().casefold() in ('', 'remote', 'unknown') for site in form.locations):
        return label_country(location)
    return country


def profile_draft(form, job, profile, files, evidence, *, use_drafted_country=True):
    return draft_form(form, profile, files, job={**job, 'country': eligibility_country(form, job)}, fact_evidence=evidence,
                      use_drafted_country=use_drafted_country)


def requisition_key(job):
    return job.get('employer_url') or job.get('url') or ''


def answer_memory(store, scope):
    memories = {row['id']: row for row in store.all(scope, 'apply_answer')}
    legacy = {}
    for row in memories.values():
        if normalize(row['answer']) not in ('yes', 'no') or not row.get('finder_id'):
            continue
        card = store.get(scope, 'apply_card', f"finder-{row['finder_id']}")
        if not card or not card.get('form'):
            continue
        job = card['job']
        try:
            form = ApplicationForm.model_validate(card['form'])
        except ValidationError:
            continue
        # Old records have no country or description. Use the original form
        # and old key to prove the saved answer actually belongs to this control.
        for field in form.fields:
            if field.label != row['question'] or row['id'] != memory_key(
                    field, job['company'], requisition_key(job), reuse_eligibility=False):
                continue
            if key := eligibility_key(field, job['company'], eligibility_country(form, job)):
                legacy.setdefault(answer_key(key), []).append(row)
    for key, rows in legacy.items():
        if key not in memories and len({normalize(row['answer']) for row in rows}) == 1:
            memories[key] = max(rows, key=lambda row: row['approved_at'])
    return memories


def eligibility_profile_value(profile, key):
    fact, region, *timing = key.split(':')
    if answer := _country_answer(profile or {}, fact, region):
        if not timing or timing[0] == 'both' or answer[1] == 'No':
            return answer[1]
    return None


def remember_answer(db, scope, field, job, value, *, finder_id, stamp, country='', profile=None):
    company = job['company']
    labels = {option.value: option.label for option in field.options}
    selected = value if isinstance(value, list) else [value]
    text = '\n'.join(labels.get(choice, choice) for choice in selected)
    legal_key = eligibility_key(field, company, country)
    if legal_key and legal_key.endswith(':limited'):
        legal_key = None
    binary = None
    if legal_key:
        binary = next((choice for choice in ('Yes', 'No')
                       if normalize(text) == choice.lower() or eligibility_choice(field, legal_key, choice) == value), None)
    key = memory_key(field, company, requisition_key(job), country=country, reuse_eligibility=bool(binary))
    if not key:
        return
    memory = dict(question=field.label, answer=binary or text, finder_id=finder_id, approved_at=stamp)
    if binary and (profile_value := eligibility_profile_value(profile, legal_key)):
        memory['profile_answer_at_approval'] = profile_value
    _write(db, scope, 'apply_answer', key, memory, stamp)


def remembered_choice(field, text):
    if field.type not in ('single_select', 'multi_select'):
        return _choice(field, text)
    selections = []
    for label in text.splitlines():
        choices = [o.value for o in field.options if o.value and normalize(o.label) == normalize(label)]
        if len(choices) != 1:
            return None
        selections.extend(choices)
    if field.type == 'multi_select':
        return selections
    return selections[0] if len(selections) == 1 else None


def eligibility_choice(field, key, text):
    fact, region, *timing = key.split(':')
    if timing and timing[0] != 'both':
        return remembered_choice(field, text)
    return _profile_choice(field, text, f'profile.{fact}.{region}', {}, {})


def resolve_screening_answer(field, job, memories, *, ats, cfg=None, country='', profile=None):
    """Resolve a saved screening answer or a proposal identically on old and new cards."""
    company = job['company']
    key = screening_key(field, company)
    q = normalize(field.label).rstrip('?.: ')
    if not key and human_only(field):
        return None
    explicit_rules = cfg.standard_answers[:cfg._private_rule_count] if cfg else ()
    explicit = configured_answer(field, q, explicit_rules, ats=ats)
    if explicit and (explicit.value or explicit.reason != 'Needs your answer: no unique matching option.'):
        return explicit
    legal_key = eligibility_key(field, company, country)
    memory = memories.get(answer_key(legal_key)) if legal_key else None
    sponsorship = legal_key and legal_key.startswith('visa_sponsorship:')
    if sponsorship:
        timing = legal_key.rsplit(':', 1)[1]
        prefix = legal_key.rsplit(':', 1)[0] + ':'
        periods = {when: row for when in ('now', 'future')
                   if (row := memories.get(answer_key(prefix + when)))}
        combined = memories.get(answer_key(prefix + 'both'))
        newer = {when: row for when, row in periods.items()
                 if not combined or row['approved_at'] >= combined['approved_at']}
        # A combined No covers both periods. A combined Yes does not say which period.
        if timing != 'both' and combined and normalize(combined['answer']) == 'no' and (timing != 'limited' or not newer):
            memory = newer.get(timing, combined)
        elif timing == 'both' and any(normalize(row['answer']) == 'yes' for row in newer.values()):
            if not combined or normalize(combined['answer']) != 'yes':
                return Answer(source='answer memory', reason='Confirm the combined answer. Your saved answers cover separate time periods.')
        if newer and all(normalize(row['answer']) == 'no' for row in newer.values()):
            # The candidate reuses a consistent US No across employers and timeframes.
            if (prefix == 'visa_sponsorship:United States:' and not combined) or len(newer) == 2:
                memory = newer.get(timing) or max(newer.values(), key=lambda row: row['approved_at'])
        if not memory and (combined or newer):
            return Answer(source='answer memory', reason='Confirm which time period your sponsorship answer covers.')
    if memory and normalize(memory['answer']) in ('yes', 'no'):
        yes_no = 'Yes' if normalize(memory['answer']) == 'yes' else 'No'
        scope = sponsorship_scope(q, normalize(company), country) if sponsorship else None
        if scope and scope[2] and yes_no == 'Yes':
            return Answer(source='answer memory', reason='Your saved answer is Yes. This question also asks you to explain.')
        if (value := eligibility_choice(field, legal_key, yes_no)) is not None:
            answer = saved_screening_answer(memory, value)
            profile_value = eligibility_profile_value(profile, legal_key)
            if profile_value and profile_value != yes_no and profile_value != memory.get('profile_answer_at_approval'):
                return answer.model_copy(update={
                    'source': 'eligibility proposal', 'needs_review': True,
                    'reason': 'Your saved answer differs from your current profile. Confirm which answer applies.',
                })
            return answer
        return Answer(source='answer memory', reason='Saved answer does not uniquely match an offered option.')
    memory = memories.get(memory_key(field, company, requisition_key(job), reuse_eligibility=False))
    if not memory and key:
        if key == CONTRACTUAL_OBLIGATIONS + ':' + normalize(company):
            general = memories.get(answer_key(CONTRACTUAL_OBLIGATIONS))
            if general and normalize(general['answer']) == 'no':
                memory = general
        elif key.startswith('travel:') and '\n' not in key:
            memory = memories.get(label_key(q))
            if not memory and (limit := travel_limit(q)) and limit['kind'] != 'willing and able':
                combined = memories.get(answer_key(f'travel:willing and able:{int(limit["limit"])}'))
                if combined and normalize(combined['answer']) == 'yes':
                    memory = combined
        elif key == EXPORT_ELIGIBILITY and not field.description and not q.startswith('based on '):
            memory = memories.get(label_key(q))
    if memory and (value := remembered_choice(field, memory['answer'])):
        return saved_screening_answer(memory, value)
    configured = explicit or (configured_answer(field, q, cfg.standard_answers, ats=ats) if cfg else None)
    requires_review = EXPORT_QUESTION.fullmatch(q) or (key and key.startswith(
        ('cjis-requirement:', 'verify-identity-')))
    if configured and configured.value and requires_review and configured.value == remembered_choice(field, 'Yes'):
        return Answer(value=configured.value, reason='Your preference is to propose Yes for requirement questions.',
                      source='requirement proposal', needs_review=True)
    if configured is not None:
        return configured
    if key and key.startswith('previous-employment:') and cfg:
        if normalize(company) in {normalize(name) for name in cfg.previous_employers}:
            return standard(remembered_choice(field, 'Yes'), 'Previous employer listed in profile.',
                            'profile.previous_employers')
    requirement = requires_review or re.fullmatch(
        r'(?:(?:do|can|could|will|would) you (?:be able to )?(?:meet|satisfy|fulfill) '
        r'(?:all )?(?:the )?(?:[a-z-]+ ){0,4}requirements?(?: for (?:this|the) (?:role|job|position))?'
        r'|(?:do you understand|(?:please )?confirm (?:your understanding|that you understand)) '
        r'(?:that )?(?:this|the) (?:role|job|position) requires [^?.:]{1,150})', q)
    if (requirement and not field.survey and field.type in ('boolean', 'single_select', 'text', 'textarea')
            and (value := remembered_choice(field, 'Yes'))):
        return Answer(value=value, reason='Your preference is to propose Yes for requirement questions.',
                      source='requirement proposal', needs_review=True)
    return None


def saved_screening_answer(memory, value):
    answer = standard(value, 'Approved for ' + memory['question'], 'answer memory')
    answer.evidence = [dict(finder_id=memory['finder_id'], question=memory['question'],
                            approved_at=memory['approved_at'])]
    return answer


def motivation_question(field, company):
    if (field.type not in ('text', 'textarea') or field.file_upload or field.survey or field.alternative_group
            or cover_field(field) or human_only(field)):
        return False
    q = normalize(field.label).rstrip('?.: ')
    name = normalize(company)
    if name and re.match(rf'why {re.escape(name)}(?:$|[?,])', q):
        return True
    if name and q == f'why {name.split()[0]}':
        return True
    return bool(re.match(
        r'why (?:us|(?:this|our) (?:company|role|position|opportunity))(?:$|[?,])'
        r'|why (?:are you interested in|do you want to (?:join|work|apply)|does this role interest you)\b'
        r'|why (?:are you excited about|do you want to be (?:a )?part of)\b'
        r'|what (?:excites|interests|attracts) you\b|what made you want to (?:apply|join|work)\b'
        r'|which .+ value resonates\b', q))


def deck_evidence(rows, profile):
    evidence = draft_evidence(rows, profile)
    evidence['experience'] = [row for row in rows if usable(row) and row['key'].startswith('experience.')
                              and '.bullet.' in row['key'] and isinstance(row['value'], str)]
    return evidence


def motivation_proposal(field, job, evidence):
    description, flagged = clean_posting(job.get('description') or '')
    question, prompt_flagged = clean_posting(field.label)
    if flagged or prompt_flagged or job.get('posting_flag') or not job.get('title'):
        return None
    posting = normalize(job['title'] + ' ' + description)
    focus = ''
    if 'customer success' in posting or 'customer experiences' in posting:
        focus = 'help customers get more out of the tools they use'
    elif re.search(r'\bdeploy\w* ai agents\b', posting):
        focus = 'deploy AI agents in real customer environments'
    values_prompt = bool(re.match(r'which .+ value resonates\b', normalize(question)))
    fin_value = (normalize(job['company']) in ('intercom', 'fin') and
                 normalize(question).startswith('which fin value resonates'))
    if values_prompt and not fin_value:
        return None
    terms = set(re.findall(r'[a-z]{5,}', normalize(job['title'] + ' ' + description[:3500])))
    examples = []
    for fact in evidence.get('experience', []):
        sentence = re.split(r'(?<=[.!?])\s+', fact['value'].strip(), maxsplit=1)[0]
        if len(sentence) > 240 or not re.match(r'(?:Led|Built|Implemented|Managed|Developed|Coordinated|Designed)\b', sentence):
            continue
        relevance = len(terms.intersection(re.findall(r'[a-z]{5,}', normalize(sentence))))
        if relevance:
            examples.append((relevance, sentence, fact))
    if not examples:
        return None
    _, sentence, fact = max(examples, key=lambda example: example[0])
    citations = [{k: fact[k] for k in ('id', 'quote', 'source_kind', 'source_ref')}]
    if fin_value:
        opening = 'Customer Obsessed resonates with me because I enjoy helping people get from rollout to using a new tool in their day-to-day work.'
        citations.append(dict(source_kind='employer', source_ref='Fin Careers', source_url='https://fin.ai/careers',
                              quote='Customer Obsessed'))
    else:
        opening = f'I’m interested in the {job["title"]} role at {job["company"]}'
        opening += f' because I’d like to {focus}.' if focus else '.'
    example = 'I ' + sentence[0].lower() + sentence[1:].rstrip('.') + '.'
    return Answer(value=f'{opening} {example}', source='experience draft',
                  reason='Draft based on the posting and a documented example from your background.',
                  evidence=citations)


def blank_website(field, cfg):
    return (cfg and 'website' in cfg.model_fields_set and not cfg.website and not field.required
            and LABELS.get(normalize(field.label).rstrip('?.: ')) == 'website')


def review_question_ids(fields, answers, letter_field_ids=()):
    filled_groups = {f['alternative_group'] for f in fields
                     if f.get('alternative_group') and (answers.get(f['id']) or {}).get('value')}
    questions = []
    for field in fields:
        key = field['id']
        if field['type'] == 'hidden' or field.get('alternative_group') in filled_groups:
            continue
        answer = answers.get(key) or {}
        if not answer.get('value') and (field['required'] or answer.get('needs_review')):
            questions.append(key)
        elif answer.get('needs_review') and key not in letter_field_ids:
            questions.append(key)
    return questions


def refresh_profile_answers(form, job, answers, load_candidate, *, memories=None):
    """Fill matching blanks and reconcile saved private disclosures with the fill policy."""
    memories = memories or {}
    candidate = load_candidate()
    profile, cfg, evidence = candidate or ({}, None, {})
    country = eligibility_country(form, job)
    pending = []
    for field in form.fields:
        stored = answers.get(field.id) or {}
        if stored.get('source') == 'job_answer':
            continue
        if stored.get('source') == 'profile.eeo.hispanic_or_latino' and not required_hispanic_disclosure(field):
            answer = (Answer(reason='This field requires a personal acknowledgement or consent on the employer form.')
                      if human_only(field) else survey_answer(field, {}, ats=form.ats))
            answers[field.id] = answer.model_dump()
        elif field.type not in ('hidden', 'unsupported', 'file') and not field.alternative_group:
            screen = screening_key(field, job['company'])
            if stored.get('value') and not screen and human_only(field):
                answers[field.id] = Answer(
                    reason='This field requires a personal acknowledgement or consent on the employer form.').model_dump()
                continue
            source = stored.get('source', '')
            refresh_fact = (source.startswith(('profile.work_authorization.', 'profile.visa_sponsorship.')) or
                            source in ('confirmed_equivalent', 'profile.start_date') or
                            source == 'answer memory' and _eligibility_scope(normalize(field.label), job['company']))
            is_eligibility = eligibility_key(field, job['company'], country)
            if (stored.get('value') and not stored.get('needs_review')
                    and stored.get('source') not in ('answer memory', 'standard answer')
                    and not (is_eligibility or refresh_fact or screen)):
                continue
            if hispanic_or_latino_question(field.label) and not human_only(field) and candidate:
                answers[field.id] = survey_answer(field, profile, ats=form.ats).model_dump()
                continue
            answer = resolve_screening_answer(field, job, memories, ats=form.ats, cfg=cfg, country=country, profile=profile)
            if answer and (answer.source in ('answer memory', 'standard answer', 'eligibility proposal')
                           or answer.value and not stored.get('value')):
                answers[field.id] = answer.model_dump()
            elif (is_eligibility or refresh_fact) and (candidate or source == 'answer memory'):
                answers[field.id] = Answer().model_dump()
                pending.append(field)
            elif not stored.get('value') and blank_website(field, cfg):
                answers[field.id] = standard(None, 'No website in your profile.', 'profile.website').model_dump()
            elif (stored.get('source') in ('letter template', 'experience draft') and not cover_field(field)
                  or not stored.get('value') and motivation_question(field, job['company'])):
                proposal = motivation_proposal(field, job, evidence) if motivation_question(field, job['company']) else None
                answers[field.id] = (proposal or Answer()).model_dump()
            elif not stored.get('value'):
                pending.append(field)
    if not pending or not candidate:
        return
    # An older card's selected work country can differ from a newly drafted one.
    drafted = profile_draft(form, job, profile, {}, evidence, use_drafted_country=False).answers
    for field in pending:
        answer = drafted[field.id]
        if answer.value and (answer.source.startswith('profile.') or answer.source in ('saved_answer', 'confirmed_equivalent')):
            answers[field.id] = answer.model_dump()


def draft_answers(store, scope, form, job, profile, files, cfg, education_facts=(), authorized=False):
    rows = profile_facts(store, scope)
    facts = deck_evidence(rows, profile)
    selected_ids = {f['id'] for f in education_facts if f['key'].startswith('education.')}
    education = [{k: row[k] for k in ('id','key','value','quote','source_kind','source_ref')}
                 for row in rows if row['id'] in selected_ids]
    draft = profile_draft(form, job, profile, files, facts)
    country = eligibility_country(form, job)
    memories = answer_memory(store, scope)
    questions = []
    for f in form.fields:
        a = draft.answers[f.id]
        q = normalize(f.label)
        category = question_category(q)
        if f.type in ('unsupported', 'hidden'):
            continue
        if human_only(f) and not screening_key(f, job['company']):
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
        elif (resolved := resolve_screening_answer(f, job, memories, ats=form.ats, cfg=cfg, country=country,
                                                   profile=profile)) is not None:
            a = resolved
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
        elif a.value is None and blank_website(f, cfg):
            a = standard(None, 'No website in your profile.', 'profile.website')
        elif a.value is None and motivation_question(f, job['company']):
            questions.append(f)
            a = motivation_proposal(f, job, facts) or a
        draft.answers[f.id] = a
    return draft.answers, questions
