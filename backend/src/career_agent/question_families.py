"""Only whole-control matches can authorize paraphrase reuse."""
from dataclasses import dataclass
import hashlib
import json
import re

from .application_judgment import normalize, question_category
from .ats_consent import human_only
from .ats_locations import label_country
from .posting_guard import clean_posting
from .profile_projection import country_name

VERSION = 1


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


@dataclass(frozen=True)
class QuestionSpec:
    family: str
    slots: dict[str, str]
    scope_key: str
    answer_type: str
    question_key: str
    fact_key: str = ''
    reusable: bool = False
    version: int = VERSION


IDENTITY = {
    'first_name': r'(?:legal )?(?:given|first) name',
    'last_name': r'(?:legal )?(?:(?:last|family) name|surname)',
    'legal_name': r'(?:full )?legal (?:full |first and last )?name',
    'preferred_first_name': r'preferred first name',
    'preferred_name': r'preferred name(?: or nickname| \(if applicable\))?',
    'postal_code': r'(?:home |residential )?(?:zip|postal)(?: code)?',
    'name_pronunciation': r'(?:list your )?name pronunciation(?: so our team can address you correctly)?',
}
EMPLOYMENT = {'current_company': r'current (?:company|employer)', 'current_title': r'current (?:job title|title|position)'}
STORIES = {
    'behavioral.improvement': r'(?:describe|tell us about|give (?:us )?an example of) a (?:time (?:when )?you (?:improved|streamlined) a process|process you (?:improved|streamlined))',
    'behavioral.conflict': r'(?:describe|tell us about) a (?:time you resolved a conflict|conflict you resolved)',
    'behavioral.leadership': r'(?:describe|tell us about) a time (?:when )?you led a team',
    'experience.project': r'(?:describe|tell us about) a project you (?:built|created)',
}
REGION = r'(?:the )?([a-z. ]+?)'
SKILL = r'([a-z.+#][a-z0-9.+#-]{0,40})'


