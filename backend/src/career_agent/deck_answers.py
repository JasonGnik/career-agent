"""Apply-profile overlay, conservative cross-job answer memory and field policies."""
import hashlib
import html
from dataclasses import astuple
from functools import cache
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, PrivateAttr, ValidationError, field_validator

from .answer_facts import FACT_PREFIX, company_context, fact_key, fact_value, local_fact_key, semantic_question
from .interview_resume import experience_years, history
from .interview_schema import FIELDS as INTERVIEW_FIELDS
from .application_judgment import eligibility_question, normalize, question_category
from .applications import ApplicationProfile, _original, _write
from .ats_consent import (acknowledgement_yes, accept_authorized_acknowledgement,
                         hispanic_or_latino_question, human_only, policy_read_confirmation, pronouns_decline_text)
from .ats_drafting import (Answer, DECLINE_OPTIONS, FORM_SOURCE, LABELS, US, _choice, _country_answer, _eligibility_scope, _profile_choice,
                           WORK_COUNTRY_QUESTIONS, _refers_to_selection, _salary, draft_evidence, draft_form, memory_question,
                           outside_applicant_section, profile_label, required_hispanic_disclosure, sponsorship_scope)
from .ats_locations import label_country, posting_country, work_site_label
from .ats_education import ashby_education_part, education_list
from .ats_schema import ApplicationForm
from .candidate_memory import candidate_answer, private_evidence
from .confirmed_memory import RESIDENCE_COMPONENTS, question_family
from .config import answer_provider, settings as provider_settings
from .deck_greenhouse import hosted_answer
from .deck_choices import CHOICE_PROPOSAL, automatic_salary
from .deck_age import AGE_SOURCE, BIRTH_KEY, age_answer, age_requirement
from .deck_defaults import default_file
from .deck_profile_answers import (PROJECT_OUTCOME_QUESTION, ashby_education_answer, education_answer, experience_proposal,
                                   experience_range_proposal,
                                   reconcile_ashby_education, resume_screening_proposal, search_preference_answer,
                                   start_date_answer)
from .deck_screening import residence_answer, screening_answer
from .deck_writing import prohibits_writing
from .employment_history import previous_employer_answer
from .finder.salary import AMOUNT, amount, fixed_base_salary, normalize_pay_ranges
from .form_questions import field_key
from .intake_claims import (QUALIFICATION_PREFIX, LINKEDIN_KEY, OFFICE_KEY, intake_key, linkedin_question,
                            office_preference, previous_interview, shared_key, valid_value)
from .memory_maintenance import maintained_answers, maintained_evidence
from .models import StrictModel
from .posting_guard import clean_posting
from .profile_facts import _replace, profile_facts, response_origin
from .profile_projection import CONTACT_FIELDS, country_name, project_application, usable

CONTACT_SOURCES = {'profile.' + key for key in CONTACT_FIELDS | RESIDENCE_COMPONENTS.keys() | {'full_name', 'home_address'}}
CONFIRMED_MEMORY_VERSION = 6
CONTRACTUAL_OBLIGATIONS = 'contractual-obligations-interfere-with-joining'
EXPORT_ELIGIBILITY = 'deemed-export-license-eligibility'
FULL_TIME_DEGREE_ENROLLMENT = 'current-full-time-degree-enrollment'
EXPORT_QUESTION = re.compile(
    r'(?:based on the (?:below|following) information,? )?'
    r'(?:(?:would|do|can) you meet the (?:eligibility )?requirements for|are you eligible for) '
    r'a deemed export licen[cs]e(?: (?:in order )?to access ear\s*-?\s*controlled technology)?')
SHORT_OTHER_FOLLOW_UP = re.compile(r'if other,? please specify(?: below)?[.:]?')
EXPORT_CONTROL_LABEL = re.compile(r'^(us export control laws \d{4}): (.+)')
EXPORT_ADDITIONAL_STATUS = 'do you hold an additional citizenship, nationality, or permanent residency'
US_ANY_EMPLOYER = 'I am authorized to work in the United States for any employer'
UNRESTRICTED_US = re.compile(
    rf'are you (?:currently |legally )*authori[sz]ed to work (?:without restriction |for any employer )?in (?:the )?{US}'
    r'(?:(?:,? for any employer,?)? without (?:any )?restrictions?| on a full[- ]time basis(?: without restriction)?'
    r'(?: and without visa sponsorship of any kind)?| on a full[- ]time basis for any employer without restriction)?')
US_CITIZEN_QUESTION = re.compile(rf'are you (?:currently )?a (?:citizen of (?:the )?{US}|{US} citizen)')
US_CITIZEN_LABEL = re.compile(r'\b(?:u\.?s\.?|united states) citizen\b')
VISA_DETAILS_FOLLOW_UP = 'please provide visa status and expiration if applicable'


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
    date_of_birth: str | None = None
    use_example_answers: bool = Field(default=False, strict=True)
    location: Location | str | None = None
    linkedin_url: str | None = None
    github_url: str | None = None
    website: str | None = None
    work_authorized_us: bool | None = Field(default=None, strict=True)
    project_management_certified: bool | None = Field(default=None, strict=True)
    needs_sponsorship: bool | None = Field(default=None, strict=True)
    start_date_offset_days: int = Field(default=14, ge=0, le=730)
    salary_policy: Literal['posting_range'] = 'posting_range'
    fallback_salary_text: str = ''
    eeo_policy: Literal['decline'] = 'decline'
    confirm_policy_reading: bool = Field(default=True, strict=True)
    workday_disclosure_consents: list[str] = Field(default_factory=list)
    # Employers the candidate has worked for; answers Workday's "previously worked here" question.
    previous_employers: list[str] = Field(default_factory=list, max_length=50)
    county: str = Field(default='', max_length=100)
    # Second-level choices (in order) when a category such as "Job Board" opens a list of specific sources.
    source_fallbacks: list[str] = Field(default_factory=list, max_length=20)
    salary_floor: int | None = Field(default=None, ge=0)
    # Used when the posting lists no pay.
    salary_estimate_low: int | None = Field(default=None, ge=0)
    salary_estimate_high: int | None = Field(default=None, ge=0)
    resume_pdf: str | None = None
    standard_answers: list[StandardAnswer] = Field(default_factory=list)
    _private_rule_count: int | None = PrivateAttr(default=None)
    _private_salary_range: bool = PrivateAttr(default=True)
    _private_salary_floor: bool = PrivateAttr(default=False)

    # ApplicationProfile trims strings. Structured location is normalized after validation.
    @classmethod
    def clean(cls, value):
        return value.strip() if isinstance(value, str) else value


def profile_filename(store, scope):
    owner = store.get('', 'workspace', 'private_profile')
    if scope == (owner['scope'] if owner else 'local-candidate'):
        return 'apply-profile.json'
    return 'apply-profile.' + hashlib.sha256(scope.encode()).hexdigest() + '.json'


def private_profile(path):
    if not path.is_file():
        return ApplyProfile(use_example_answers=False)
    return ApplyProfile.model_validate_json(path.read_text(encoding='utf-8'))


def load_profile(store, scope, today=None, *, ats=None):
    root = store.app_path.parent.resolve()
    path = root / profile_filename(store, scope)
    private = private_profile(path)
    defaults = (ApplyProfile.model_validate_json(default_file('apply-profile.json').read_text(encoding='utf-8'))
                if private.use_example_answers else ApplyProfile())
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
    cfg._private_salary_range = {'salary_estimate_low', 'salary_estimate_high'} <= private.model_fields_set
    cfg._private_salary_floor = 'salary_floor' in private.model_fields_set
    facts = profile_facts(store, scope)
    profile = project_application(facts)
    if not cfg._private_salary_floor:
        floor = next((f['value'] for f in facts if f['key'] == 'criteria.salary_floor' and usable(f)), None)
        if isinstance(floor, dict) and floor.get('currency') == 'USD':
            cfg.salary_floor = floor['amount']
    supplied = cfg.model_dump(exclude_unset=True, include=set(ApplicationProfile.model_fields))
    maintained = maintained_answers(store, scope, facts=facts)
    if (raw_city := maintained.get('City of residence')) and profile.get('city') and raw_city != profile['city']:
        maintained.pop('City of residence')
    supplied['answers'] = {
        **maintained, **supplied.get('answers', {}), **profile.get('answers', {}),
    }
    saved_dates = {supplied['answers'].pop(k) for k in list(supplied['answers'])
                   if normalize(k).rstrip('?') in ('date of birth', 'dob', 'what is your date of birth')}
    if 'date_of_birth' not in private.model_fields_set:
        birth = [f for f in facts if f['key'] == BIRTH_KEY and f['status'] != 'superseded']
        if birth:
            cfg.date_of_birth = birth[0]['value'] if len(birth) == 1 and usable(birth[0]) else None
        elif len(saved_dates) == 1:
            cfg.date_of_birth = saved_dates.pop()
    location = supplied.pop('location', ...)
    profile.update({k: '' if v is None else v for k, v in supplied.items()})
    if location is not ...:
        for key in ('city', 'state', 'country'):
            profile[key] = location.get(key, '') if isinstance(location, dict) else ''
        profile['location'] = ', '.join(filter(None, (profile['city'], profile['state'], profile['country']))) if isinstance(location, dict) else location or ''
    if not profile.get('location') and profile.get('city'):
        profile['location'] = ', '.join(filter(None, (profile['city'], profile['state'], profile['country'])))
    for key, setting in [('work_authorization', 'work_authorized_us'), ('visa_sponsorship', 'needs_sponsorship')]:
        if setting not in private.model_fields_set and 'United States' in profile[key]:
            setattr(cfg, setting, profile[key]['United States'])
        elif (value := getattr(cfg, setting)) is not None:
            profile[key] = {**profile[key], 'United States': value}
    # Do not import stored/interview EEO answers. Only the private Hispanic or Latino
    # fact may be used, and only for a required question with no decline option.
    private_eeo = {}
    if value := (cfg.eeo or {}).get('hispanic_or_latino'):
        private_eeo['hispanic_or_latino'] = value
    if not profile.get('start_date') and 'start_date_offset_days' in supplied_defaults:
        profile['start_date'] = ((today or date.today()) + timedelta(days=cfg.start_date_offset_days)).isoformat()
    profile['eeo'] = private_eeo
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
        if original:
            resume = root / 'uploads' / original['storage_key']
            media_type = original.get('media_type')
            if media_type == 'application/pdf' or (
                    ats in ('ashby', 'greenhouse') and media_type == 'text/plain' and resume.suffix == '.txt'):
                files['resume'] = str(resume)
    return profile, files, cfg


def cover_field(field):
    return bool(re.search(r'cover[\s_-]*letter', field.label + ' ' + field.name, re.I)
                or field.file_upload and normalize(field.label) == 'additional attachments'
                and 'cover letter' in normalize(field.description))


def writable_letter(field):
    return field.type in ('file', 'text', 'textarea') and cover_field(field) and not field.survey and not human_only(field)


def selected_letter_answer(policy, field, letter):
    value = None
    if policy.wants(field.required):
        value = 'cover_letter' if field.file_upload else letter or None
    return standard(value, 'Saved cover letter choice.', 'letter preference')


def question_context(field):
    context = normalize(html.unescape(re.sub(r'<[^>]*>', ' ', field.description)))
    if normalize(field.label) in ('time zone', 'timezone') and re.fullmatch(
            r'what is your (?:current )?time ?zone[?]?', context):
        return ''
    return context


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
    elif (field.type in ('boolean', 'single_select')
            and re.fullmatch(r'are you currently enrolled in (?:a )?full[- ]time education(?: program)?', q)
            and description.rstrip('.') == "like a bachelor's, master's, or phd program"):
        key = FULL_TIME_DEGREE_ENROLLMENT
        description = description.rstrip('.')
    elif previous_interview(q, employer):
        key = 'previous-interview:' + employer
        if description.rstrip(' .…') in ('select', 'choose one'):
            description = ''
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


def requisition_answer_key(field, company, requisition):
    q = normalize(field.label).rstrip('?.: ')
    return label_key(f'{normalize(company)}\n{requisition}\n{q}\n{question_context(field)}')


def screening_country(field, country):
    if not country and normalize(field.section) in ('work authorization - usa', 'work authorization - us'):
        return 'United States'
    return country


def eligibility_key(field, company, country):
    if (field.type not in ('boolean', 'single_select', 'text', 'textarea') or field.survey
            or field.file_upload or question_context(field).rstrip(' .…') not in ('', 'select', 'choose one')
            or human_only(field)):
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


def export_control_follow_up(field):
    if field.type != 'single_select' or not field.required or field.survey or human_only(field):
        return None
    if not (label := EXPORT_CONTROL_LABEL.fullmatch(normalize(field.label))):
        return None
    description = question_context(field)
    if (label[2].startswith(EXPORT_ADDITIONAL_STATUS)
            and description == 'if you answered no to above question(s), choose n/a here.'):
        return label[1], 'are you a citizen, national or permanent resident', {'no'}
    if (label[2] == 'in which country did you obtain citizenship, nationality, or permanent residency first?'
            and description == 'if you answered n/a or no to above question(s), choose n/a here.'):
        return label[1], EXPORT_ADDITIONAL_STATUS, {'n/a', 'no'}
    return None


def conditional_na(field):
    if field.type == 'single_select' and not field.survey:
        return re.fullmatch(r"""if (yes|no),? .+[.?] if (no|yes),? (?:please )?(?:select|choose) ["'“‘]n/a["'”’]\.?""",
                            normalize(field.label))


def adjacent_follow_up(field):
    q = normalize(field.label)
    return (field.type in ('text', 'textarea') and (
        q == PROJECT_OUTCOME_QUESTION or SHORT_OTHER_FOLLOW_UP.fullmatch(q) is not None)
        or conditional_na(field) is not None or export_control_follow_up(field) is not None)


def visa_details_follow_up(field):
    return (field.type in ('text', 'textarea')
            and normalize(field.label).rstrip('?.: ') == VISA_DETAILS_FOLLOW_UP)


def follow_up_in_same_section(parent, field):
    return not parent.survey and not field.survey and parent.section == field.section


def memory_key(field, company, requisition='', *, country='', reuse_eligibility=True):
    q = normalize(field.label).rstrip('?.: ')
    if (field.type in ('hidden', 'unsupported', 'file', 'date') or field.survey
            or field.file_upload or cover_field(field) or ashby_education_part(field) or adjacent_follow_up(field)
            or not q or question_category(q) == 'demographic'):
        return None
    if key := screening_key(field, company):
        return answer_key(key)
    if reuse_eligibility and (key := eligibility_key(field, company, country)):
        return answer_key(key)
    if human_only(field):
        return None
    if (company_context(field.label, company)
            or question_context(field)
            or question_category(q) in ('legal', 'motivation', 'salary') or motivation_question(field, company)
            or re.search(r'\b(why|here|us at|(?:this|our) (?:company|employer|organi[sz]ation)|this role|this position|'
                         r'above|previous answer|where the job is located|work in this location|when|availability|start date|available|'
                         r'(?:our|local|the posted) (?:office|location)|(?:in.office|on.site|relocat\w*)|'
                         r'if (?:you selected|yes|so|applicable)|(?:how|where) did you (?:first )?(?:hear|learn|find)|'
                         r'requirements?|(?:former|prior|previous) (?:employee|worker|employment)|'
                         r'(?:ever|previously) (?:been |been previously )?(?:employed|worked))\b', q)
            or re.search(r'\b(?:worked|employed)\b.*\b(?:us|our|before)\b', q)):
        if not requisition:
            return None
        return requisition_answer_key(field, company, requisition)
    return label_key(q)


