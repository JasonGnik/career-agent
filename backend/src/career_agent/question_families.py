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
from .semantic_questions import OTHER_SUBJECT, semantic_frame, skill_frame
from .question_concepts import (clearance_concept, common_label, legal_concept, personal_concept,
                                prior_employment, technical_experience, travel_concept)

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
    'first_name': r'(?:(?:legal )?(?:given|first)(?: \((?:given|first)\))? name(?: \((?:given|first)(?: name)?\))?|first/given name)',
    'last_name': r'(?:legal )?(?:(?:last|family) name(?: \((?:surname|family name)\))?|surname|last/family name)',
    'legal_name': r'(?:(?:full )?legal (?:full |first and last )?name|full name as (?:it )?appears on your (?:id|passport))',
    'preferred_first_name': r'preferred first name',
    'preferred_name': r'(?:preferred name(?: or nickname| \(if applicable\))?|nickname or preferred name|name you (?:prefer|go by))',
    'postal_code': r'(?:home |residential )?(?:zip|postal)(?: code)?',
    'name_pronunciation': r'(?:list your )?name pronunciation(?: so our team can address you correctly)?',
}
STORIES = {
    'behavioral.improvement': r'(?:describe|tell us about|give (?:us )?an example of) a (?:time (?:when )?you (?:improved|streamlined) a process|process you (?:improved|streamlined))',
    'behavioral.conflict': r'(?:describe|tell us about) a (?:time you resolved a conflict|conflict you resolved)',
    'behavioral.leadership': r'(?:describe|tell us about) a time (?:when )?you led a team',
    'experience.project': r'(?:describe|tell us about) a project you (?:built|created)',
}


def wording(text):
    """Strip form instructions, never qualifications or conditional clauses."""
    q = normalize(text).translate(str.maketrans("’–—‑", "'---")).rstrip(' *?:.')
    q = re.sub(r'\s*[\[(](?:required|optional|yes/no|select one|choose one)[\])]\s*$', '', q)
    q = common_label(q)
    q = re.sub(r'\s*[(\[]?(?:answer (?:with )?)?yes\s*(?:or|/)\s*no[)\]]?$', '', q).rstrip(' ?.:,-')
    q = re.sub(r'^(?:please |kindly )?(?:let us know|tell us|indicate|specify|confirm|state|select) '
               r'(?:whether|if) (?:or not )?(?=you )', '', q)
    q = re.sub(r'^you (have|are|were|will) ', r'\1 you ', q)
    q = re.sub(r'^(?:can|could|would) you (?:please )?(?:confirm|indicate|tell us) (?:whether|if) ', '', q)
    q = re.sub(r'^(?:at any (?:time|point)(?: in (?:the past|your career))?|in the past|previously),? '
               r'(have|were|did) you ', r'\1 you ever ', q)
    q = re.sub(r'\b(?:hands on|hands‐on|first hand)\b', lambda m: 'hands-on' if m[0].startswith('hands') else 'first-hand', q)
    q = re.sub(r"^(?:please|kindly)[,:]? ", "", q).rstrip(' *?:.')
    q = re.sub(r"^(?:could|can|would) you (?:please )?(?=tell|share|provide|indicate|specify)", "", q)
    q = re.sub(r"^(?:tell us|indicate|specify|state|confirm|let us know) (?:whether|if) you (are|have|need|require) ",
               lambda m: ('are you ' if m[1] == 'are' else 'do you ' + m[1] + ' '), q)
    q = re.sub(r"^(?:do you have) (?:you )?(?=ever |worked |used |been )", "have you ", q)
    return q.replace("what's ", "what is ").replace("who's ", "who is ").replace("you've ", "you have ")