def classify(field, job, *, country=''):
    from .deck_answers import FULL_TIME_DEGREE_ENROLLMENT, question_context, requisition_key, screening_key

    q = normalize(field.label).rstrip('?.: ')
    description = question_context(field)
    company = normalize(job.get('company', ''))
    options = sorted(normalize(o.label) for o in field.options if o.value)
    context = [normalize(field.section), description, field.alternative_group]
    contract = [field.type, options, context]
    requisition = digest([company, requisition_key(job)])

    def spec(family, *, scope='candidate', fact='', reusable=True, **slots):
        key = digest([VERSION, family, scope, slots, contract])
        return QuestionSpec(family, slots, scope, field.type, key, fact, reusable)

    if (not q or field.survey or field.file_upload or field.alternative_group or human_only(field)
            or field.type not in ('text', 'textarea', 'number', 'single_select', 'boolean')
            or question_category(q) in ('demographic', 'consent') or job.get('posting_flag')
            or clean_posting(field.label + ' ' + field.description)[1]):
        return spec('sensitive.personal', scope=requisition, reusable=False, label=q)

    def restricted(family='application.contextual'):
        return spec(family, scope=requisition, reusable=False, label=q, country=country)

    if (screen := screening_key(field, company)) and screen.startswith(FULL_TIME_DEGREE_ENROLLMENT + '\n'):
        context[1] = screen.partition('\n')[2]
        return spec('education.enrollment', attendance='full-time', degree='current')
    if description:
        if q == 'name pronunciation' and re.fullmatch(
                r'please share the phonetic spelling of your name to help our team pronounce it correctly\.?', description):
            context[1] = ''
        else:
            return restricted()
    if re.search(r'\b(?:referr?er|referral|reference|emergency|dependent|previous|alternate|manager|supervisor|employer address|school)\b', context[0]):
        return restricted()

    binary = field.type == 'boolean' or field.type == 'single_select' and options == ['no', 'yes']
    if country == 'United States' and binary:
        if re.fullmatch(
                r'are you (?:currently )?(?:legally )?authori[sz]ed to work '
                r'(?:without (?:any )?restrictions? in (?:the )?(?:united states|u\.?s\.?)|'
                r'in (?:the )?(?:united states|u\.?s\.?) (?:for any employer )?without (?:any )?restrictions?)', q):
            # A two-option select and a checkbox encode the same assertion.
            if context[0] in ('', 'questions', 'application') or re.fullmatch(
                    r'please answer (?:carefully|thoroughly)(?: for the best chances of being considered)?', context[0]):
                contract[:] = ['yes-no']
            return spec('eligibility.unrestricted', scope=country, country=country.casefold(),
                        timing='now', restrictions='none')
        if re.fullmatch(r'(?:this (?:position|role) requires (?:us|u\.s\.|united states) citizenship\. '
                        r'do you meet (?:this|these) requirements?|are you a (?:us|u\.s\.|united states) citizen)', q):
            return spec('eligibility.citizenship', scope=country, country=country.casefold())
    if country and field.type == 'single_select' and q == 'what is your current right to work status':
        return spec('eligibility.immigration_status', scope=country, country=country.casefold(), timing='now')

    label = re.sub(r'^(?:please )?(?:(?:what|who) is your |(?:enter|select|provide) (?:your |the )?|your )?', '', q)
    for name, pattern in IDENTITY.items():
        if re.fullmatch(pattern, label):
            if name == 'name_pronunciation' and field.type in ('text', 'textarea'):
                contract[0] = 'text'
                if context[0] in ('personal information', 'name pronunciation', 'application'):
                    context[0] = ''
            return spec('identity.' + name, fact='identity.' + name)
    for name in ('city', 'state', 'country'):
        if re.fullmatch(rf'(?:(?:current |home |residential )?{name}(?: of residence)?|(?:what |which )?{name} (?:do you |where you )(?:currently )?(?:reside|live)(?: in)?)', label):
            return spec('identity.' + name, fact='identity.' + name, meaning='residence')
    for name, pattern in EMPLOYMENT.items():
        if re.fullmatch(pattern, label):
            return spec('employment.' + name, fact='application.' + name)

    if company and screen and screen.startswith('previous-employment:'):
        return spec('employment.previous', scope='employer:' + company, employer=company)
    if m := re.fullmatch(r'are you (willing and able|willing|able) to travel (?:up to|at most) (\d{1,3})\s*(?:%|percent)', q):
        if int(m[2]) <= 100:
            return spec('availability.travel', kind=m[1], comparator='maximum', percent=m[2])
    if m := re.fullmatch(rf'(?:do you have experience (?:working with|with|using)|have you used) {SKILL}', q):
        return spec('experience.skill', skill=m[1])
    if m := re.fullmatch(rf'(?:how many )?years of professional experience (?:do you have )?(?:with|using) {SKILL}(?: do you have)?', q):
        return spec('experience.skill_duration', skill=m[1], context='professional', unit='years')
    if m := re.fullmatch(rf'are you (?:currently )?(?:legally |lawfully )?(?:authori[sz]ed|permitted) to work (?:lawfully )?in {REGION}', q):
        region = country_name(m[1]).casefold()
        if not region or label_country(m[1]).casefold() != region:
            return restricted()
        return spec('eligibility.work_authorized', scope=region, country=region, timing='now',
                    fact='application.work_authorization.' + region)
    if m := re.fullmatch(rf'(do you now or will you in the future|will you now or in the future|do you currently|do you now|in the future will you|will you in the future|will you) (?:require|need) (?:visa )?sponsorship to work in {REGION}( in the future)?', q):
        if (m[1] == 'will you') != bool(m[3]):
            return restricted()
        timing = 'both' if ' or ' in m[1] else 'future' if 'future' in q else 'now'
        region = country_name(m[2]).casefold()
        if not region or label_country(m[2]).casefold() != region:
            return restricted()
        return spec('eligibility.sponsorship', scope=region, country=region, timing=timing,
                    fact='application.visa_sponsorship.' + region if timing == 'both' else '')
    if re.fullmatch(r'do you (?:currently (?:hold|have) a|(?:hold|have) an active) security clearance', q):
        return spec('eligibility.clearance_held', scope=country or requisition, clearance='security', status='active')
    if re.fullmatch(r'are you eligible (?:for|to (?:get|obtain)) (?:a )?security clearance', q):
        return spec('eligibility.clearance_eligible', scope=country or requisition, clearance='security')
    if re.search(r'\bclearance\b', q):
        return restricted('eligibility.clearance_context')
    for family, pattern in STORIES.items():
        if re.fullmatch(pattern, label):
            return spec(family)
    if re.search(r'\b(?:start date|notice period|available to start)\b', q):
        return restricted('availability.start')
    if re.search(r'\b(?:compensation|salary|pay)\b', q):
        return restricted('compensation.minimum' if 'minimum' in q else 'compensation.expected')
    if re.search(r'\b(?:referral|referred|hear about)\b', q):
        return restricted('application.referral')
    if 'why ' in q:
        return restricted('motivation.role' if 'role' in q else 'motivation.company')
    return restricted()


def canonical_response_key(field, job, *, country=''):
    from .deck_answers import response_key

    old = response_key(field, job)
    spec = classify(field, job, country=country)
    if spec.family in ('eligibility.unrestricted', 'eligibility.citizenship', 'eligibility.immigration_status'):
        return 'application.response.choice-' + spec.question_key
    if not old:
        return None
    if spec.family == 'sensitive.personal':
        return None
    if spec.reusable or spec.family != 'application.contextual' or field.section or re.search(
            r'\b(?:if yes|if no|above|anything else|other|your answer|that company|there|additional detail)\b',
            normalize(field.label)):
        return old.split('-', 1)[0] + '-' + spec.question_key
    return old