def standard(value, reason, source='standard answer'):
    return Answer(value=value, reason=reason, source=source, needs_review=False)


def matching_rule(question, rules):
    return next((rule for rule in rules if any(re.search(pattern, question, re.I) for pattern in rule.match)), None)


def confirmed_us_citizen(cfg):
    if cfg and (rule := matching_rule('are you a us citizen', cfg.standard_answers[:cfg._private_rule_count or 0])):
        return not rule.flag and normalize(rule.answer or '') == 'yes'


def us_work_without_sponsorship(profile):
    authorization = _country_answer(profile, 'work_authorization', 'United States')
    sponsorship = _country_answer(profile, 'visa_sponsorship', 'United States')
    return bool(authorization and authorization[1] == 'Yes' and sponsorship and sponsorship[1] == 'No')


NEEDS_AUTHORIZATION = r'\b(?:need|require) (?:any )?(?:(?:form|type|kind) of )?(?:work )?authori[sz]ation\b'


def us_visa_followup(field, question):
    question = question.rstrip('?.')
    if re.fullmatch(r'if yes above, is your right to work based solely on your possession of a student visa '
                    r'or a visa sponsored by a third[- ]party employer', question):
        labels = {'no', 'no or does not apply'}
    elif question == 'what is your current visa status? choose not applicable if you do not require sponsorship':
        labels = {'not applicable'}
    elif question == 'are you an f1 student who has or will be applying for cpt, opt or stem opt':
        labels = {'no'}
    else:
        return None
    matches = [o.value for o in field.options if o.value and normalize(o.label) in labels]
    if len(matches) == 1:
        return Answer(value=matches[0], source='review draft', needs_review=True,
                      reason='Based on your US citizenship and work authorization. Check the preceding visa question.')


def us_status_labels(question, citizen):
    region = rf'(?:the )?{US}'
    if re.fullmatch(rf'are you (?:legally )?authorized to work in {region}(?:, indefinitely and for any employer,)? '
                    r'without (?:requiring )?(?:current or future )?(?:employer )?sponsorship'
                    r'(?: now| in the future| \(e\.g\.,? h-?1b\))?', question):
        return ['Yes']
    if re.fullmatch(rf'i am authorized to work in {region}|are you authorized to work in the stated location of this role|'
                    r'do you have the legal right to work from that location|'
                    r'are you currently legally authorized to work in the country in which this job is based'
                    r'(?: \(e\.g\. you are a citizen, you have a visa, etc\.\))?', question):
        return ['Yes']
    if re.fullmatch(r'(?:will|do) you (?:now,? or (?:sometime )?in the future,? )?require '
                    r'(?:(?:employment-based )?visa |a visa transfer or )?sponsorship'
                    r'(?: to work in that location| for employment visa status| for an immigration-related employment benefit)?'
                    r'(?:\?* \(e\.g\.,? (?:h-?1b visa status|h-?1b, tn, e-3, f-1 visa status)\))?|'
                    rf'currently or in the future, would you require visa sponsorship to maintain employment in {region}|'
                    rf'will you require sponsorship now or ever in the future to work in {region}', question):
        return ['No']
    if re.fullmatch(rf'which option best describes your current and future work authorization status in {region}', question):
        return ['US Citizen or Permanent Resident (Green Card)']
    if re.fullmatch(rf'select which best describes your right to work in {region}', question):
        return ['I have permanent work rights']
    if re.fullmatch(rf'are you currently authorized to work in {region}, and would you need an employer to provide '
                    r'sponsorship or a transfer now or in the future', question):
        return ['No visa required (e.g. US Citizen, Green Card holder)']
    if re.fullmatch(rf'to be considered for this role, you must be legally authorized to work in {region} '
                    r'without the need for employer sponsorship\. please select your current work authorization status', question):
        return ['U.S. Citizen' if citizen else 'U.S. Lawful Permanent Resident (Green Card holder)']
    if re.fullmatch(r'what type of visa will you require\? \(if applicable to above\)|'
                    r'if so, are you eligible or currently in a period of optional practical training \(opt\)|'
                    r'after the opt, are you eligible for a 24-month opt extension or are currently in a 24-month '
                    r'opt extension based upon a degree from a qualifying u\.s\. institution in science, technology, '
                    r'engineering, or mathematics after the optional practical training \(opt\)', question):
        return ['NA', 'N/A', 'Not applicable']
    return []


STATUS_DATES = re.compile(
    r'(?:export control (?:and|&) compliance: for the sole purpose of determining export licensing requirements, )?'
    r'(?:please )?list (?:any countries of which you are a citizen or legal permanent resident,? '
    r'and when you obtained such status|(?:each country where you hold|your countries of) citizenship or '
    r'permanent residence and the date you (?:obtained|acquired) (?:each|that) status)')


def status_dates(field):
    return (field.required and field.type in ('text', 'textarea')
            and STATUS_DATES.fullmatch(normalize(field.label).rstrip('?.: ')))


def us_work_status(field, q, profile, cfg, country, interview):
    if (field.survey or human_only(field) or outside_applicant_section(field)
            or field.type not in ('boolean', 'single_select', 'text', 'textarea')):
        return None
    context = question_context(field).rstrip(' .…')
    if context not in ('', 'select', 'choose one', 'work authorization', 'employment eligibility - us-based candidates') and not (
            context.startswith(('export control screening:', 'to conform to u.s. government space technology export regulations'))
            and '?' not in context):
        return None
    status = (interview or {}).get('work_authorization.status')
    private = confirmed_us_citizen(cfg)
    if private and status and status != 'us_citizen':
        return None
    citizen = status == 'us_citizen' or private
    resident = status == 'us_permanent_resident'
    if (country == 'United States' and us_work_without_sponsorship(profile)
            and re.fullmatch(rf'will you require visa sponsorship or work authorization to work in (?:the )?{US} '
                             r'now or (?:at any point )?in the future', q)):
        if value := eligibility_choice(field, 'visa_sponsorship:United States:both', 'No'):
            return standard(value, 'Matched your US authorization and sponsorship answers.', 'profile.work_authorization')
        if (resident and field.type == 'single_select'
                and (value := _choice(field, 'No, I am a legal permanent resident'))):
            return standard(value, 'Matched your saved residency and sponsorship answers.',
                            'profile.interview.work_authorization.status')
    if country == 'United States' and re.search(
            r'could you confirm you are currently authorized to work in the country to which you are applying$', q):
        if fact := _country_answer(profile, 'work_authorization', country):
            return standard(_choice(field, fact[1]), 'Matched your work authorization for this country.', fact[0])
    if not (citizen or resident):
        return None
    auth = _country_answer(profile, 'work_authorization', 'United States')
    sponsor = _country_answer(profile, 'visa_sponsorship', 'United States')
    if (auth and auth[1] == 'No') or (sponsor and sponsor[1] == 'Yes'):
        return None
    source = 'profile.citizenship' if private else 'profile.interview.work_authorization.status'
    if status_dates(field) and not context and (profile.get('answer_preferences') or {}).get('draft_unverified', True):
        if citizen and private is False:
            return None
        for key, expected in (('work_authorization', True), ('visa_sponsorship', False)):
            if any(value is not expected for name, value in profile.get(key, {}).items()
                   if country_name(name) == 'United States'):
                return None
        for label, saved in profile.get('answers', {}).items():
            if (US_CITIZEN_QUESTION.fullmatch(normalize(label).rstrip('?.: '))
                    and normalize(str(saved)) != ('yes' if citizen else 'no')):
                return None
        role = 'citizen' if citizen else 'permanent resident'
        return Answer(value=f'United States ({role})', source='review draft', needs_review=True,
                      reason=f'Add the date you became a US {role}. Include any other countries of citizenship '
                             'or permanent residence and their dates.')
    if field.type in ('text', 'textarea') and re.fullmatch(
            r'in (?:which|what) countries do you have (?:the |an )?unrestricted right to work', q):
        return Answer(value='United States', source=source, needs_review=True,
                      reason='Your confirmed work status covers the US. Add any other countries where you have unrestricted rights.')
    if country == 'United States':
        q = q.removeprefix('read carefully: ').rstrip('*? ')
        if re.fullmatch(rf'(?:our positions do not offer visa sponsorship\. )?are you (?:legally )?authorized to work in (?:the )?{US}'
                        r'(?:, now and in the future, without requirement of employment sponsorship/visa \(e\.g\. h1b\)'
                        r'| for any employer on a full-time, indefinite basis without the need for current or future company sponsorship or government reporting)', q):
            return standard(_choice(field, 'Yes'), 'Matched your confirmed US work status.', source)
        if re.fullmatch(rf'(?:do|will|would) you (?:now,? or (?:will you )?in the future,? )?{NEEDS_AUTHORIZATION}'
                        rf'(?: to (?:legally )?work(?: legally)?)?(?: in (?:the )?{US})?', q):
            return Answer(value=_choice(field, 'No'), source='eligibility proposal',
                          reason='Your status already permits US work. Check what the employer means by authorization.')
        if re.fullmatch(rf'do you now, or will you in the future, require employer sponsorship to remain employed in (?:the )?{US} on an indefinite basis', q):
            if value := _choice(field, 'No, I am legally authorized to work in the U.S. on an open market basis, without any time limitations.'):
                return standard(value, 'Matched your confirmed US work status.', source)
        if re.fullmatch(r'a [“"]?u\.s\. person[”"]? is a citizen, legal permanent resident, or legal temporary '
                        r'resident \(i\.e\., a refugee or asylee\) of the united states\. which of the following '
                        r'best describes your [“"]?u\.s\. person[”"]? status', q):
            if value := _choice(field, 'I am a U.S. person'):
                return Answer(value=value, source='eligibility proposal', reason='Check this definition against your US work status.')
    options = us_status_labels(q, citizen) if country == 'United States' else []
    if (country == 'United States' and citizen and field.type == 'single_select' and us_work_without_sponsorship(profile)
            and (followup := us_visa_followup(field, q))):
        return followup
    if q == 'citizenship status' or (country == 'United States' and re.fullmatch(
            rf'(?:what is your current (?:right to work status|{US} work authorization status)|'
            rf'{US} work authorization status)', q)):
        pattern = (rf'{US} citizen(?: or national of the united states)?' if citizen else
                   rf'{US} (?:lawful |legal )?permanent resident(?: \(green card holder\))?')
        options = [o.label for o in field.options if re.fullmatch(rf'(?:(?:\([a-z]\)|\d+\)) )?{pattern}', normalize(o.label))]
        if not options and q != 'citizenship status':
            options = ['Can work for any employer']
    elif re.fullmatch(rf'are you a {US} citizen or national, {US} lawful permanent resident, refugee '
                      r'\(as defined under 8 u\.s\.c\. § 1157\), or asylee \(as defined under 8 u\.s\.c\. § 1158\)', q):
        options = ['Yes']
    elif country == 'United States' and q == 'which of the following statements describes your right to work status':
        options = ['I am eligible to work in the country that I am applying for without any restrictions']
    elif UNRESTRICTED_US.fullmatch(q) or re.fullmatch(
            rf'(?:candidates must be currently authorized to work in the united states on a full-time basis without '
            rf'the need for employer visa sponsorship\. )?are you authorized to work in (?:the )?{US} indefinitely '
            r'without sponsorship or transfer(?: including h-1b or opt)?', q):
        options = ['Yes']
        if field.type == 'single_select':
            options.append(US_ANY_EMPLOYER)
    elif citizen and (q in ('this position requires us citizenship. do you meet this requirement',
                            'this position requires us citizenship. do you meet this requirements')
                      or country == 'United States' and q == 'are you currently authorized to reside and work in the country where this role is based'):
        options = ['Yes']
    if field.type == 'single_select':
        labels = {normalize(label) for label in options}
        options = [o.label for o in field.options if normalize(o.label) in labels]
    if len(options) == 1 and (value := _choice(field, options[0])):
        return standard(value, 'Matched your confirmed US work status.', source)


def travel_limit(question):
    return re.fullmatch(r'are you (?P<kind>willing and able|willing|able) to travel up to '
                        r'(?P<limit>\d+)\s*(?:%|percent)', question.rstrip(' ?'))


def configured_answer(field, question, rules, *, ats='', source_url=''):
    if field.file_upload or cover_field(field):
        return None
    source_question = re.sub(r'^(?:where|how) did you (?:first )?hear about\b', 'how did you hear about', question)
    if re.fullmatch(r'let us know which specific channel/event/medium/etc you heard about us', question):
        source_question = 'how did you hear about us'
    if question == 'do you have experience working at a fast-paced, early-stage startup':
        source_question = 'startup experience'
    if question == 'are you above the age of 18':
        source_question = 'are you over the age of 18'
    if question == 'years of experience':
        source_question = 'how many years of professional experience do you have'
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
            if not choices and not limit_yes and not eligibility_question(field):
                choices = [v for label, v in labels if label.startswith(answer)]
            if not choices and answer == 'job board' and source_question.startswith('how did you hear about '):
                for pattern in (
                    r'(?:external |other |online )?job boards?(?: \(.+\))?|job posting on .+\bother job boards?',
                    r'career platform \(.+\)',
                ):
                    choices = [v for label, v in labels if re.fullmatch(pattern, label)]
                    if choices:
                        break
                if not choices:
                    return job_board_proposal(labels, field.type, source_url)
            unique = len(choices) == 1 and sum(o.value == choices[0] for o in field.options) == 1
            value = (choices if field.type == 'multi_select' else choices[0]) if unique else None
        else:
            value = _choice(field, value)
        if value is None:
            return Answer(source='standard answer', reason='Needs your answer: no unique matching option.')
        return Answer(value=value, source='standard answer', needs_review=rule.flag,
                      reason=rule.note or 'Matched a standard answer.')
    return None


def discovery_answer(field, question, job):
    if field.survey or field.file_upload or field.type not in ('text', 'textarea', 'single_select', 'multi_select'):
        return None
    company = '|'.join(re.escape(name) for name in (normalize(job['company']), normalize(job['company']).split(' ')[0]))
    if not re.fullmatch(rf'(?:how|where) did you (?:first )?hear (?:about|of) '
                        rf'(?:us|{company}|(?:this|the) (?:job|role|position|opening|opportunity)(?:/(?:{company}))?)', question):
        return None
    if normalize(field.description).rstrip('. …') not in ('', 'select', 'choose one'):
        return None
    boards = {'freehire.me': 'Freehire', 'indeed.com': 'Indeed', 'linkedin.com': 'LinkedIn',
              'glassdoor.com': 'Glassdoor', 'builtin.com': 'Built In'}
    try:
        url = urlsplit(job.get('url') or '')
    except ValueError:
        return None
    board = boards.get((url.hostname or '').removeprefix('www.'))
    if not board or url.scheme not in ('http', 'https'):
        return None
    value = board
    if field.options:
        for labels in ({normalize(board), normalize(board) + ' job board'}, {'job board', 'online job board'},
                       {'other', 'other (free text option)'}):
            matches = [o.value for o in field.options if o.value and normalize(o.label) in labels]
            if matches:
                if len(matches) != 1:
                    return None
                value = matches if field.type == 'multi_select' else matches[0]
                break
        else:
            return None
    elif field.type not in ('text', 'textarea'):
        return None
    return standard(value, f'The original posting came from {board}.')