def personal_field(q):
    label = re.sub(r'^(?:(?:what|who|which) is |(?:enter|list|provide|supply|give us|tell us|share|type|'
                   r'specify|indicate|select|choose|write|fill in|confirm|state(?! of )) )(?:the |your )?|^your ', '', q)
    label = re.sub(r'^(?:name of (?:your |the )?|the )(?=(?:current|present) (?:employer|company))', '', label)
    label = re.sub(r'\s*\((?:as (?:shown|it appears) on (?:your )?(?:id|passport)|legal)\)$', '', label)
    for name, pattern in IDENTITY.items():
        if re.fullmatch(pattern, label):
            return 'identity.' + name
    if re.fullmatch(r'(?:what |which )?name (?:would you like (?:us )?to (?:call you|use)|'
                    r'do you (?:prefer|go by|prefer to (?:go by|be called)))', label):
        return 'identity.preferred_name'
    for key, area in [('city', 'city'), ('state', 'state'), ('country', 'country'),
                      ('postal_code', r'(?:zip|postal)(?: code)?')]:
        if re.fullmatch(
                rf'(?:(?:in )?(?:which |what )?)?(?:(?:present|current|residential|home) )?{area}'
                r'(?: of (?:current |primary )?residence| (?:where |that |in which )?(?:do |are )?you '
                r'(?:(?:currently|presently) )?(?:live|reside|based|located|living|residing)(?: in)?(?: now| today)?'
                r'| (?:for|of) (?:your )?(?:current |home |residential )?(?:address|residence)| \(current\))?', label):
            return 'identity.' + key
    label = re.sub(r'\bpresent\b', 'current', label)
    if re.fullmatch(r'(?:current (?:company|employer|organization)(?: name)?|'
                    r'(?:employer|company)(?: name)? \(current\)|(?:where|who|what company|which company) '
                    r'(?:do|are) you currently (?:work|working|employed)(?: for| by| at)?)', label):
        return 'employment.current_company'
    if re.fullmatch(r'(?:current (?:job |professional |position )?(?:title|position|role)|'
                    r'(?:job )?title (?:at|with|of|in) (?:your )?current (?:employer|company|job|role|position))', label):
        return 'employment.current_title'
    return ''


def experience(q):
    # Preserve language punctuation and modifiers such as "professional" and "paid".
    skill = r'(?P<skill>[\w.+#-]+(?: [\w.+#-]+){0,4}?)'
    for pattern in (
        rf'(?:do you have|have you had|have you gained) (?:any )?(?:prior |previous |hands[- ]on )?experience (?:in |with |using |working with |working in |of using ){skill}',
        rf'have you (?:ever |previously )?(?:used|worked (?:with|in)|had hands[- ]on experience with) {skill}(?: before| in the past)?',
        rf'(?:experience (?:with|using|in)|hands[- ]on experience with) {skill}',
    ):
        if match := re.fullmatch(pattern, q):
            return 'experience.skill', dict(skill=match['skill'])
    duration = r'(?:how many |number of |total |how many total )?years?(?: of)?'
    for pattern in (
        rf'{duration} (?P<context>professional |work |paid )?experience (?:do you have )?(?:working )?(?:with|in|using) {skill}(?: do you have)?',
        rf'{duration} (?:have you|did you) (?:been )?(?:worked with|used|work with|use|working with|using) {skill}(?P<context> professionally| at work)?',
        rf'{duration} (?:of )?(?P<context>professional |work |paid )?{skill} experience(?: do you have)?',
        rf'{skill} (?P<context>professional |work |paid )?experience (?:in years|\(years\))',
    ):
        if match := re.fullmatch(pattern, q):
            context = (match['context'] or 'general').strip().removesuffix('ly')
            return 'experience.skill_duration', dict(skill=match['skill'], context=context, unit='years')
    if m := re.fullmatch(rf'{skill} experience', q):
        return 'experience.skill', dict(skill=m[1])
    return None


def travel(q):
    match = re.fullmatch(r'(?:are|would) you (?:be )?(willing and able|willing|able|open|comfortable) '
                         r'(?:to travel|to traveling|with travel(?:ing)?) (?:for )?'
                         r'(?:up to|at most|as much as|no more than|a maximum of) '
                         r'(?:(\d{1,3})\s*(?:%|percent)|((?:a|one) quarter|half|one half))'
                         r'(?: of (?:your |the )?(?:working |work )?time)?(?: for (?:work|this role))?', q)
    if match:
        limit = int(match[2]) if match[2] else 25 if 'quarter' in match[3] else 50
        if limit <= 100:
            return dict(kind=match[1], comparator='maximum', percent=str(limit))


def legal_assertion(q):
    """Parse explicit work countries and keep time periods distinct."""
    q = q.replace(',', '')
    region = r'(?:in|within) (?:the )?([a-z. ]+)'
    if m := re.fullmatch(
            r'(?:are you (?:currently |legally |lawfully )*(?:authori[sz]ed|permitted|eligible) to work'
            r'|can you (?:legally|lawfully) work|do you (?:currently )?have (?:the )?(?:legal )?'
            r'(?:right to work|authori[sz]ation to work|work authori[sz]ation)) '
            rf'(?:(?:legally|lawfully|currently) )?{region}', q):
        return 'work_authorized', re.sub(r' (?:today|currently|right now|now|at present)$', '', m[1]), 'now'
    period = r'now or (?:at any (?:point|time) )?in the future|now or later|currently or in the future|now|currently|today|in the future|at present'
    request = re.fullmatch(
        rf'(?:(?P<front>{period}) )?(?:will|do) you (?:(?P<early>{period}|(?:currently|now) or will you in the future) )?'
        r'(?:require|need) (?:(?:employment |work |immigration |employer )?visa |employer |immigration )?sponsorship'
        rf'(?: (?P<middle>{period}))? (?:to work |for employment |for work )?(?:in|within) (?:the )?'
        rf'(?P<region>[a-z. ]+?)(?: (?P<end>{period}))?', q)
    if request:
        periods = [request[k] for k in ('front','early','middle','end') if request[k]]
        if len(periods) == 1:
            wording = periods[0]
            timing = 'both' if ' or ' in wording else 'future' if 'future' in wording else 'now'
            return 'sponsorship', request['region'], timing