def job_board_proposal(options, kind, url):
    boards = [(value, label) for label, value in options if re.fullmatch(
        r'indeed(?:\.com)?|linkedin(?: job (?:posting|board))?|glassdoor|built ?in', label)]
    if not boards:
        return Answer(reason='No offered option clearly matches your saved Job Board answer.')
    host = re.sub(r'^https?://(?:www\.)?', '', url or '').split('/', 1)[0].lower()
    exact = [value for value, label in boards if host == label.split(' job ', 1)[0].replace(' ', '').removesuffix('.com') + '.com']
    value = exact[0] if len(exact) == 1 else boards[0][0]
    value = [value] if kind == 'multi_select' else value
    if len(exact) == 1:
        return standard(value, 'Matched the named job board in the original posting link.')
    return Answer(value=value, needs_review=True, source='source proposal',
                  reason='This is an offered job board. Confirm the specific site where you found this posting.')


def text_survey_decline(field, cfg):
    if cfg and cfg.eeo_policy == 'decline' and (value := pronouns_decline_text(field)):
        return standard(value, 'The employer offers this response to decline sharing pronouns.', 'survey decline')
    return None


def survey_answer(field, profile, *, ats, cfg=None):
    if not field.required:
        return Answer(reason='Optional self-identification is left blank.', needs_review=False)
    if answer := text_survey_decline(field, cfg):
        return answer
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
    if job.get('salary') and re.search(r'\d', job['salary']):
        return normalize_pay_ranges(job['salary'])
    # Keep currency and period; multiple location bands need a personal choice.
    currency_first = rf'(?:USD\s*\$?|US\$|\$|CAD\s*\$?|EUR\s*|€|£)\s*{AMOUNT}\s*(?:[-–—]|to)\s*[$€£]?\s*{AMOUNT}'
    currency_last = rf'{AMOUNT}\s*(?:[-–—]|to)\s*{AMOUNT}\s+(?:USD|US\$|CAD|EUR|GBP|€|£)'
    band = rf'(?:{currency_first}|{currency_last})'
    period = r'(?:\s*(?:USD|CAD|EUR|GBP)\b)?(?:\s*(?:/|per\s+|a\s+)?(?:hour|year|annum|annually|hourly|yearly|annual)\b)?'
    text = normalize_pay_ranges(job.get('description') or '')
    lines = re.split(r'\n|(?<=[.!?])\s+', text)
    pay_lines = [line for line in lines if re.search(r'\b(?:salary|compensation|base pay|hourly rate|pay range|annual pay)\b',
                                                     line, re.I) or re.fullmatch(band + period + r'(?:\s*\([^)]*\))?', line.strip(), re.I)]
    ranges = re.findall(band + period, '\n'.join(pay_lines), re.I)
    if not ranges:
        return fixed_base_salary(text)
    def comparable(value):
        numbers = tuple(amount(n) for n in re.findall(AMOUNT, value, re.I))
        return numbers, pay_currency(value), bool(re.search(r'\bhour(?:ly)?\b', value, re.I))

    return ranges[0] if len({comparable(r) for r in ranges}) == 1 else ''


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
    for row in list(memories.values()):
        if not row.get('finder_id'):
            continue
        yes_no = normalize(row['answer']) in ('yes', 'no')
        exact = row['id'] == label_key(normalize(row['question']).rstrip('?.: '))
        if not yes_no and not exact:
            continue
        card = store.get(scope, 'apply_card', f"finder-{row['finder_id']}")
        if not card or not card.get('form'):
            continue
        job = card['job']
        company, requisition = job['company'], requisition_key(job)
        contextual = exact and (company_context(row['question'], company)
                                or company_context(row['answer'], company, answer=True))
        if not (yes_no or contextual):
            continue
        try:
            form = ApplicationForm.model_validate(card['form'])
        except ValidationError:
            continue
        # Old records have no country or description. Use the original form
        # and old key to prove the saved answer actually belongs to this control.
        for field in form.fields:
            if field.label != row['question']:
                continue
            if contextual and not screening_key(field, company):
                memories.pop(row['id'], None)
                if requisition:
                    memories.setdefault(requisition_answer_key(field, company, requisition), row)
                continue
            if (requisition and (screen := screening_key(field, company))
                    and screen.startswith((FULL_TIME_DEGREE_ENROLLMENT + '\n', 'previous-interview:'))
                    and row['id'] == requisition_answer_key(field, company, requisition)):
                legacy.setdefault(answer_key(screen), []).append(row)
                continue
            if row['id'] != memory_key(field, company, requisition, reuse_eligibility=False):
                continue
            old_answer = (card.get('answers') or {}).get(field.id, {})
            if (normalize(row['answer']) == 'no' and old_answer.get('source') == 'profile.previous_employers'
                    and old_answer.get('value') and old_answer['value'] == remembered_choice(field, row['answer'])):
                memories.pop(row['id'], None)
                break
            # Legacy records have no country at approval. The associated card's
            # current country selection may have changed since the answer was saved.
            if field.id in selected_sponsorship_fields(form):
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
    if fact_value(field, job, text):
        identity = intake_key(field, job, response_key(field, job))
        if (observation := fact_key(field, job, identity)) and db.execute(
                "SELECT 1 FROM profile_facts WHERE scope=? AND key=? AND status='active' AND json_extract(value, '$')=?",
                (scope, observation, text)).fetchone():
            return
    legal_field = contextual_eligibility(field, profile or {})
    legal_key = eligibility_key(legal_field, company, country)
    if legal_key and legal_key.endswith(':limited'):
        legal_key = None
    binary = None
    if legal_key:
        binary = next((choice for choice in ('Yes', 'No')
                       if normalize(text) == choice.lower() or eligibility_choice(field, legal_key, choice) == value), None)
    key = (answer_key(legal_key) if binary else
           memory_key(field, company, requisition_key(job), country=country, reuse_eligibility=False))
    if (key and not binary and not screening_key(field, company)
            and field.type in ('text', 'textarea', 'single_select', 'multi_select')
            and company_context(text, company, answer=True)):
        requisition = requisition_key(job)
        key = requisition_answer_key(field, company, requisition) if requisition else None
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
        if len(choices) != 1 or sum(o.value == choices[0] for o in field.options) != 1:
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


def applicant_prompt(field):
    """ATS controls may put the actual question under a short heading."""
    if not field.description or field.survey or human_only(field) or outside_applicant_section(field):
        return field
    label = normalize(field.label).rstrip('?.: ')
    prompt = question_context(field).rstrip('?.: ')
    if label in ('authorization', 'work authorization', 'sponsorship', 'visa sponsorship',
                 'citizenship', 'security clearance', 'education',
                 'experience', 'years of experience', 'location', 'current location'):
        prompt = re.sub(r'\? note: if hired, a form i-9, employment eligibility verification, '
                        r'must be completed at the start of employment$', '', prompt)
        if re.match(r"(?:are|do|will|where|how|have|can|what) ", prompt):
            return field.model_copy(update={'label': prompt, 'description': ''})
    if linkedin_question(field) and re.fullmatch(
            r'(?:(?:please )?(?:include|provide|enter) (?:a link to )?your linkedin profile(?: url)?)?', prompt):
        return field.model_copy(update={'description': ''})
    return field


def contextual_eligibility(field, profile):
    """Use an employer instruction as the question only on its matching shorthand control."""
    field = applicant_prompt(field)
    q = normalize(field.label).rstrip('?.: ')
    description = question_context(field).rstrip('?.: ')
    if q == 'visa support' and re.fullmatch(rf'do you require any visa support to work in (?:the )?{US}', description):
        return field.model_copy(update={'label': 'Do you require visa sponsorship in the United States?', 'description': ''})
    if q == 'work authorization & sponsorship' and re.fullmatch(
            rf'will you now or in the future require employer sponsorship for {US} employment visa status', description):
        return field.model_copy(update={'label': 'Will you now or in the future require visa sponsorship in the United States?',
                                        'description': ''})
    if (re.fullmatch(r'will you now,? or in the future,? require visa sponsorship to work in the country that you are residing in', q)
            and label_country(profile.get('country') or '') == 'United States'):
        return field.model_copy(update={'label': 'Will you now or in the future require visa sponsorship in the United States?'})
    return field


def travel_proposal(field, q, cfg):
    if cfg and (travel := matching_rule('what percent of travel are you available for', cfg.standard_answers)):
        if (cap := re.search(r'\b(\d+)\s*%', travel.answer or '')) and field.type == 'single_select':
            cap = int(cap[1])
            if band := re.fullmatch(r'are you comfortable with (\d+)[–-](\d+)% domestic travel per year', q):
                if int(band[1]) <= cap < int(band[2]) and (value := _choice(field, 'No')) is not None:
                    return Answer(value=value, source='workplace proposal', needs_review=True,
                                  reason=f'Your saved travel limit is {cap}%. This option asks about a higher maximum.')
            if q == 'what’s your ability to travel for this role and for most jobs':
                for option in field.options:
                    band = re.fullmatch(r'(\d+)[–-](\d+)%', option.label)
                    if band and int(band[1]) <= cap <= int(band[2]):
                        return Answer(value=option.value, source='workplace proposal', needs_review=True,
                                      reason=f'This range includes your saved {cap}% travel limit. Confirm the employer’s interpretation.')
    return None


def resolve_screening_answer(field, job, memories, *, ats, cfg=None, country='', profile=None, scoped_only=False):
    """Resolve a saved screening answer or a proposal identically on old and new cards."""
    company = job['company']
    field = contextual_eligibility(field, profile or {})
    key = screening_key(field, company)
    q = normalize(field.label).rstrip('?.: ')
    if not key and human_only(field):
        return None
    explicit_rules = cfg.standard_answers[:cfg._private_rule_count] if cfg else ()
    explicit = configured_answer(field, q, explicit_rules, ats=ats, source_url=job.get('url'))
    workplace = (workplace_answer(field, q, job, profile or {}, cfg)
                 if cfg and ats != 'workday' and not eligibility_question(field) else None)
    if explicit and not workplace and (explicit.value or explicit.reason != 'Needs your answer: no unique matching option.'):
        return explicit
    country = screening_country(field, country)
    legal_key = eligibility_key(field, company, country)
    memory = memories.get(answer_key(legal_key)) if legal_key else None
    sponsorship = legal_key and legal_key.startswith('visa_sponsorship:')
    if sponsorship:
        if ats == 'workday' and legal_key.split(':')[1] != country:
            return Answer(reason='The sponsorship question does not match the Workday posting country.')
        timing = legal_key.rsplit(':', 1)[1]
        prefix = legal_key.rsplit(':', 1)[0] + ':'
        periods = {when: row for when in ('now', 'future')
                   if (row := memories.get(answer_key(prefix + when)))}
        combined = memories.get(answer_key(prefix + 'both'))
        if prefix == 'visa_sponsorship:United States:':
            records = [row for row in [combined, *periods.values()] if row]
            saved = {normalize(row['answer']) for row in records}
            if saved == {'no'}:
                memory = memory or max(records, key=lambda row: row['approved_at'])
            elif saved == {'yes', 'no'}:
                if timing not in periods:
                    return Answer(source='answer memory',
                                  reason='Your saved US sponsorship answers disagree. Confirm the answer for this timeframe.')
                combined = None
                periods = {timing: periods[timing]}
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
        if (legal_key == 'work_authorization:United States' and yes_no == 'Yes'
                and eligibility_profile_value(profile, legal_key) == yes_no
                and field.type == 'single_select' and _choice(field, US_ANY_EMPLOYER)):
            return Answer(reason='The employer asks which type of US work authorization applies.')
        return Answer(source='answer memory', reason='Saved answer does not uniquely match an offered option.')
    if scoped_only:
        if legal_key and (text := eligibility_profile_value(profile, legal_key)):
            if (value := eligibility_choice(field, legal_key, text)) is not None:
                return standard(value, 'Matched your work eligibility profile.', 'profile.' + legal_key.replace(':', '.'))
        return None
    memory = None
    if field.type in ('text', 'textarea', 'single_select', 'multi_select') and (requisition := requisition_key(job)):
        memory = memories.get(requisition_answer_key(field, company, requisition))
    if not memory:
        memory = memories.get(memory_key(field, company, requisition_key(job), reuse_eligibility=False))
    if not memory and key:
        if key.startswith((FULL_TIME_DEGREE_ENROLLMENT + '\n', 'previous-interview:')) and (requisition := requisition_key(job)):
            memory = memories.get(requisition_answer_key(field, company, requisition))
        elif key == CONTRACTUAL_OBLIGATIONS + ':' + normalize(company):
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
    if source := discovery_answer(field, q, job):
        return source
    if workplace:
        return workplace
    if (proposal := travel_proposal(field, q, cfg)) and not (explicit and explicit.value):
        return proposal
    if legal_key and (text := eligibility_profile_value(profile or {}, legal_key)):
        if (value := eligibility_choice(field, legal_key, text)) is not None:
            return standard(value, 'Matched your work eligibility profile.', 'profile.' + legal_key.replace(':', '.'))
    configured = explicit or (configured_answer(field, q, cfg.standard_answers, ats=ats, source_url=job.get('url')) if cfg else None)
    requires_review = EXPORT_QUESTION.fullmatch(q) or (key and key.startswith(
        ('cjis-requirement:', 'verify-identity-')))
    if configured and configured.value and requires_review and configured.value == remembered_choice(field, 'Yes'):
        return Answer(value=configured.value, reason='Your preference is to propose Yes for requirement questions.',
                      source='requirement proposal', needs_review=True)
    return configured


def combined_eligibility_answer(field, q, job, profile, cfg, memories, ats, country):
    if re.fullmatch(r'are you authori[sz]ed to work in (?:the )?us or canada', q):
        if any((answer := _country_answer(profile, 'work_authorization', region)) and answer[1] == 'Yes'
               for region in ('United States', 'Canada')):
            if (value := _choice(field, 'Yes')) is not None:
                return standard(value, 'Your profile confirms work authorization in an accepted country.', 'profile.work_authorization')
    if (country == 'United States' and re.fullmatch(
            r'are you legally eligible to work in the country where this role is advertised, and will you '
            r'need visa sponsorship now or in the future to remain eligible', q)):
        answers = []
        for question in ('Are you authorized to work in the United States?', 'Do you require visa sponsorship in the United States?'):
            control = field.model_copy(update={'label': question, 'type': 'boolean', 'options': []})
            answers.append(resolve_screening_answer(control, job, memories, ats=ats, cfg=cfg,
                                                    country=country, profile=profile))
        authorized, sponsor = answers
        if (authorized and sponsor and not authorized.needs_review and not sponsor.needs_review
                and authorized.value == 'Yes' and sponsor.value == 'No'):
            if (value := _choice(field, "Yes, I'm eligible and won't need sponsorship")) is not None:
                return standard(value, 'Matched your US work authorization and sponsorship answers.', 'confirmed_equivalent')
    return None


NYC = r'\b(?:nyc|new york(?: city)?)\b'
SF = r'\b(?:san francisco|sf)\b'
OFFICE = r'\b(?:office|on[ -]?site|in person|hybrid|on location|in[ -]person|hq|anchor days)\b'


def workplace_answer(field, q, job, profile, cfg):
    if field.type not in ('text', 'textarea', 'single_select', 'multi_select', 'boolean', 'location') or field.survey:
        return None
    if re.search(r'\b(?:preferred office|office location of choice)\b', q):
        return configured_answer(field, 'preferred office', cfg.standard_answers)
    if re.fullmatch(r'where do you plan on working from \(for payroll tax purposes\)|'
                    r'please indicate where you would be located for this role', q):
        if (location := profile.get('location')) and (value := _choice(field, location)) is not None:
            return standard(value, 'Current residence from your profile.', 'profile.location').model_copy(update={
                'needs_review': True, 'reason': 'Proposed your current residence. Confirm where you would work for this role.',
            })
        return None
    has_named_site = re.search(f'{NYC}|{SF}|\\b(?:palo alto|chicago)\\b', q)
    private = cfg.standard_answers[:cfg._private_rule_count]
    in_nyc = matching_rule('able to work in nyc', private)
    if in_nyc and normalize(in_nyc.answer or '') == 'yes':
        if (field.type == 'single_select' and normalize(profile.get('city') or '') == 'chicago'
                and re.fullmatch(r'please select the closest major hub to your current location\. '
                                 r'we have a hybrid working model, with an expectation to come into the office', q)):
            domestic = [o for o in field.options if label_country(o.label) == 'United States']
            if len(domestic) == 1 and re.fullmatch(NYC, normalize(domestic[0].label)) and domestic[0].value:
                return Answer(value=domestic[0].value, source='workplace proposal',
                              reason='New York is the only listed US hub, and your profile says you can work in its office. Confirm for this role.')
        if (field.type in ('text', 'textarea') and re.search(NYC, normalize(job.get('location') or ''))
                and q == 'are you able to come into the office on tue/wed/thu every week'):
            return Answer(value='I’m open to working from the New York office on a hybrid schedule.',
                          source='workplace proposal', reason='Your profile supports working in New York. Confirm the three requested days.')
    generic_site = re.search(r'\b(?:from|in|at) (?:our|the) (?:local )?office\b|'
                             r'\b(?:fully in.office|anchor days|one of our hubs|our us office|'
                             r'at the location where this position is posted)\b', q)
    where = q if has_named_site else normalize(job.get('location') or '') if generic_site else ''
    nyc, sf = bool(re.search(NYC, where)), bool(re.search(SF, where))
    offices = re.search(OFFICE, q) or re.search(r'\b(?:in-office|willing to relocate|willing to move)\b', q)
    commute = re.search(r'\b(?:commutable|commuting) distance\b', q)
    if not (office_question(q, offices) or commute):
        return None
    if re.match(r'^(?:are you|do you) (?:currently )?(?:local to|located|based|live|reside)\b', q) and not re.search(
            r'(?:\bor |/ *)(?:would|will|can|(?:are (?:you )?)?(?:willing|able|open))\b', q):
        # A compound question that also requires current local residence can be
        # answered No when a confirmed residence rules out that requirement.
        region = normalize(profile.get('state') or '')
        local_states = {'ny', 'new york', 'nj', 'new jersey', 'ct', 'connecticut'} if nyc else {'ca', 'california'}
        home_country = country_name(profile.get('country') or '')
        if nyc != sf and home_country == 'United States' and region and region not in local_states:
            if (value := _choice(field, 'No')) is not None:
                return Answer(value=value, source='workplace proposal',
                              reason='Your state appears outside the requested area. Check your commute.')
        return None
    willing = matching_rule('willing to relocate', private)
    if not (in_nyc and normalize(in_nyc.answer or '') == 'yes'):
        return None
    relocates = willing and normalize(willing.answer or '') == 'yes'
    if not (nyc or sf or re.search(r'\b(?:chicago|palo alto|us office)\b', where + ' ' + q)):
        return None
    if relocates and profile.get('city') and (nyc or sf):
        here = re.search(NYC if nyc else SF, normalize(profile['city']))
        if not here:
            choices = [o for o in field.options if o.value and
                       (re.search(r'\b(?:willing|open|require)\b.{0,24}\b(?:relocat\w*|move)\b', normalize(o.label))
                        or re.search(r'\bwould require relocation\b', normalize(o.label))) and
                       not re.search(r'\bnot willing|not open\b', normalize(o.label))]
            if len(choices) == 1:
                return standard(_choice(field, choices[0].label), 'Matched your saved willingness to relocate.')
    if (value := _choice(field, 'Yes')) is None:
        return None
    if nyc and re.fullmatch(
            rf'(?:are you (?:able|willing) to work|can you work) (?:from |in |at )?(?:our |the )?'
            rf'{NYC} office(?: (?:up to |at least )?[1-4] days per week)?', q):
        return standard(value, 'Matched your saved willingness to work in the New York office.')
    if re.search(r'\b(?:overnight|weekends?|out of hours)\b|relocate to (?!new york|nyc|san francisco|chicago)', q):
        return None
    return Answer(value=value, source='workplace proposal',
                  reason='Confirm this schedule. The proposed answer uses your saved office and relocation preferences.',
                  needs_review=True)


def office_question(question, office_word):
    return (office_word and re.search(r'\b(?:willing|able|open to|commit|excited|align|would you|could you)\b', question)
            or re.match(r'^are you (?:currently )?(?:based in|located in) .+\b(?:area|office)\b', question)
            or re.search(r'\bprioritizing candidates based in one of our hubs\b', question))


def saved_screening_answer(memory, value):
    answer = standard(value, 'Approved for ' + memory['question'], 'answer memory')
    answer.evidence = [dict(finder_id=memory['finder_id'], question=memory['question'],
                            approved_at=memory['approved_at'])]
    return answer


def motivation_question(field, company):
    if (field.type not in ('text', 'textarea') or field.file_upload or field.survey or field.alternative_group
            or cover_field(field) or human_only(field)):
        return False
    q = re.sub(r'^(?:\(in [^)]+\)|in \d+(?:[-–]\d+)? sentences?,?) ', '', normalize(field.label)).rstrip('?.: ')
    name = normalize(company)
    if name and re.search(rf'\bwhy {re.escape(name)}(?:$|[?,.!])', q):
        return True
    if name and q == f'why {name.split()[0]}':
        return True
    return bool(re.match(
        r'(?:tell (?:us|me) (?:more )?about your motivation|why (?:us|(?:this|our) (?:company|role|position|opportunity)))(?:$|[?,])'
        r'|why (?:are you interested in|do you want to (?:join|work|apply)|does this role interest you)\b'
        r'|why (?:are you excited about|do you want to be (?:a )?part of)\b'
        r'|what (?:excites|interests|attracts|draws) you\b|what made you (?:want to )?(?:apply|join|work)\b'
        r'|what about .+\b(?:appealing|excited|excites|interests)\b|what .+ makes (?:you|it) (?:excited|an appealing)\b'
        r'|what makes you (?:interested in|excited about)\b|which .+ value resonates\b'
        r'|what (?:are the )?most interesting aspects of|what motivated you to (?:apply|join)\b', q))


def qualification_key(field, job):
    if (field.type not in ('boolean', 'single_select', 'multi_select', 'text', 'textarea')
            or field.survey or field.file_upload or field.alternative_group or human_only(field)
            or outside_applicant_section(field) or job.get('posting_flag')
            or clean_posting(field.label + ' ' + field.description)[1]):
        return None
    q = normalize(field.label).rstrip('?.: ')
    context = question_context(field).rstrip('. …')
    if context in ('select', 'choose one'):
        context = ''
    if (question_category(q) not in ('qualification', 'preference')
            or field.type in ('single_select', 'multi_select') and not field.options
            or field.section in ('Employment', 'Education', 'Experience')
            or re.search(r'\b(?:our|here|above|below|previous answer|if yes|if no|if applicable)\b', q + ' ' + context)
            or re.search(r'\b(?:consent|agree|certify|acknowledge|confirm|this role|this position|this job|'
                         r'current employer|references?|phone number|email address|contact information)\b', q + ' ' + context)
            or not re.search(r'\b(?:experience|proficien\w*|gpa|post[ -]graduate|address type|'
                             r'(?:platforms|tools|products) (?:have )?you (?:have )?(?:administered|deployed|managed|implemented)|'
                             r'you taught|tool or app|technical teams|customer implementation|employee|employed)\b', q)):
        return None
    if prohibits_writing(job.get('description') or '', [field.label, field.description]):
        return None
    employer = normalize(job['company'])
    scoped = company_context(q + ' ' + context, employer) or re.search(r'\b(?:employee|employed)\b', q)
    options = sorted(normalize(o.label) for o in field.options if o.value)
    if field.type == 'boolean':
        options = ['no', 'yes']
    kind = 'multiple' if field.type == 'multi_select' else 'choice' if options else 'text'
    identity = (employer if scoped else '', local_fact_key(field, job) or q, context, kind, *options)
    return QUALIFICATION_PREFIX + answer_key('\n'.join(identity))


def response_key(field, job, *, legacy=False):
    """Share a profile response only within the deck's existing reuse boundaries."""
    if (not legacy and linkedin_question(field) and not applicant_prompt(field).description and not field.survey
            and not field.file_upload and not field.alternative_group and not outside_applicant_section(field)
            and not human_only(field) and not job.get('posting_flag')):
        return LINKEDIN_KEY
    if field.type in ('number', 'date') and not legacy:
        base = response_key(field.model_copy(update={'type': 'text'}), job)
        if base:
            return 'application.response.' + field.type + '-' + answer_key(base)
        return None
    if (field.type not in ('text', 'textarea', 'boolean', 'single_select') or field.alternative_group
            or human_only(field) or question_category(field.label) in ('consent', 'legal', 'salary', 'demographic')):
        return None
    label = normalize(field.label).rstrip('?.: ')
    if '+' in label or '#' in label:
        label = label.replace('+', ' plus ').replace('#', ' sharp ')
        field = field.model_copy(update={'label': label})
    key = memory_key(field, job['company'], requisition_key(job), reuse_eligibility=False)
    if not key or job.get('posting_flag') or clean_posting(field.label + ' ' + field.description)[1]:
        return None
    if (not legacy and not field.description and not field.section and key == label_key(label)
            and (fact := question_family(label)) and fact.topic in {
                'notice', 'preferred name', 'GRE', 'education', 'degree', 'license', 'driving',
                'car', 'vehicle', 'transportation', 'offers', 'offer deadline', 'GPA', 'employment', 'familiarity'}):
        key = answer_key('confirmed-v1\n' + '\n'.join(astuple(fact)))
    if field.type in ('boolean', 'single_select'):
        options = ['yes', 'no'] if field.type == 'boolean' else [normalize(o.label) for o in field.options if o.value]
        key = answer_key(key + '\n' + '\n'.join(sorted(options)))
        return 'application.response.choice-' + key
    if (profile_label(label) or re.match(r'^(?:if |link to|please provide visa)', label)
            or re.search(r'\b(?:resume|résumé|email|phone|pronoun|url|referrer|post-government|portfolio|twitter)\b', label)
            or prohibits_writing(job.get('description') or '', [field.label, field.description])):
        return None
    return 'application.response.text-' + key


def scoped_response_key(field, job, key):
    requisition = requisition_key(job)
    if key and requisition:
        return 'application.response.scoped-' + answer_key(requisition_answer_key(field, job['company'], requisition) + key)


def response_storage_key(field, job, key, text, quote):
    if key and key.startswith(QUALIFICATION_PREFIX):
        if field.type in ('text', 'textarea') and company_context(text, job['company'], answer=True):
            return None
        return key
    if key in (LINKEDIN_KEY, BIRTH_KEY):
        return key
    if field.type in ('text', 'textarea', 'single_select') and (
            company_context(text, job['company'], answer=True) or company_context(quote, job['company'], answer=True)):
        return scoped_response_key(field, job, key)
    if key and (not text or fact_value(field, job, text)):
        return fact_key(field, job, key) or key
    return key


def record_card_edit(db, scope, card, field, value, stamp):
    if field.file_upload or field.type == 'file' or cover_field(field):
        return
    labels = {option.value: option.label for option in field.options}
    choices = value if isinstance(value, list) else [value]
    text = '\n'.join(labels.get(item, item) for item in choices if item)
    job = card['job']
    reference = f"finder-{card['finder_id']}/{field.id}"
    key = intake_key(field, job, response_key(field, job))
    key = response_storage_key(field, job, key, text, text)
    if not key or text and not valid_value(field, text):
        record = dict(finder_id=card['finder_id'], field_id=field.id, question=field.label,
                      source_kind='card_edit', source_ref=reference, quote=text, value=value)
        _write(db, scope, 'card_answer', f"{reference}/{card['version']}", record, stamp)
        return
    _replace(db, scope, dict(category=key.split('.', 1)[0], key=key, value=text or None,
                             source_kind='card_edit', source_ref=reference, quote=text,
                             status='active' if text else 'declined', confidence=1.0), stamp)


def response_draft(field, fact):
    if fact['key'] == LINKEDIN_KEY and valid_value(field, fact['value']):
        return Answer(value=fact['value'], source='profile.linkedin_url', needs_review=False,
                      reason='Matched your saved LinkedIn URL.', evidence=[fact])
    if fact['key'] == OFFICE_KEY and fact['value'] != 'Yes':
        return None
    if value := remembered_choice(field, fact['value']):
        citation = {k: fact[k] for k in ('id', 'source_kind', 'source_ref', 'key')}
        observation = fact['key'].startswith(FACT_PREFIX)
        if fact['source_kind'] == 'interview' and not observation:
            citation['original_question'] = fact['source_ref']
        if observation:
            citation['quote'] = fact['quote']
            return Answer(value=value, source='answer memory', needs_review=True,
                          reason='Matched a fact you saved for your profile.', evidence=[citation])
        reason = 'From your saved card edit.' if fact['source_kind'] == 'card_edit' else 'From your saved interview answer.'
        confirmed = fact['key'] == OFFICE_KEY or fact['key'].startswith(QUALIFICATION_PREFIX)
        return Answer(value=value, source='profile.response', needs_review=not confirmed, reason=reason,
                      evidence=[citation])


def confirmed_criteria(store, scope):
    confirmed = store.get(scope, 'settings', 'finder_profile')
    if not confirmed:
        return {}
    criteria = confirmed['criteria']
    return {
        'degree.held': criteria['degree']['held'],
        'employment_types': criteria.get('employment_types', []),
        'clearance.held': criteria['clearance']['held'],
        'clearance.will_obtain': criteria['clearance']['will_obtain'],
        'years.experience': criteria['years']['experience'],
        'work_authorization.status': criteria['work_authorization']['status'],
        'travel.cut_above': criteria['travel']['cut_above'],
    }