def classify(field, job, *, country='', hint=''):
    from .deck_answers import FULL_TIME_DEGREE_ENROLLMENT, question_context, requisition_key, screening_key

    q = wording(field.label)
    description = question_context(field)
    company = normalize(job.get('company', ''))
    options = sorted(normalize(o.label) for o in field.options if o.value)
    context = [normalize(field.section), description, field.alternative_group]
    binary = field.type == 'boolean' or field.type == 'single_select' and options == ['no', 'yes']
    contract = [field.type, options, context]
    requisition = digest([company, requisition_key(job)])

    def spec(family, *, scope='candidate', fact='', reusable=True, **slots):
        if reusable and context[0] in ('application', 'questions', 'personal information', 'basic info'):
            context[0] = ''
        if reusable and field.type == 'textarea' and not options:
            contract[0] = 'text'
        if reusable and binary:
            contract[:2] = ['boolean', []]
        key = digest([VERSION, family, scope, slots, contract])
        return QuestionSpec(family, slots, scope, field.type, key, fact, reusable)

    if (not q or field.raw_type == 'phone_country' or field.survey or field.file_upload or field.alternative_group or human_only(field)
            or field.type not in ('text', 'textarea', 'number', 'single_select', 'boolean')
            or question_category(q) in ('demographic', 'consent') or job.get('posting_flag')
            or clean_posting(field.label + ' ' + field.description)[1]):
        return spec('sensitive.personal', scope=requisition, reusable=False, label=q)

    def restricted(family='application.contextual'):
        return spec(family, scope=requisition, reusable=False, label=q, country=country)

    if OTHER_SUBJECT.search(context[0]) or OTHER_SUBJECT.search(q):
        return restricted()
    if (screen := screening_key(field, company)) and screen.startswith(FULL_TIME_DEGREE_ENROLLMENT + '\n'):
        context[1] = screen.partition('\n')[2]
        return spec('education.enrollment', attendance='full-time', degree='current')
    if description and re.fullmatch(r'(?:please )?(?:enter|provide|select|choose) (?:your answer|one|an option|yes or no)\.?', description):
        context[1] = description = ''
    if description:
        if q == 'name pronunciation' and re.fullmatch(
                r'please share the phonetic spelling of your name to help our team pronounce it correctly\.?', description):
            context[1] = ''
        else:
            return restricted()
    if re.search(r'\b(?:referr?er|referral|reference|emergency|dependent|previous|alternate|manager|supervisor|employer address|school)\b', context[0]):
        return restricted()

    if country == 'United States' and binary:
        if re.fullmatch(
                r'are you (?:currently )?(?:legally )?authori[sz]ed to work '
                r'(?:without (?:any )?restrictions? in (?:the )?(?:united states|u\.?s\.?)|'
                r'in (?:the )?(?:united states|u\.?s\.?) (?:for any employer )?without (?:any )?restrictions?)', q):
            # A two-option select and a checkbox encode the same assertion.
            if context[0] in ('', 'questions', 'application') or re.fullmatch(
                    r'please answer (?:carefully|thoroughly)(?: for the best chances of being considered)?', context[0]):
                context[0] = ''
            return spec('eligibility.unrestricted', scope=country, country=country.casefold(),
                        timing='now', restrictions='none')
        if re.fullmatch(r'(?:this (?:position|role) requires (?:us|u\.s\.|united states) citizenship\. '
                        r'do you meet (?:this|these) requirements?|are you a (?:us|u\.s\.|united states) citizen)', q):
            return spec('eligibility.citizenship', scope=country, country=country.casefold())
    if country and field.type == 'single_select' and q == 'what is your current right to work status':
        return spec('eligibility.immigration_status', scope=country, country=country.casefold(), timing='now')

    if key := personal_field(q) or personal_concept(q):
        if key == 'identity.name_pronunciation' and context[0] == 'name pronunciation':
            context[0] = ''
        slots = {'meaning': 'residence'} if key in ('identity.city', 'identity.state', 'identity.country') else {}
        return spec(key, fact=key.replace('employment.', 'application.'), **slots)

    if company and (prior_employment(q, company)
                    or screen and screen.startswith('previous-employment:') or re.fullmatch(
            r'(?:did you (?:ever |previously )?work (?:at|for)|were you (?:ever |previously )?employed by|'
            r'have you (?:ever )?(?:previously )?been an employee of|have you worked (?:at|for)) '
            rf'(?:{re.escape(company)}|our company|us)(?: previously| in the past| before)?', q)):
        return spec('employment.previous', scope='employer:' + company, employer=company)
    if policy := travel(q) or travel_concept(q):
        return spec('availability.travel', **policy)
    skill = skill_frame(q, field.type, hint) or experience(q)
    if not skill and field.type not in ('text', 'textarea'):
        skill = technical_experience(q)
    if skill:
        return spec(skill[0], **skill[1])
    if assertion := legal_concept(q, country) or legal_assertion(q):
        family, name, timing = assertion
        region = country_name(name).casefold()
        if not region or label_country(name).casefold() != region:
            return restricted()
        fact = 'application.work_authorization.' + region if family == 'work_authorized' else (
            'application.visa_sponsorship.' + region if timing == 'both' else '')
        return spec('eligibility.' + family, scope=region, country=region, timing=timing, fact=fact)
    clearance = clearance_concept(q)
    if clearance == 'held' or re.fullmatch(r'is your security clearance (?:currently )?active', q):
        return spec('eligibility.clearance_held', scope=country or requisition, clearance='security', status='active')
    if clearance == 'eligible':
        return spec('eligibility.clearance_eligible', scope=country or requisition, clearance='security')
    if frame := semantic_frame(q, company, country, field.type, hint):
        family = frame[0]
        if family == 'employment.previous':
            return spec(family, scope='employer:' + company, employer=company)
        if family.startswith('eligibility.clearance_'):
            slots = {'status': 'active'} if family.endswith('_held') else {}
            return spec(family, scope=frame[1], clearance='security', **slots)
        if family.startswith('eligibility.'):
            _, region, timing = frame
            fact = 'application.work_authorization.' + region if family == 'eligibility.work_authorized' else (
                'application.visa_sponsorship.' + region if timing == 'both' else '')
            return spec(family, scope=region, country=region, timing=timing, fact=fact)
        slots = {'meaning': 'residence'} if family in ('identity.city', 'identity.state', 'identity.country') else {}
        return spec(family, fact=family.replace('employment.', 'application.'), **slots)
    if re.search(r'\bclearance\b', q):
        return restricted('eligibility.clearance_context')
    label = re.sub(r'^(?:give|share|provide|describe|tell us about) (?:us )?an (?:example|instance) (?:of )?', 'describe ', q)
    label = re.sub(r'^(?:share|outline|explain|walk us through|talk about) ', 'describe ', label)
    label = re.sub(r'\b(?:instance|situation|occasion) (?:where|when) ', 'time ', label)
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