def deck_evidence(rows, profile, store=None, scope=None):
    if store:
        rows = [row for row in rows if row['scope'] == scope]
    evidence = draft_evidence(rows, profile)
    blocked = {row['key'] for row in rows if row['status'] in ('conflict', 'declined')}
    for row in rows:
        if row['key'].startswith('skills.') and row['key'] not in blocked and usable(row):
            evidence.setdefault('profile.skill.' + normalize(row['value']), []).append(row)
    if store:
        filename = profile_filename(store, scope)
        private = private_profile(store.app_path.parent / filename)
        for path, citations in private_evidence(private, profile, rows, filename).items():
            evidence.setdefault(path, citations)
        for path, sources in maintained_evidence(store, scope, facts=rows).items():
            if profile.get('answers', {}).get(path.removeprefix('profile.answers.')) == sources[0]['value']:
                evidence.setdefault(path, sources)
    # project_reviews fingerprints this mapping before deciding to skip refresh.
    if profile.get('answers'):
        evidence['confirmed_memory_version'] = CONFIRMED_MEMORY_VERSION
    evidence['responses'] = {r['key']: r for r in rows if r['key'].startswith('application.response.') and usable(r)}
    if store and evidence['responses']:
        by_id = {r['id']: r for r in rows}

        @cache
        def origin_job(card_id):
            card = store.get(scope, 'apply_card', card_id) if card_id else None
            return card['job'] if card else {}

        for key, row in evidence['responses'].items():
            job = origin_job(response_origin(row, by_id))
            if job and company_context(row['value'], job['company'], answer=True):
                evidence['responses'][key] = {**row, 'reuse_job': requisition_key(job)}
    evidence['answer_facts'] = {r['key']: r for r in rows if r['key'].startswith(FACT_PREFIX) and usable(r)}
    evidence['experience'] = [row for row in rows if usable(row) and row['key'].startswith('experience.')
                              and '.bullet.' in row['key'] and isinstance(row['value'], str)]
    evidence['work_history'] = [row for row in rows if usable(row) and row['key'].startswith('experience.')
                                and row['key'].endswith(('.company', '.title', '.start', '.end'))
                                and isinstance(row['value'], str)]
    evidence['certifications'] = [row for row in rows if usable(row) and row['key'].startswith('certifications.')]
    evidence['education'] = [row for row in rows if usable(row) and row['key'].startswith('education.')]
    if store and (criteria := confirmed_criteria(store, scope)):
        evidence['interview'] = criteria
    if store and (settings := store.get(scope, 'settings', 'finder_criteria')):
        evidence['criteria'] = settings.get('selections')
    return evidence


def open_invitation(field):
    return not field.required and bool(re.match(
        r'^(?:(?:optional|please)\W+)?(?:(?:is there )?anything else\b|additional (?:info(?:rmation)?|comments?|notes?)\b'
        r'|(?:message|note)(?: to (?:the )?hiring team)?[.?: ]*$)', normalize(field.label)))


def model_question(field, job, answer, *, from_notes=False):
    return (not answer.get('value') and not answer.get('source') and not job.get('posting_flag')
            and (from_notes or bool(job.get('description')) and not open_invitation(field))
            and narrative_question(field, job['company'], from_notes=from_notes)
            and not prohibits_writing(job.get('description') or '', [field.label, field.description]))


def narrative_question(field, company, *, from_notes=False):
    if (field.type not in ('text', 'textarea') or field.survey or field.file_upload or field.alternative_group
            or eligibility_question(field) or human_only(field) or cover_field(field) or clean_posting(field.label + ' ' + field.description)[1]):
        return False
    q = normalize(field.label).rstrip('?.: ')
    if (profile_label(q) or outside_applicant_section(field) or re.search(
                r"^(?:if (?:yes|so)\b)|\b(?:url|link to|hear (?:about|of)|referr(?:al|ed|er)|post-government employment|"
                r"you['’]re an ai tool|pronouns?|gender|ethnicity|race|disability|visa|sponsorship|work authorization|"
                r"citizenship|work permit|background check|salary|compensation|accommodations?|accessibility needs)\b", q)):
        return False
    if open_invitation(field):
        return True
    if from_notes and re.search(
            r'\b(?:describe|explain|elaborate|anything else|message to (?:the )?hiring team|'
            r'why are you|what do you do|what makes you|what would you|how would you)\b', q):
        return True
    if re.search(r'\b(?:biggest challenge|most proud of|exceptional (?:thing|performance)|hardest you|'
                 r'interest in ai|agentic (?:workflow|or)|how has ai|crm .+experience level|salesforce experience level)\b', q):
        return True
    if motivation_question(field, company) or re.search(
            r'\b(?:tell (?:us|me) (?:about|why|how)|describe your (?:work|experience|approach)|'
            r'what interests you|(?:share|give|provide) an example|how are you using them|'
            r'walk (?:us|me) through|(?:about|describe) a time you|(?:sentences?|words?) about your|'
            r'what (?:exceptional work|makes you (?:stand out|(?:a |the )?(?:strong|ideal|best|great|right) (?:candidate|fit)))|'
            r'why (?:should we hire you|(?:are|would) you (?:be )?(?:a |the )?(?:fit|right for))|'
            r'(?:favou?rite|proudest) (?:project|achievement|accomplishment|moment)|'
            r'how do you (?:use|approach|prioritize|handle|balance)|'
            r"(?:what|which).*? (?:problem|workflow|project|product) (?:have you|(?:that )?you(?:['’]ve| have))|"
            r'how (?:have|would|did) you|what (?:do|would|did) you (?:do|build|change|improve|try|choose)|'
            r'(?:hardest|most challenging|most complex|most difficult) (?:thing|project|problem|task)|'
            r'think of a (?:tool|project|time)|please list the specific .+ you have implemented)\b', q):
        return True
    if field.type == 'textarea' and re.search(
            r"\b(?:describe|explain|elaborate|give us an overview|share (?:your|a|an)|what would you"
            r"|why (?:do you want to|are you interested)|you['’]d (?:change|improve)|how you use)\b", q):
        return True
    return normalize(field.label) == PROJECT_OUTCOME_QUESTION or bool(re.search(
        r'^(?:any questions or comments$|anything else$|what motivates you\b|in your own words\b'
        r'|what (?:would|did) you\b'
        r'|how many documents (?:fit in|can you process in)\b|while .+nights and weekend.+type of environment)'
        r'|\b(?:career accomplishments|hardest problem|proud (?:to share|of)|most impactful thing|most impressive thing'
        r'|exceptional ability|something cool you.ve built|piece of work|biggest challenge|real-world problem'
        r'|most recent production software project|most complex product|fit for this role|good fit'
        r'|aligns with your strengths|strengths would you bring|additional information|personal note'
        r'|what did you (?:build|explore)|anything else (?:you want to share|worth sharing)'
        r'|what languages are you most comfortable coding in'
        r'|experience working with apis|experience working with healthcare|experience.*external customers'
        r'|years of experience do you have with ai/ml tools|which ai development tools have you used)\b'
        r'|\b(?:case|problem|time)\b.*\b(?:client|business team|production)\b'
        r'|\b(?:experience|working)\b.*\b(?:large data sets|sql, python|logs, metrics)\b', q))


def field_proposal(field, job, evidence):
    if field.survey or field.alternative_group or human_only(field) or cover_field(field) or eligibility_question(field):
        return None
    if job.get('posting_flag') or clean_posting(field.label)[1]:
        return None
    q = normalize(field.label).rstrip('?.: ')
    rows = evidence.get('experience', [])
    return (search_preference_answer(field, q, evidence.get('criteria'), job)
            or resume_screening_proposal(field, q, [*rows, *evidence.get('work_history', [])])
            or experience_proposal(field, q, rows))


def policy_answer(field, cfg):
    if cfg and (value := policy_read_confirmation(field)):
        if not cfg.confirm_policy_reading:
            return Answer(reason='Policy confirmations are off in your application settings.')
        return Answer(value=value, source='profile.confirm_policy_reading', needs_review=False,
                      reason='Your standing preference confirms reading and understanding policies.',
                      evidence=[dict(source_kind='standing_preference', source_ref='confirm_policy_reading', value=True)])


def acknowledgement_proposal(field):
    if (value := acknowledgement_yes(field)) is not None:
        return Answer(value=value, source='acknowledgement proposal', needs_review=True,
                      reason='Review the employer’s instructions before approving this acknowledgement.')
    return None


def salary_alignment_proposal(field, cfg):
    pay_only = re.fullmatch(
        r'(?:our compensation is standardized based on roles and responsibilities\. '
        r'this ensures equitable compensation and responsible stewardship of our resources\. )?'
        r'(?:as such, )?we do not negotiate compensation offers, and the salary for this role is '
        r'\$([\d,]+) or \$([\d,]+), depending on seniority\. please confirm that this aligns with your desired '
        r"salary expectations (?:&|and) that you['’]re comfortable to move forward\.?", normalize(field.label))
    if (cfg and cfg._private_salary_floor and cfg.salary_floor and field.type == 'single_select'
            and pay_only and min(amount(figure) for figure in pay_only.groups()) >= cfg.salary_floor
            and not human_only(field.model_copy(update={'label': '', 'options': []})) and not question_context(field)):
        matches = [option for option in field.options if option.value and re.fullmatch(
            r'yes, i understand the possible salary and that this is non.negotiable\. '
            r'i am still interested in moving forward with this process\.?', normalize(option.label))]
        if len(matches) == 1:
            return Answer(value=matches[0].value, source='salary proposal', needs_review=True,
                          reason='The posted amounts meet your saved minimum. Confirm that you want to proceed at this pay.')
    return None


def market_salary(job):
    """Rough annual midpoints for review. Level and city adjustments are heuristics."""
    title = normalize(job.get('title') or '')
    location = normalize(job.get('location') or '')
    if not title or label_country(location) not in ('', 'United States', 'Germany'):
        return None
    # Rounded occupation proxies from BLS Occupational Outlook Handbook (May 2025)
    # and Stepstone Gehalt (Germany, 2026). These are estimates, not posting facts.
    german = bool(re.search(r'\b(germany|munich|münchen|berlin|frankfurt|hamburg)\b', location))
    if re.search(r'\b(support|help desk|customer service)\b', title):
        base = 45_000 if german else 62_000
    elif re.search(r'\b(engineer|developer|architect)\b', title):
        base = 55_000 if german else 136_000
    elif re.search(r'\b(manager|consultant|project|program|product|pm)\b', title):
        base = 55_000 if german else 102_000
    else:
        base = 50_000 if german else 80_000
    level = f"{title} {job.get('site_seniority') or ''}".lower()
    years = job.get('experience_years_min') or 0
    if re.search(r'\b(director|vp|executive|principal|staff)\b', level):
        base *= 1.5
    elif re.search(r'\b(senior|sr|lead)\b', level) or years >= 5:
        base *= 1.25
    elif re.search(r'\b(junior|jr|intern|entry|associate|new grad)\b', level) or 0 < years <= 2:
        base *= .8
    if re.search(r'\b(new york|nyc|san francisco|bay area|seattle|boston|san jose)\b', location):
        base *= 1.15
    return round(base / 1000) * 1000, 'EUR' if german else 'USD'


def monthly_salary(field, annual):
    if not annual or field.survey or field.type not in ('text', 'textarea', 'number'):
        return
    question, count = re.subn(r'\bmonthly | per month\b', '', normalize(field.label).rstrip('?.: '))
    if count != 1:
        return
    match = re.fullmatch(
        r'(?:(?:what (?:is|are)|please (?:provide|enter|specify)) )?(?:your )?'
        r'(?:(?:desired|expected) (?:base )?salary|(?:base )?(?:salary|compensation) expectations?)'
        r'(?:\?? (?:in )?\(?([a-z]{3})(?: dollars)?\)?)?', question)
    currency = annual['currency']
    hints = {question_context(field), normalize(field.placeholder)} - {'', 'type your response'}
    whole = {'whole numbers only', 'digits only'}
    if not match or (match[1] and match[1].upper() != currency) or hints - whole - {currency.lower()}:
        return
    specified = match[1] or currency.lower() in hints
    monthly = annual['amount'] / 12
    if field.type == 'number' or hints & whole:
        if not specified:
            return
        value = str(round(monthly))
    else:
        value = f'{monthly:.2f}'.rstrip('0').rstrip('.')
    return Answer(value=value if specified else f'{value} {currency}', source='salary proposal',
                  reason=f"Divided your annual expectation of {annual['amount']:,} {currency} by 12. Check the monthly amount.")


def salary_answer(f, q, job, cfg, *, approved=False):
    blank = Answer(reason=(cfg.fallback_salary_text if cfg else '') or 'Confirm a salary expectation for this question.')
    context = ' '.join((q, question_context(f), normalize(f.placeholder)))
    if (f.type not in ('text', 'textarea', 'number') or outside_applicant_section(f)
            or not re.search(r'expect|desired|ideal|seeking|target|requested|looking for|requirement|hop(?:ing|e) for|preferred', context)
            or re.search(r'history|previous|(?:current|prior|past) (?:base |annual )?(?:salary|pay|compensation)|'
                         r'earned|comfortable|willing to accept', context)):
        return blank
    salary = posting_salary(job)
    band = re.search(rf'({AMOUNT})\s*(?:[-–—]|to)\s*(?:USD\s*)?[$€£]?\s*({AMOUNT})', salary, re.I)
    floor = (cfg.salary_floor or 0) if cfg else 0
    hourly = r'\b(?:hourly|hour|hr)\b'
    if re.search(r'\b(?:month(?:ly)?|week(?:ly)?|daily|per day)\b', context, re.I):
        return blank
    bounds = None
    minimum = bool(floor and re.search(r'\bminimu[mn]\b', q))
    fixed = re.fullmatch(rf'\$\s*({AMOUNT})', salary, re.I)
    if band or fixed:
        low, high = (amount(v) for v in band.groups()) if band else (amount(fixed[1]),) * 2
        if low <= 0 or high < low or re.search(r'\b(?:month(?:ly)?|week(?:ly)?)\b', salary, re.I):
            return blank
        currency = pay_currency(salary) or 'USD'
        if bool(re.search(hourly, salary, re.I)) != bool(re.search(hourly, context)):
            return blank
        if currency == 'USD' and not re.search(hourly, context):
            if high < floor:
                return Answer(reason='The advertised pay range is below your saved salary floor.')
            low = max(low, floor)
        if minimum and currency == 'USD' and not re.search(hourly, context):
            value = round(low)
        elif re.search(r'\bmaximum\b', q):
            value = round(high)
        else:
            value = round((low + high) / 2)
        if not low <= value <= high:
            return blank
        bounds = tuple(int(v) if v == int(v) else v for v in (low, high))
        reason = 'Used the advertised pay range: ' + salary
        source = 'standard answer'
    else:
        if re.search(hourly, context) or salary and re.search(r'\d', salary):
            return blank
        if minimum and pay_currency(context) in (None, 'USD') and label_country(job.get('location') or '') in ('', 'United States'):
            return Answer(value=str(floor), source='review draft', reason='Check your saved salary floor for this position.')
        if cfg and cfg._private_salary_range and (saved := estimated_salary(cfg)):
            value, currency = round(sum(saved) / 2), 'USD'
            bounds = saved
            reason = 'Used your saved fallback salary range because the posting listed no pay range.'
        elif estimate := market_salary(job):
            value, currency = estimate
            reason = f"Estimated annual base pay for {job['title']} using role, level and location."
        else:
            return blank
        if currency == 'USD' and value < floor:
            value = floor
            reason += ' Raised to your saved minimum.'
        if bounds is None and re.search(r'\brange\b', q) and f.type in ('text', 'textarea'):
            bounds = (max(floor if currency == 'USD' else 0, round(value * .9 / 1000) * 1000),
                      round(value * 1.1 / 1000) * 1000)
            reason += ' Proposed a range within about 10% of the estimate.'
        if re.search(r'\b(?:ote|variable|bonus|commission)\b', context):
            reason += ' Review variable pay separately.'
        source = 'salary estimate'
    if currency == 'ambiguous' or pay_currency(context) not in (None, currency):
        return blank
    if f.type in ('text', 'textarea') and not re.search(r'number only|numeric|digits only', context):
        proposed = None
        if re.search(r'\bbase\b', q) and re.search(r'\b(?:ote|on.target earnings)\b', q):
            if re.search(r'\b(?:ote|on.target earnings)\b', salary, re.I):
                proposed = (f'I’m targeting {currency} {value:,} in on-target earnings. '
                            'I’d like to discuss the base once I understand the split between fixed and variable pay.')
            else:
                proposed = (f'I’m targeting a base of {currency} {value:,}. My OTE target would depend on '
                            'whether the role includes an incentive plan and how it’s structured.')
        elif bounds and re.search(r'\brange\b', q):
            proposed = f'{currency} {bounds[0]:,}–{bounds[1]:,}'
        if proposed:
            return Answer(value=proposed, source='salary proposal', reason=reason, needs_review=True)
    return Answer(value=str(value), source=source, reason=f'{reason} ({currency})',
                  needs_review=not approved and not band)


def pay_currency(text):
    codes = set(re.findall(r'\b(?:USD|CAD|EUR|GBP|AUD|NZD|CHF|SGD|INR|JPY|CNY|MXN)\b', text.upper()))
    codes.update(code for symbol, code in (('€', 'EUR'), ('£', 'GBP')) if symbol in text)
    return next(iter(codes), None) if len(codes) <= 1 else 'ambiguous'


def interview_draft(field, job, evidence, memories):
    facts = evidence.get('answer_facts', {})
    responses = evidence.get('responses', {})
    if not (facts or responses) or not job.get('company'):
        return None
    key = response_key(field, job)
    identity = intake_key(field, job, key)
    if scoped := responses.get(scoped_response_key(field, job, identity)):
        return response_draft(field, scoped) if valid_value(field, scoped['value']) else None
    if responses and (shared := responses.get(qualification_key(field, job))):
        prior = memories.get(memory_key(field, job['company'], requisition_key(job))) if memories else None
        if (not prior and valid_value(field, shared['value'])
                and ('reuse_job' not in shared or shared['reuse_job'] == requisition_key(job))):
            return response_draft(field, shared)
    if not key:
        return None
    row = facts.get(fact_key(field, job, identity))
    if row and fact_value(field, job, row['value']) and valid_value(field, row['value']):
        if answer := response_draft(field, row):
            return answer
    row = (responses.get(identity) or responses.get(key)
           or responses.get(response_key(field, job, legacy=True)) or responses.get(shared_key(field, job, key)))
    if row and ('reuse_job' not in row or row['reuse_job'] == requisition_key(job)) and valid_value(field, row['value']):
        if memories:
            prior = memories.get(memory_key(field, job['company'], requisition_key(job)))
            if prior and (row['source_kind'] != 'card_edit' or row['updated_at'] <= prior['approved_at']):
                return None
        return response_draft(field, row)


def clearance_answer(field, interview, preferences):
    current = interview.get('clearance.held')
    ever = preferences.get('ever_held_clearance')
    if (ever is False and current not in (None, 'none') or field.file_upload or field.survey
            or outside_applicant_section(field) or human_only(field)
            or question_context(field).rstrip(' .…') not in ('', 'select', 'choose one')
            or field.type not in ('boolean', 'single_select', 'multi_select', 'text', 'textarea')):
        return None
    q = normalize(field.label).rstrip('?.: *')
    clearance = rf'(?:(?:{US}|government|federal|dod) )?(?:security )?clearance'
    active = rf'(?:(?:active|current|valid) )?{clearance}'
    history = re.fullmatch(rf'have you ever (?:had|held) (?:an? )?{clearance}', q)
    current_question = re.fullmatch(rf'do you (?:currently )?(?:hold|have|possess) (?:an? )?{active}', q)
    if (ever is False or current == 'none') and re.fullmatch(
            r'do you (?:currently )?(?:hold|have|possess) (?:an? )?(?:active |current |valid )?'
            r'(?:top secret(?:/sci)?|ts/sci|secret|confidential) clearance', q):
        current_question = True
    level = re.fullmatch(rf'(?:(?:what|which) (?:level of )?)?{active}(?:\(s\)|s| level| status)?'
                         r'(?: do you (?:currently )?(?:hold|have|possess))?', q)
    past_level = re.fullmatch(rf'if you have held a {clearance} in the past, what clearance level have you held', q)
    if not (current_question or history or level or past_level):
        return None
    if ever is False:
        if level or past_level:
            never = rf'(?:n/a ?[-–] ?)?(?:i )?(?:have )?never (?:held|had) (?:an? )?{clearance}'
            matches = [o for o in field.options if o.value and re.fullmatch(never, normalize(o.label).rstrip('.'))]
            if matches:
                if len(matches) != 1 or sum(o.value == matches[0].value for o in field.options) != 1:
                    return None
                value = [matches[0].value] if field.type == 'multi_select' else matches[0].value
                return standard(value, 'You said you have never held a security clearance.', 'profile.interview.ever_held_clearance')
        current = 'none'
    if past_level:
        return None
    if history:
        if type(ever) is not bool:
            return None
        labels = ['Yes' if ever else 'No']
    elif current == 'none':
        labels = ['No'] if current_question else ['None', 'No', 'No clearance', 'No security clearance', 'No active clearance']
    elif current_question and current in INTERVIEW_FIELDS['clearance.held']['options'] and current != 'public_trust':
        labels = ['Yes']
    elif level and current in INTERVIEW_FIELDS['clearance.held']['options']:
        labels = [INTERVIEW_FIELDS['clearance.held']['options'][current]]
    else:
        return None
    if field.options:
        allowed = set(map(normalize, labels))
        labels = [o.label for o in field.options if o.value and normalize(o.label) in allowed]
        if len(labels) != 1:
            return None
    if answer := remembered_choice(field, labels[0]):
        return standard(answer, 'Matched your security clearance answer in the interview.',
                        'profile.interview.ever_held_clearance' if history else 'profile.interview.clearance.held')


def confirmed_interview_answer(field, question, values, preferences=None):
    if 'clearance' in question and (answer := clearance_answer(field, values or {}, preferences or {})):
        return answer
    if not values or field.survey or human_only(field) or field.file_upload or outside_applicant_section(field):
        return None
    context = question_context(field).rstrip('. …')
    if field.type == 'single_select' and 'highest' in question:
        family = question_family(question.removeprefix('which of the following best describes your '))
        if (not family or family.topic not in ('degree', 'education') or family.intent != 'highest'
                or context.rstrip('?') not in ('', 'select', 'choose one', question)):
            return None
        degree = values.get('degree.held')
        if degree in ('associate', 'bachelor', 'master'):
            pattern = degree + r"(?:['’]?s)?(?: degree)?"
        elif degree == 'doctorate':
            pattern = r'doctor(?:al|ate)(?: degree)?'
        elif degree == 'none':
            pattern = 'no degree'
        else:
            return None
        labels = [o.label for o in field.options if re.fullmatch(pattern, normalize(o.label))]
        if len(labels) == 1 and (answer := _choice(field, labels[0])) is not None:
            return standard(answer, 'Confirmed in your career interview.', 'profile.interview.degree.held')
        return None
    if context not in ('', 'select', 'choose one'):
        return None
    if (field.type in ('single_select', 'multi_select') and values.get('employment_types')
            and re.fullmatch(r'(?:which|what) (?:types? of employment|employment types?) are you '
                             r'(?:seeking|looking for|interested in)', question)):
        wanted = set(values['employment_types'])
        labels = [o.label for o in field.options if normalize(o.label).replace('-', '_').replace(' ', '_') in wanted]
        if labels and (answer := _choice(field, '\n'.join(labels))):
            return standard(answer, 'Matched the employment types you selected.', 'profile.interview.employment_types')
        return None
    if US_CITIZEN_QUESTION.fullmatch(question):
        question = 'are you a us citizen'
    if re.fullmatch(r"(?:do you (?:have|hold|possess)|have you (?:earned|completed|obtained)) "
                    r"(?:at least )?a bachelor(?:['’]?s)? degree(?: or higher)?", question):
        if values.get('degree.held') == 'bachelor' and (answer := _choice(field, 'Yes')) is not None:
            return standard(answer, 'Confirmed in your career interview.', 'profile.interview.degree.held')
        return None
    key = {
        'degree': 'degree.held',
        'what is your highest degree': 'degree.held',
        'highest level of education': 'degree.held',
        'are you willing to obtain a security clearance': 'clearance.will_obtain',
        'this role involves travel to customer sites - what level of travel are you comfortable with': 'travel.cut_above',
        'what percentage of travel are you available for': 'travel.cut_above',
        'how many years of relevant experience do you have': 'years.experience',
        'how many years of experience do you have': 'years.experience',
        'years of experience': 'years.experience',
        'are you a us citizen': 'work_authorization.status',
        'are you a u.s. citizen': 'work_authorization.status',
    }.get(question)
    travel = re.fullmatch(r'(?:can you|are you willing to) travel up to (\d{1,2}|100)\s*%', question)
    if travel:
        key = 'travel.cut_above'
    if key not in values:
        return None
    value = values[key]
    if key == 'travel.cut_above':
        maximum = int(value.split('_')[1])
        if travel:
            value = maximum >= int(travel[1])
        else:
            value = str(maximum) if field.type == 'number' else f'{maximum}%'
    elif key == 'work_authorization.status':
        if value not in ('us_citizen', 'us_permanent_resident'):
            return None
        value = value == 'us_citizen'
    if isinstance(value, bool):
        label = 'Yes' if value else 'No'
    else:
        label = INTERVIEW_FIELDS[key]['options'].get(value, str(value))
    if (answer := _choice(field, label)) is not None:
        if travel:
            return Answer(value=answer, source='profile.interview.' + key, needs_review=True,
                          reason=f'Confirm this trip frequency against your {maximum}% travel limit.')
        return standard(answer, 'Confirmed in your career interview.', 'profile.interview.' + key)


def from_candidate_facts(field, job, profile, cfg, evidence, memories, ats, country, *, authorized=False, ai=False):
    q = normalize(field.label).rstrip('?.: ')
    if saved := interview_draft(field, job, evidence, memories):
        return saved
    if ai and not job.get('posting_flag') and (answer := confirmed_interview_answer(
            field, q, evidence.get('interview'), profile.get('answer_preferences'))):
        return answer
    if target := _salary(q, field, profile):
        source, value = target
        if (picked := _choice(field, value)) is not None:
            return standard(picked, 'Based on your expected salary.', source)
    if cfg and (prior := previous_employer_answer(field, job['company'], profile, cfg, evidence.get('work_history', []))):
        return prior
    if not field.survey and not human_only(field) and not outside_applicant_section(field):
        if school := ashby_education_answer(field, evidence.get('education', [])):
            return school
        if field.type in ('text', 'date', 'textarea') and (start := start_date_answer(field, q, profile)):
            return start
        if ai and (school := education_answer(field, q, evidence.get('education', []))):
            return school
    if (ai and field.type == 'single_select' and 'available to start' in q
            and question_context(field).rstrip('. …') in ('', 'select', 'choose one')):
        return start_date_answer(field, q, profile)
    interview = evidence.get('interview') if not job.get('posting_flag') else None
    if status := us_work_status(field, q, profile, cfg, country, interview):
        return status
    if ai:
        if (not field.survey and not outside_applicant_section(field) and not human_only(field)
                and question_context(field).rstrip(' .…') in ('', 'choose one', 'select')
                and (residence := residence_answer(field, q, profile, evidence.get('criteria') or {}, job))):
            return residence
        if question_category(q) == 'salary' or question_category(question_context(field)) == 'salary':
            return salary_answer(field, q, job, cfg, approved=authorized and ats == 'workday')
        return None
    field = applicant_prompt(field)
    q = normalize(field.label).rstrip('?.: ')
    if not job.get('posting_flag') and (answer := candidate_answer(field, profile, evidence)):
        return answer
    if not job.get('posting_flag') and (answer := confirmed_interview_answer(
            field, q, evidence.get('interview'), profile.get('answer_preferences'))):
        if field.type == 'text' and answer.source == 'profile.interview.degree.held':
            school = education_answer(field, q, evidence.get('education', []))
            if school and normalize(school.value).startswith(evidence["interview"]["degree.held"]):
                return school
        return answer
    if (not job.get('posting_flag') and not field.survey and not human_only(field)
            and (answer := screening_answer(field, q, question_context(field), profile, evidence, job))):
        return answer
    if (country == 'United States' and country_name(profile.get('country') or '') == 'United States'
            and (state := normalize(profile.get('state') or '')) and state not in ('mt', 'montana')
            and 'work and reside from one of' in q and 'approved locations' in q
            and 'for the duration of your employment' in q):
        if (value := _choice(field, 'Yes (located in the U.S. and not located in Montana)')) is not None:
            return Answer(value=value, source='workplace proposal',
                          reason='Your current residence matches the offered US location. Confirm you can remain in an approved location.')
    if (cfg and not job.get('posting_flag') and not field.survey and not human_only(field)
            and field.type in ('boolean', 'single_select') and question_context(field).rstrip('. …') in ('', 'select', 'choose one')
            and re.fullmatch(r'do you (?:currently )?(?:hold|have|possess) (?:an? )?pmp(?: certification)? '
                             r'or (?:an? )?equivalent (?:project management )?certification', q)):
        certified = cfg.project_management_certified
        if certified is None and any(re.fullmatch(r'(?:pmp|project management professional(?: \(pmp\))?)',
                                                 normalize(row['value'])) for row in evidence.get('certifications', [])):
            certified = True
        if certified is not None and (value := _choice(field, 'Yes' if certified else 'No')) is not None:
            return standard(value, 'Matched your project management certification status.', 'profile.project_management_certified')
    general_minimum = re.fullmatch(
        r'do you have (?:at least |a minimum of )?(\d+)\+? years? (?:of )?(?:total |professional |work )?experience', q)
    specialist_minimum = re.fullmatch(
        r'do you have at least (\d+) years of csm experience at a company that sells a saas product'
        r'\? if not, please consider applying to our high touch csm role\.?', q) or re.fullmatch(
        r'do you have (\d+)\+ years of experience in solutions consulting, sales engineering, solutions architecture, '
        r'or similar customer-facing roles, focusing on implementing business saas solutions and utilizing apis within the financial sector',
        q) or re.fullmatch(
        r'have you spent at least (\d+) years in a customer-facing technical role \(in cybersecurity and/or dev tools\)', q)
    post_graduation_range = (
        field.type == 'single_select' and q == 'how many years of industry experience do you have'
        and question_context(field) == "exclude internships or personal projects. include jobs you've held after graduating university."
    )
    minimum = general_minimum or specialist_minimum
    if cfg and (minimum or post_graduation_range):
        saved = matching_rule('how many years of experience do you have', cfg.standard_answers[:cfg._private_rule_count])
        if saved and (years := re.fullmatch(r'\d+', saved.answer or '')):
            if post_graduation_range:
                return experience_range_proposal(field, int(years[0]))
            has_years = int(years[0]) >= int(minimum[1])
            if (general_minimum or not has_years) and (value := _choice(field, 'Yes' if has_years else 'No')) is not None:
                return standard(value, 'Matched the total years of experience in your saved profile.', 'profile.experience_years')
    if (general_minimum or q in ('years of experience', 'how many years of experience do you have')) and (
            not job.get('posting_flag') and not field.survey and not human_only(field) and not outside_applicant_section(field)
            and question_context(field).rstrip('. …') in ('', 'select', 'choose one')):
        years = (evidence.get('interview') or {}).get('years.experience')
        source = 'career interview'
        if years is None:
            years = experience_years(history(evidence.get('work_history', []))[0])
            source = 'dated work history'
        if years is not None:
            text = ('Yes' if years >= int(general_minimum[1]) else 'No') if general_minimum else str(int(years))
            if (value := _choice(field, text)) is not None:
                return standard(value, f'Your {source} shows {years:g} years of experience.', 'profile.experience_years')
    if (field.type in ('text', 'textarea') and q in ('what is your current or more recent job title',
            'what is your current or most recent job title') and not profile.get('current_title') and profile.get('recent_company')):
        rows = evidence.get('work_history', [])
        companies = {row['key'].removesuffix('.company') for row in rows if row['key'].endswith('.company')
                     and normalize(row['value']) == normalize(profile['recent_company'])}
        titles = [row for row in rows if row['key'].endswith('.title') and row['key'].removesuffix('.title') in companies]
        if len(titles) == 1:
            title = titles[0]
            return Answer(value=f"{title['value']}, {profile['recent_company']} (most recent role listed on my resume)",
                          source='work history proposal', needs_review=True,
                          reason='Confirm your current title if it differs from this resume entry.',
                          evidence=[{key: title[key] for key in ('id', 'quote', 'source_kind', 'source_ref') if key in title}])
    if q == 'which country do you intend to work from' and country_name(profile.get('country') or '') == 'United States':
        if (value := _choice(field, 'United States', country_options=True)) is not None:
            return Answer(value=value, source='workplace proposal', needs_review=True,
                          reason='Proposed the country in your profile. Confirm where you would work for this role.')
    if q in ('preferred name', 'preffered name') and profile.get('first_name'):
        if (value := _choice(field, profile['first_name'])) is not None:
            return Answer(value=value, source='profile.first_name', needs_review=True,
                          reason='Proposed the first name in your profile. Edit if you use a different preferred name.')
    return (education_answer(field, q, evidence.get('education', []))
            or start_date_answer(field, q, profile)
            or combined_eligibility_answer(field, q, job, profile, cfg, memories, ats, country)
            or (salary_answer(field, q, job, cfg, approved=authorized and ats == 'workday')
                if question_category(q) == 'salary' or question_category(question_context(field)) == 'salary'
                else None))