def canonical_response_key(field, job, *, country='', hint=''):
    from .deck_answers import prohibits_writing, response_key

    old = response_key(field, job)
    spec = classify(field, job, country=country, hint=hint)
    if spec.family == 'sensitive.personal':
        return None
    if spec.reusable and spec.family.startswith('eligibility.'):
        if spec.slots.get('country') and country_name(country).casefold() != spec.slots['country']:
            return None
        if field.type in ('single_select', 'boolean'):
            return 'application.response.choice-' + spec.question_key
    if field.type == 'number' and question_category(field.label) == 'qualification':
        return 'application.response.number-' + spec.question_key
    if (spec.reusable and field.type in ('text', 'textarea') and
            spec.family.startswith(('identity.', 'employment.current_', 'experience.skill', 'eligibility.'))):
        if not prohibits_writing(job.get('description') or '', [field.label, field.description]):
            return 'application.response.text-' + spec.question_key
    if not old:
        if field.type in ('text', 'textarea', 'single_select', 'boolean') and spec.family in (
                'compensation.minimum', 'compensation.expected', 'availability.start'):
            if not prohibits_writing(job.get('description') or '', [field.label, field.description]):
                kind = 'choice' if field.type in ('single_select', 'boolean') else 'text'
                return f'application.response.{kind}-' + spec.question_key
        return None
    if spec.reusable or spec.family != 'application.contextual' or field.section or re.search(
            r'\b(?:if yes|if no|above|anything else|other|your answer|that company|there|additional detail)\b',
            normalize(field.label)):
        return old.split('-', 1)[0] + '-' + spec.question_key
    return old