def posting_eligibility_proposal(field, form, job, memories, profile, cfg):
    countries = profile.get('work_countries') or []
    sites = {label_country(site) for site in form.locations} - {''}
    if (form.ats != 'workday' and not form.country and len(sites) > 1 and len(countries) == 1
            and (region := country_name(countries[0])) in sites
            and not any(f.options and re.search(r'\b(?:office|country|location)\b', normalize(f.label))
                        for f in form.fields if f != field)
            and eligibility_key(field, job['company'], region)):
        answer = resolve_screening_answer(field, job, memories, ats=form.ats, cfg=cfg, country=region,
                                          profile=profile, scoped_only=True)
        if answer and answer.value and not answer.needs_review:
            return answer.model_copy(update={'source': 'profile.screening',
                'reason': f'Your only intended work country, {region}, is among the advertised sites. ' + answer.reason})
    # A US Finder listing can resolve to a form shared by offices in more than
    # one country. Show the US answer for review, scoped to that listing.
    if (form.ats == 'workday' or not form.locations or form.country
            or label_country(job.get('location') or '') != 'United States'
            or label_country(form.locations[0]) != 'United States'
            or not any(label_country(site) not in ('', 'United States') for site in form.locations[1:])):
        return None
    region = 'United States'
    if not eligibility_key(field, job['company'], region):
        return None
    answer = resolve_screening_answer(field, job, memories, ats=form.ats, cfg=cfg, country=region, profile=profile)
    if answer and answer.value and not answer.needs_review:
        return answer.model_copy(update={'source': 'eligibility proposal', 'needs_review': True,
            'reason': 'Proposed for the US listing. The employer form is also used for positions in another country.'})
    return None


def selected_sponsorship_fields(form):
    """Pair adjacent employer controls that bind sponsorship to the selected country."""
    return {field.id: country for country, field in zip(form.fields, form.fields[1:])
            if country.section == field.section and country.type in ('text', 'location', 'single_select') and not country.survey
            and normalize(country.label).rstrip('?.: ') == 'which country do you intend to work from'
            and normalize(field.label).rstrip('?.: ').endswith('to work in this location')
            and eligibility_key(field, form.board, 'United States')} if form.ats != 'workday' else {}


def selected_country_label(field, answers):
    chosen = (answers.get(field.id) or {}).get('value')
    if isinstance(chosen, list):
        if len(chosen) != 1:
            return ''
        chosen, = chosen
    return next((option.label for option in field.options if option.value == chosen), '' if field.options else chosen)


def selected_sponsorship_country(form, field, answers):
    label = selected_country_label(field, answers)
    country = label_country(label) if isinstance(label, str) else ''
    countries = {posting_country(form), *(label_country(site) for site in form.locations)} - {''}
    return country if country in countries else ''


def resolve_selected_sponsorship(form, job, answers, profile, memories, *, edits=(), prior_countries=None):
    bound = selected_sponsorship_fields(form)
    # Several consecutive questions may point to the same country selection.
    # Bind them to what is on the card, including edits, on every refresh.
    selection = None
    for field in form.fields:
        if (field.type in ('single_select', 'multi_select') and not field.survey
                and normalize(field.label).rstrip('?.: ') in WORK_COUNTRY_QUESTIONS):
            selection = field
            continue
        reference = selection and _refers_to_selection(field.label, normalize(job['company']))
        if selection and selection.section == field.section and reference:
            bound[field.id] = selection
            field = field.model_copy(update={'label': reference.replace('_', ' ')})
        else:
            selection = None
        if not (country_field := bound.get(field.id)) or field.id in edits:
            continue
        country = selected_sponsorship_country(form, country_field, answers)
        selected = selected_country_label(country_field, answers)
        if (reference and not form.locations and not form.country
                and answers[country_field.id]['source'] == 'profile.work_countries'):
            country = label_country(selected)
        if (country and country_field.id not in edits and not answers[country_field.id]['needs_review']
                and answers[field.id]['source'] == 'profile.application.response.' + field_key(form, field, selected)):
            continue
        if (answers[field.id]['source'] == 'job_answer' and country_field.id not in edits
                and (prior_countries is None or prior_countries.get(field.id, country) == country)):
            continue
        if country_field.id in edits:
            answers[field.id] = Answer(reason='Confirm work eligibility after changing your selected country.').model_dump()
            continue
        answer = (resolve_screening_answer(field, job, memories, ats=form.ats, country=country, profile=profile,
                                           scoped_only=True) if country else None)
        if answer and answer.value and not answer.needs_review and answers[country_field.id]['needs_review']:
            answer = answer.model_copy(update={'source': 'eligibility proposal', 'needs_review': True,
                'reason': f'Proposed for the selected work country ({country}). Confirm both answers.'})
        answers[field.id] = (answer or Answer(reason='Confirm work eligibility for your selected work country.')).model_dump()


def visa_details_inapplicable(form, previous, answers, job, cfg):
    if not job or not confirmed_us_citizen(cfg) or eligibility_country(form, job) != 'United States':
        return False
    key = eligibility_key(previous, job['company'], 'United States')
    sponsorship = answers[previous.id]
    if (not key or key != 'visa_sponsorship:United States:both' or sponsorship['needs_review']
            or not sponsorship['value'] or sponsorship['value'] != eligibility_choice(previous, key, 'No')):
        return False
    for field in form.fields:
        answer = answers[field.id]
        if (answer['value'] and US_CITIZEN_LABEL.search(normalize(field.label))
                and answer['value'] != remembered_choice(field, 'Yes')):
            return False
    return True


def project_outcome_parent(form, index):
    field = form.fields[index]
    if not index or normalize(field.label).rstrip('?.: ') != PROJECT_OUTCOME_QUESTION.rstrip('?.: '):
        return None
    previous = form.fields[index - 1]
    if ('most impactful thing' in normalize(previous.label) and previous.type in ('text', 'textarea')
            and follow_up_in_same_section(previous, field) and not human_only(previous)):
        return previous
    return None


SOURCE_DETAIL = re.compile(
    r'if (?:you select(?:ed)? )?["“]?other[,”"]* (?:please )?'
    r'(?:provide (?:details(?: below)?|source)|share how you first learned about .+|specify(?: below)?)'
)


def source_detail_answer(parent, previous, job):
    if previous.get('source') != 'standard answer' or previous.get('needs_review'):
        return None
    selected = [o.label for o in parent.options if o.value and o.value == previous.get('value')]
    if len(selected) != 1 or normalize(selected[0]) not in ('other', 'other (free text option)'):
        return None
    text = parent.model_copy(update={'type': 'text', 'options': []})
    if board := discovery_answer(text, normalize(parent.label).rstrip('?.: '), job):
        return standard(board.value, board.reason, 'standing rule')


def resolve_follow_ups(form, answers, *, job=None, cfg=None):
    """Resolve text follow-ups from the answers they refer to."""
    parents = []
    for index, field in enumerate(form.fields):
        answer = answers.get(field.id, {})
        export_rule = export_control_follow_up(field)
        source_detail = field.type in ('text', 'textarea') and SOURCE_DETAIL.fullmatch(normalize(field.label).rstrip('?.: '))
        if (answer.get('source') in ('derived follow-up', 'export follow-up proposal')
                or source_detail and answer.get('source') == 'standing rule'
                or answer.get('source') == CHOICE_PROPOSAL and export_rule
                or answer.get('source') == 'answer memory' and adjacent_follow_up(field)):
            answer = answers[field.id] = Answer().model_dump()
        if answer.get('source') == 'model draft' and normalize(field.label) == PROJECT_OUTCOME_QUESTION:
            parent = project_outcome_parent(form, index)
            if not parent or answers[parent.id].get('source') != 'model draft':
                answers[field.id] = Answer(reason='Review the result for the project described above.').model_dump()
            continue
        if index and not answer.get('value') and answer.get('source') != 'job_answer' and (rule := conditional_na(field)):
            parent = form.fields[index - 1]
            previous = answers.get(parent.id, {})
            if (rule[1] != rule[2] and follow_up_in_same_section(parent, field)
                    and parent.type in ('single_select', 'boolean') and not previous.get('needs_review')
                    and previous.get('value') and previous['value'] == _choice(parent, rule[2].title())
                    and (choice := _choice(field, 'N/A'))):
                answers[field.id] = standard(choice, 'The preceding answer makes this question inapplicable.',
                                             'derived follow-up').model_dump()
            continue
        if index and not answer.get('value') and answer.get('source') != 'job_answer' and export_rule:
            prefix, parent_prompt, allowed = export_rule
            parent = form.fields[index - 1]
            previous = answers.get(parent.id, {})
            selected = [normalize(o.label) for o in parent.options if o.value and o.value == previous.get('value')]
            if (parent.type == 'single_select' and follow_up_in_same_section(parent, field) and not human_only(parent)
                    and normalize(parent.label).startswith(f'{prefix}: {parent_prompt}')
                    and previous.get('source') in ('job_answer', 'standard answer', 'derived follow-up',
                                                   'export status proposal', 'export follow-up proposal')
                    and len(selected) == 1 and selected[0] in allowed):
                choices = [o.value for o in field.options if o.value and normalize(o.label) == 'n/a']
                if len(choices) == 1 and sum(o.value == choices[0] for o in field.options) == 1:
                    if (previous.get('source') == 'export status proposal'
                            and EXPORT_ADDITIONAL_STATUS in normalize(field.label)):
                        answers[field.id] = Answer(
                            value=choices[0], source='export follow-up proposal',
                            reason='Your profile has no additional citizenship entry. The form asks for N/A if the previous answer is No. Review both.'
                        ).model_dump()
                    else:
                        answers[field.id] = standard(
                            choices[0], 'The employer instructs you to choose N/A for the previous answer.',
                            'derived follow-up').model_dump()
        q = normalize(field.label)
        if (field.required and field.type in ('text', 'textarea') and not answer.get('value')
                and answer.get('source') != 'job_answer' and parents and parents[-1] == form.fields[index - 1]
                and follow_up_in_same_section(parents[-1], field) and not human_only(field)
                and re.match(r'^if (?:["“]?yes["”]?,? what is the basis of your current employment authorization|'
                             r'you are currently on a visa sponsorship,? what type of visa)', q)
                and job and (key := eligibility_key(parents[-1], job['company'], eligibility_country(form, job)))
                and key.startswith('visa_sponsorship:') and key.endswith(':both')
                and not answers[parents[-1].id]['needs_review']
                and (negative := eligibility_choice(parents[-1], key, 'No'))
                and answers[parents[-1].id]['value'] == negative):
            answers[field.id] = standard('N/A', 'The preceding sponsorship answer is No.', 'derived follow-up').model_dump()
            continue
        if visa_details_follow_up(field):
            if (index and not answer.get('value') and answer.get('source') != 'job_answer'
                    and not question_context(field) and not human_only(field)
                    and follow_up_in_same_section(form.fields[index - 1], field)
                    and visa_details_inapplicable(form, form.fields[index - 1], answers, job, cfg)):
                answers[field.id] = standard('Not applicable', 'Your saved US citizenship and this form’s '
                                             'sponsorship answer make US visa details inapplicable.',
                                             'derived follow-up').model_dump()
            continue
        if field.type in ('boolean', 'single_select', 'multi_select'):
            parents.append(field)
        if (source_detail and parents and job and not answer.get('value') and answer.get('source') != 'job_answer'
                and not human_only(field) and not field.description and follow_up_in_same_section(parents[-1], field)):
            parent = parents[-1]
            if board := source_detail_answer(parent, answers.get(parent.id, {}), job):
                answers[field.id] = board.model_dump()
                continue
        if (field.required or field.type not in ('text', 'textarea') or answer.get('value')
                or answer.get('source') == 'job_answer' or not parents or human_only(field)):
            continue
        parent = parents[-1]
        if re.match(r'^if (?:you (?:were|selected)|referred).*\breferr', q):
            parent = next((f for f in reversed(parents) if re.match(
                r'(?:where|how) did you .*hear|were you referred', normalize(f.label))), None)
            if parent is None:
                continue
            excludes = r'^(?!no\b)' if re.match(r'were you referred', normalize(parent.label)) else r'referr'
            applies = True
        elif re.match(r'^if you selected [“"\x27]?other\b', q) or (
                SHORT_OTHER_FOLLOW_UP.fullmatch(q) and parent == form.fields[index - 1]
                and follow_up_in_same_section(parent, field)):
            excludes = r'\bother\b'
            applies = any(re.search(excludes, normalize(o.label)) for o in parent.options)
        elif re.match(r'^(?:please provide visa status|if you do require immigration support|if so,? please describe your current visa status)', q):
            parent = next((f for f in reversed(parents) if 'sponsor' in normalize(f.label)), parent)
            excludes = r'^(?!no\b)'
            applies = 'sponsor' in normalize(parent.label)
        elif re.match(r'^if yes\b', q):
            excludes = r'^(?!no\b)'
            applies = index > 0 and parent == form.fields[index - 1]
        else:
            continue
        previous = answers.get(parent.id, {})
        if not applies or not previous.get('value'):
            continue
        values = previous['value'] if isinstance(previous['value'], list) else [previous['value']]
        options = {o.value: o.label for o in parent.options}
        if SHORT_OTHER_FOLLOW_UP.fullmatch(q) and not set(values) <= options.keys():
            continue
        if all(not re.search(excludes, normalize(options.get(v, v))) for v in values):
            answers[field.id] = standard('Not applicable', 'The previous answer makes this follow-up inapplicable.',
                                         'derived follow-up').model_dump()


def blank_website(field, cfg):
    return (cfg and 'website' in cfg.model_fields_set and not cfg.website and not field.required
            and LABELS.get(normalize(field.label).rstrip('?.: ')) == 'website')


def review_question_ids(fields, answers, letter_field_ids=()):
    filled_groups = {f['alternative_group'] for f in fields
                     if f.get('alternative_group') and (answers.get(f['id']) or {}).get('value')}
    questions = []
    for field in fields:
        key = field['id']
        answer = answers.get(key) or {}
        if field['type'] == 'hidden' or (field.get('alternative_group') in filled_groups and not answer.get('value')):
            continue
        if not answer.get('value') and (field['required'] or field.get('file_upload') and answer.get('needs_review')):
            questions.append(key)
        elif (answer.get('value') and key not in letter_field_ids
              and (answer.get('needs_review') or answer.get('source') in ('standing rule', 'profile.interview'))):
            questions.append(key)
    return questions


def refresh_profile_answers(form, job, answers, load_candidate, *, memories=None, ai=False):
    """Fill matching blanks and reconcile saved private disclosures with the fill policy."""
    memories = memories or {}
    candidate = load_candidate()
    profile, cfg, evidence = candidate or ({}, None, {})
    country = eligibility_country(form, job)
    prior_countries = {key: selected_sponsorship_country(form, field, answers)
                       for key, field in selected_sponsorship_fields(form).items()}
    school_before = next((answers[field.id]['value'] for field in form.fields
                          if ashby_education_part(field) == 'school'), None)
    pending = []
    confirmed = {}
    if candidate and any(k.startswith(FORM_SOURCE) for k in evidence):
        confirmed = profile_draft(form, job, profile, {}, evidence).answers
    for field in form.fields:
        stored = answers.get(field.id) or {}
        if stored.get('source') in ('review draft', 'required draft') and status_dates(field):
            stored = answers[field.id] = Answer().model_dump()
        if stored.get('source') in ('job_answer', 'profile.ai', 'required draft'):
            continue
        if (candidate and stored.get('source') in CONTACT_SOURCES
                and (stored.get('evidence') or profile.get(stored['source'].removeprefix('profile.')))):
            stored = answers[field.id] = Answer().model_dump()
        if stored.get('source') == 'profile draft' and not any(
                current['id'] == cited['id'] and current['quote'] == cited['quote']
                for current in evidence.get('experience', []) for cited in stored.get('evidence', [])):
            stored = answers[field.id] = Answer().model_dump()
        if stored.get('source', '').startswith(FORM_SOURCE):
            stored = answers[field.id] = Answer().model_dump()
        if (confirmed and confirmed[field.id].source.startswith(FORM_SOURCE)
                and (not stored.get('value') or stored.get('needs_review'))):
            answers[field.id] = confirmed[field.id].model_dump()
            continue
        if stored.get('source') == 'profile.eeo.hispanic_or_latino' and not required_hispanic_disclosure(field):
            answer = (Answer(reason='This field requires a personal acknowledgement or consent on the employer form.')
                      if human_only(field) else survey_answer(field, {}, ats=form.ats))
            answers[field.id] = answer.model_dump()
        elif field.type not in ('hidden', 'unsupported', 'file') and not field.alternative_group:
            if policy := policy_answer(field, cfg):
                answers[field.id] = policy.model_dump()
                continue
            screen = screening_key(field, job['company'])
            if not screen and human_only(field):
                if proposal := salary_alignment_proposal(field, cfg) or acknowledgement_proposal(field):
                    answers[field.id] = proposal.model_dump()
                elif stored.get('value') and stored.get('source') != CHOICE_PROPOSAL:
                    answers[field.id] = Answer(
                        reason='This field requires a personal acknowledgement or consent on the employer form.').model_dump()
                continue
            source = stored.get('source', '')
            if (form.ats == 'greenhouse' and source == 'profile.education'
                    and education_list(field) == 'schools' and stored.get('value') == 'Other'):
                school = hosted_answer(field, profile, evidence.get('education', []))
                school.needs_review = True
                answers[field.id] = school.model_dump()
                continue
            if source == AGE_SOURCE:
                stored = answers[field.id] = Answer().model_dump()
            if cfg and (not stored.get('value') or source == CHOICE_PROPOSAL) and (
                    age := age_answer(field, cfg.date_of_birth,
                                      over_18=(profile.get('answer_preferences') or {}).get('over_18'))):
                answers[field.id] = age.model_dump()
                continue
            if (candidate
                    and (source in ('profile.response', 'workplace proposal', 'answer memory', 'experience draft') or not stored.get('value'))
                    and (saved := interview_draft(field, job, evidence, memories))):
                answers[field.id] = saved.model_dump()
                continue
            if source == 'answer memory':
                facts = evidence.get('answer_facts', {})
                if semantic_question(field, job) and any(
                        (fact := facts.get(c.get('key'))) and fact['id'] == c['id'] and fact_value(field, job, fact['value'])
                        for c in stored.get('evidence', [])):
                    continue
                stored = answers[field.id] = Answer().model_dump()
                source = ''
            if candidate and source == 'candidate memory':
                stored = answers[field.id] = Answer().model_dump()
            if candidate and source in ('saved_answer', 'memory conflict'):
                answers[field.id] = Answer().model_dump()
                pending.append(field)
                continue
            if ((not stored.get('value') or source in ('profile.full_name', CHOICE_PROPOSAL, 'workplace proposal'))
                    and memory_question(field, profile.get('answers', {}))):
                pending.append(field)
                continue
            if (source == 'profile.response'
                    or field.type in ('text', 'textarea') and source == 'experience draft'
                    or field.type in ('text', 'textarea') and source == 'workplace proposal'
                    and normalize(field.label).startswith('while ') and 'nights and weekend' in normalize(field.label)):
                stored = answers[field.id] = Answer().model_dump()
                source = ''
            label = normalize(field.label).rstrip('?.: ')
            citizen_source = (source == 'profile.citizenship' or
                              source == 'standard answer' and US_CITIZEN_LABEL.search(label) or
                              source in (CHOICE_PROPOSAL, 'eligibility proposal') and (
                                  label in ('what is your current right to work status',
                                            'which of the following statements describes your right to work status')
                                  or UNRESTRICTED_US.fullmatch(label)))
            if source == 'survey decline' or not stored.get('value'):
                if decline := text_survey_decline(field, cfg):
                    answers[field.id] = decline.model_dump()
                    continue
                if source == 'survey decline':
                    answers[field.id] = stored = Answer(reason='No unique decline option.').model_dump()
            if source == 'profile.previous_employers' or (source == 'answer memory' and
                    (screen or '').startswith('previous-employment:')):
                # Older cards treated absence from the profile list as a confirmed No.
                stored = answers[field.id] = Answer(
                    reason='Your profile does not confirm your work history with this employer.').model_dump()
            refresh_fact = (source == 'review draft' and re.search(NEEDS_AUTHORIZATION, label) or
                            automatic_salary(stored) or source.startswith(('profile.interview.', 'profile.work_authorization.', 'profile.visa_sponsorship.')) or
                            source in ('confirmed_equivalent', 'profile.screening', 'profile.has_restrictive_agreement',
                                       'profile.start_date', 'profile.work_authorization',
                                       'profile.us_work_without_sponsorship', 'profile.salary_expectation',
                                       'profile.street_address', 'profile.project_management_certified', 'profile.experience_years') or citizen_source or
                            source == 'profile.education' and (field.section != 'Education' or ashby_education_part(field)) or
                            source == 'answer memory' and _eligibility_scope(normalize(field.label), job['company']))
            is_eligibility = eligibility_key(contextual_eligibility(field, profile), job['company'],
                                             screening_country(field, country))
            if (stored.get('value') and not stored.get('needs_review')
                    and stored.get('source') not in ('answer memory', 'standard answer')
                    and not (is_eligibility or refresh_fact or screen)):
                continue
            if hispanic_or_latino_question(field.label) and not human_only(field) and candidate:
                answers[field.id] = survey_answer(field, profile, ats=form.ats).model_dump()
                continue
            answer = resolve_screening_answer(field, job, memories, ats=form.ats, cfg=cfg, country=country, profile=profile)
            if answer and (answer.source in ('answer memory', 'standard answer', 'eligibility proposal', 'workplace proposal',
                                             'source proposal')
                           or answer.value and (not stored.get('value') or is_eligibility)):
                answers[field.id] = answer.model_dump()
            elif candidate and not field.survey and (not stored.get('value') or refresh_fact or source == CHOICE_PROPOSAL) and (
                    fact := from_candidate_facts(field, job, profile, cfg, evidence, memories, form.ats, country, ai=ai)):
                answers[field.id] = fact.model_dump()
            elif not country and candidate and (proposal := posting_eligibility_proposal(field, form, job, memories, profile, cfg)):
                answers[field.id] = proposal.model_dump()
            elif (candidate and not stored.get('value') and form.ats == 'greenhouse'
                  and field.section == 'Education' and not education_list(field)):
                answers[field.id] = hosted_answer(field, profile, evidence.get('education', [])).model_dump()
            elif (is_eligibility or refresh_fact) and (candidate or source == 'answer memory' or citizen_source):
                answers[field.id] = Answer().model_dump()
                pending.append(field)
            elif not stored.get('value') and blank_website(field, cfg):
                answers[field.id] = standard(None, 'No website in your profile.', 'profile.website').model_dump()
            elif not stored.get('value') or source == 'experience draft' or (
                    source == 'letter template' and not cover_field(field)):
                if proposal := field_proposal(field, job, evidence):
                    answers[field.id] = proposal.model_dump()
                else:
                    if stored.get('value'):
                        answers[field.id] = Answer().model_dump()
                    pending.append(field)
    if pending and candidate:
        # An older card's selected work country can differ from a newly drafted one.
        drafted = profile_draft(form, job, profile, {}, evidence, use_drafted_country=False).answers
        for field in pending:
            answer = drafted[field.id]
            if answers.get(field.id, {}).get('value') and answer.source != 'saved_answer':
                continue
            if answer.source == 'memory conflict':
                answers[field.id] = answer.model_dump()
            elif answer.value and (answer.source.startswith('profile.') or answer.source in ('saved_answer', 'confirmed_equivalent')):
                answers[field.id] = answer.model_dump()
    if form.ats != 'workday':
        resolve_selected_sponsorship(form, job, answers, profile, memories, prior_countries=prior_countries)
        if candidate:
            reconcile_ashby_education(form, answers, evidence.get('education', []), previous_school=school_before)
        resolve_follow_ups(form, answers, job=job, cfg=cfg)


def draft_answers(store, scope, form, job, profile, files, cfg, education_facts=(), authorized=False):
    ai = bool(answer_provider(provider_settings(store.app_path.parent))) and not authorized
    rows = profile_facts(store, scope)
    facts = deck_evidence(rows, profile, store, scope)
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
        if policy := policy_answer(f, cfg):
            draft.answers[f.id] = policy
            continue
        if human_only(f) and not screening_key(f, job['company']):
            if not authorized and (proposal := salary_alignment_proposal(f, cfg)):
                draft.answers[f.id] = proposal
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
        if cfg and (age := age_answer(f, cfg.date_of_birth,
                                      over_18=(profile.get('answer_preferences') or {}).get('over_18'))):
            draft.answers[f.id] = age
            continue
        eligibility_age = age_requirement(f) or 'legal working age' in q
        if (f.survey or (category == 'demographic' and not eligibility_age)
                or (form.ats != 'workday' and hispanic_or_latino_question(f.label))):
            a = survey_answer(f, profile, ats=form.ats, cfg=cfg)
        elif a.source in ('saved_answer', 'memory conflict') or a.source.startswith(FORM_SOURCE):
            continue
        elif (resolved := resolve_screening_answer(f, job, memories, ats=form.ats, cfg=cfg, country=country,
                                                   profile=profile)) is not None:
            if (resolved.source == 'answer memory' and resolved.value
                    or resolved.source in ('workplace proposal', 'standard answer')
                    and OFFICE_KEY in facts.get('responses', {}) and office_preference(f)):
                resolved = interview_draft(f, job, facts, memories) or resolved
            a = resolved
        elif form.ats == 'greenhouse' and (f.raw_type == 'phone_country' or f.section == 'Education'):
            a = interview_draft(f, job, facts, memories) or hosted_answer(f, profile, education)
        elif (answer := from_candidate_facts(f, job, profile, cfg, facts, memories, form.ats,
                                            country, authorized=authorized, ai=ai)) is not None:
            a = answer
        elif not country and (proposal := posting_eligibility_proposal(f, form, job, memories, profile, cfg)):
            a = proposal
        elif a.value is None and blank_website(f, cfg):
            a = standard(None, 'No website in your profile.', 'profile.website')
        elif a.value is None and (proposal := field_proposal(f, job, facts)):
            questions.append(f)
            a = proposal
        draft.answers[f.id] = a
    if form.ats != 'workday':
        values = {key: answer.model_dump() for key, answer in draft.answers.items()}
        resolve_selected_sponsorship(form, job, values, profile, memories)
        reconcile_ashby_education(form, values, facts.get('education', []))
        resolve_follow_ups(form, values, job=job, cfg=cfg)
        draft.answers = {key: Answer.model_validate(value) for key, value in values.items()}
    return draft.answers, questions
