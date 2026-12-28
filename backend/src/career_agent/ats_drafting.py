"""Draft from explicit facts and saved answers. Keep the evidence decision for each field."""
from collections import Counter
from collections.abc import Callable
from datetime import date
from html import unescape
import re
from urllib.parse import urlsplit

from pydantic import BaseModel, Field

from .application_judgment import confirmed_equivalent, eligibility_question, normalize, question_category
from .ats_consent import hispanic_or_latino_question, human_only, restrictive_agreement_answer
from .ats_locations import posting_country
from .ats_schema import ApplicationForm, FormField, coverage
from .confirmed_memory import RESIDENCE_COMPONENTS, question_family, confirmed_question, family_matches, residence_key
from .form_questions import PREFIX, field_key, follows_country
from .profile_import import STATE_ABBREVIATIONS, is_linkedin_profile
from .profile_projection import CONTACT_FIELDS, application_evidence, application_value, country_name, usable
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


APPLICANT_ALIASES = {
    'your electronic mail address': ('email', ('text', 'email')),
    'city where you live': ('city', ('text',)),
    'available to start': ('start date', ('text', 'date')),
    'if selected, when would you be available to start working': ('start date', ('text', 'date')),
}

LABELS = {
    'do you have a linkedin profile? please share below': 'linkedin_url',
    'what is your legal first and last name': 'full_name',
    'what is your ideal start date': 'start_date', 'ideal start date': 'start_date',
    'when are you available to start working with us': 'start_date',
    'what is the city and state where you currently reside': 'city_state',
    'zipcode': 'postal_code', 'zip': 'postal_code',
    'what is the zip code of your primary residence': 'postal_code',
    'phone / whatsapp': 'phone', 'phone/whatsapp': 'phone',
    'most recent employer': 'recent_company',
    'state/province/territory': 'state', '5 digit zip code': 'postal_code',
    'what is your state/ province': 'state', 'what is your country': 'country',
    'what is the name of your current or most recent employer': 'recent_company',
    'current (or most recent) company employed by': 'recent_company',
    'current (or most recent) title held': 'current_title', 'where have you most recently worked': 'recent_company',
    'name': 'full_name', 'full name': 'full_name', 'legal name': 'full_name', 'legal first and last name': 'full_name',
    'first and last name': 'full_name', 'first & last name': 'full_name', 'legal full name': 'full_name',
    'full legal name': 'full_name',
    'what is your legal name': 'full_name', 'confirm your email': 'email', 'confirm email': 'email',
    'confirm email address': 'email',
    'what is your current job title': 'current_title', 'most recent company': 'recent_company', 'most recent title': 'current_title',
    'what is the name of your current employer': 'current_company', 'who is your current employer': 'current_company',
    'what is your home zip code': 'postal_code', "what's your postal code": 'postal_code',
    'what country are you based in': 'country', 'what is your postal code': 'postal_code', 'what is your zip code': 'postal_code',
    'first name': 'first_name', 'legal first name': 'first_name',
    'last name': 'last_name', 'legal last name': 'last_name', 'email': 'email', 'email address': 'email',
    'phone': 'phone', 'phone number': 'phone', 'location': 'location', 'current location': 'location',
    'current city': 'city', 'what is your current city': 'city', 'what city do you currently live in': 'city',
    'current city/location': 'location', 'current city / location': 'location', 'current city and state': 'city_state',
    'please confirm your city and state': 'city_state', 'mobile number': 'phone',
    'what is your current location': 'location', 'where are you currently based': 'location',
    'where are you currently located': 'location', 'where do you currently reside': 'location',
    'where are you based': 'location', 'where are you based from today': 'location', 'where are you located': 'location',
    'what city do you currently reside in': 'city', 'location (city)': 'city',
    "linkedin profile (write n/a if you don't have one)": 'linkedin_url', 'city': 'city', 'state': 'state', 'country': 'country',
    'please select the country where you currently reside': 'country', 'current company': 'current_company',
    'what is your current company': 'current_company', 'current or most recent employer': 'recent_company',
    'who is your current or most recent employer': 'recent_company', 'what is your current position': 'current_title',
    'what is your current or more recent job title': 'current_title',
    'street address': 'street_address', 'address': 'street_address', 'zip code': 'postal_code', 'postal code': 'postal_code',
    'linkedin link': 'linkedin_url', 'linkedin profile': 'linkedin_url', 'linkedin url': 'linkedin_url', 'linkedin': 'linkedin_url', 'linked in': 'linkedin_url',
    'github url': 'github_url', 'github': 'github_url', 'github profile': 'github_url', 'github link': 'github_url',
    'github profile url': 'github_url', 'github profile or equivalent': 'github_url',
    'portfolio or github link': 'github_url',
    'portfolio url': 'portfolio_url', 'portfolio': 'portfolio_url', 'website': 'website', 'other website': 'website',
    'personal website': 'website', 'other website url': 'website', 'start date': 'start_date',
    'earliest start date': 'start_date', 'when can you start a new role': 'start_date',
    'when are you available to start': 'start_date', 'available start date': 'start_date',
    'availability to start': 'start_date', 'available from': 'start_date',
    'when is the earliest you can start full time': 'start_date',
    'when would you be able to start': 'start_date',
    'when would you be available to start': 'start_date', 'what is your earliest start date': 'start_date',
    'when is the earliest you would want to start working with us': 'start_date',
    'what date can you start by': 'start_date',
    'what is your earliest possible start date? or what is your notice period': 'start_date',
    'what is your notice period/when is the earliest you could start': 'start_date',
    'notice period / earliest possible start date': 'start_date',
    'are you open to relocation': 'willing_to_relocate', 'willing to relocate': 'willing_to_relocate',
    'when can you start': 'start_date', 'are you willing to relocate': 'willing_to_relocate',
    'please provide the name of your current (or most recent) company': 'recent_company',
    'current or most recent company': 'recent_company',
    'who is your current or previous employer': 'recent_company',
    'what is your current or previous job title': 'current_title', 'current job title': 'current_title',
    'notice period': 'notice_period', 'what is your notice period': 'notice_period',
    'how much notice do you need to give your current employer': 'notice_period',
    'please provide a link to your linkedin profile': 'linkedin_url', 'linkedin profile url': 'linkedin_url',
}


def profile_label(question):
    q = re.sub(r' \((?:optional|if applicable|if different|indicate n/a if you don.t have one)\)$', '', question)
    q = re.sub(r'^(?:(?:please )?(?:add|insert|provide|enter|share) |what is |links? to )?(?:your )?(?=(?:linked ?in|github)\b)', '', q).rstrip('.')
    if re.fullmatch(r'please select your current state of residence(?:\. select .+)?', q):
        return 'state'
    if q in ('preferred first name', 'preferred name', 'preferred name or nickname'):
        return 'first_name'
    if q == 'preferred full name':
        return 'full_name'
    if q == 'preferred last name':
        return 'last_name'
    return LABELS.get(q) or residence_key(q)
# Match a single disclosure topic. A gender choice cannot answer a question about
# pronouns, sexual orientation, or an employer's combined identity categories.
EEO_LABELS = {
    'gender': {'gender', 'gender identity', 'what best describes your gender', 'what is your gender identity',
               'what gender do you identify as', 'what gender do you identify with'},
    'race': {'race', 'what is your race'},
    'ethnicity': {'ethnicity', 'what is your ethnicity', 'i identify my ethnicity as', 'what best describes your ethnicity'},
    'hispanic_or_latino': {'hispanic or latino', 'are you hispanic or latino', 'hispanic/latino'},
    'disability': {'disability', 'disability status'},
    'veteran': {'veteran status', 'veteranstatus', 'protected veteran status'},
}
DECLINE_OPTIONS = {
    'decline', 'decline to answer', 'decline to self identify', 'decline to self-identify', 'i decline to answer',
    'i decline to self-identify for protected veteran status', 'prefer not to answer', 'prefer not to say',
    'i prefer not to answer', 'prefer not to disclose', 'choose not to disclose', "i don't wish to answer",
    'i do not want to answer', 'i do not wish to answer', 'i choose not to disclose',
    'i do not wish to self-identify', 'i prefer not to say',
}


def required_hispanic_disclosure(field):
    if (not field.required or field.type not in ('text', 'textarea', 'boolean', 'single_select', 'multi_select')
            or not hispanic_or_latino_question(field.label) or human_only(field)):
        return False
    choices = [normalize(o.label).strip(' .') for o in field.options if o.value]
    if field.type in ('single_select', 'multi_select') or choices:
        return sorted(choices) == ['no', 'yes']
    return True


JOB_LOCATIONS = {
    'country in which this position is based', 'country in which this position is located',
    'country you are applying', 'country you are applying to', 'country where the position is based',
    "country in which the job you're applying for is located", "country in which the job you are applying for is located",
    'country where the job is located', 'country where this role is based', 'this country', 'this location',
    'country where this job is located', 'country where the role is located', 'country where this role is located',
    'country in which this role is located', 'location where this job is posted', 'country where this position is located',
    'country where you are applying for this role', 'country that you are applying to', 'country where this role is advertised',
    'country for which you are applying', 'country for which you applied', 'country where you are applying',
    'location of the role', 'location of this role', 'country that this role is located in',
    'country that you are applying for the role', 'country you are applying for',
    'that country', 'that location', 'country where this job is based', 'the location of this role',
}

SPONSORSHIP_WHEN = (
    r'(?:will|do) you now or (?:will you )?(?:ever )?in the future|'
    r'do you currently or will you in the future|do you now or will you ever|'
    r'do you now or will you within the next \d+ months|will you now|will you in the future|'
    r'in the future will you|do you|will you|would you'
)
US = r'(?:u\.?s\.?(?:a\.?)?|united states(?: of america)?)'
US_VISA_EXAMPLES = re.compile(
    r'(?:e\.?g\.?|i\.?e\.?|including but not limited to|for example) '
    r'(?:(?:an h-?1b|h1b1|j-?[12]|f1|cpt|opt/stem opt|h4|e3|or other visa type|h-?1b(?: (?:visa )?status| visa| transfer)?|h1-b|f-?1 (?:cpt/opt|opt/cpt|cpt|opt|stem[- ]opt)'
    r'|opt/cpt|opt|e-3|tn(?: visa status)?|o-1|stem[- ]opt|visa) ?)+'
    r'(?:etc\.?|or other employment[- ]based immigration(?: case)?|or any immigration work authorization'
    r'(?: requiring a written submission from the company to a government agency(?: or educational institution)?)?)?')
ABBREVIATED_US_VISA_EXAMPLES = re.compile(r' \((?P<examples>h-?1b(?: (?:visa|opt|j-?1|f-?1|etc\.?))*)\)')


def eligibility_wording(question):
    text = question.translate(str.maketrans({'“': '"', '”': '"'})).replace(',', '').rstrip('?. ')
    text = re.sub(r'\s*\([\w ]+ sponsors immigration for some roles so we encourage you '
                  r'to still apply if you require sponsorship\.\)$', '', text)
    return text.rstrip('?. ')


def sponsorship_scope(question, employer, country):
    """Return the timeframe, work country and whether a positive answer needs detail."""
    question = eligibility_wording(question).removeprefix('sponsorship: ')
    question = question.replace('do you require sponsorship or will you require sponsorship in the future',
                                'do you now or will you in the future require sponsorship')
    question = question.replace('e.g..', 'e.g.').replace('you’re', "you're")
    question = re.sub(r'\bh1-b\b', 'h-1b', question)
    question = question.replace('opt-ead', 'opt').replace('h-1b visa work permit', 'h-1b visa')
    question = question.replace('or at a future date', 'or in the future')
    question = question.replace('anticipate needing', 'require').replace('do you or will you ', 'do you now or in the future ')
    question = question.replace(' to legally work ', ' to work ')
    question = question.replace('or visa transfer', 'or transfer').replace('in order to work in', 'to work in')
    question = question.replace(' to maintain work eligibility', '').replace(' to maintain or extend your current work authorization status', '')
    question = re.sub(r'^(?:visa )?sponsorship: ', '', question)
    question = re.sub(r'^do you (?P<action>(?:require|need) (?:visa )?sponsorship) or will you (?P=action) in the future\b',
                      r'do you now or will you in the future \g<action>', question)
    question = question.replace('either now or in the future', 'now or in the future')
    question = re.sub(r'\b(?:at )?any (?:point|time) in the future\b', 'in the future', question)
    question = re.sub(r'\? note: responding "yes" to this question will not preclude you from consideration for employment$', '', question)
    question = question.replace(' (including transfers)', '')
    question = re.sub(r'\? (?=\((?:e\.g|i\.e)\.)', ' ', question)
    if re.fullmatch(r'will you now or in the future require our company to sponsor file for or support '
                    r'an immigration-related employment benefit so that you may begin or continue working for us'
                    r'(?:\? examples may include [^?]+)?', question):
        return 'both', country, False
    question = re.sub(
        r'\? this includes requests to transfer an existing visa sponsorship from one employer to another$', '', question)
    if re.match(r'^will you now or in the future require any type of immigration/visa sponsorship or support\? '
                r'sponsorship or support for an immigration-related employment benefit includes\b', question):
        question = question.partition('?')[0]
    question = re.sub(rf'^if you reside in (?:the )?{US} ', '', question)
    parts = re.split(r'\? if yes,? please (?:explain|specify the type|briefly describe your current work authorization)', question, maxsplit=1)
    question, explain = parts[0], len(parts) > 1
    question = re.sub(r'\? this is sometimes called "sponsorship" for an employment-based visa status$', '', question)
    question = question.replace('currently require or will you in the future require', 'currently or will you in the future require')
    country_mentions = re.findall(rf'\b(?:in|within|for) (?:the )?({US})(?= |\(|$)', question)
    examples = re.findall(r' \(((?:e\.?g\.?|i\.?e\.?|for example|including but not limited to) [^()]*)\)', question)
    employer = eligibility_wording(normalize(employer))
    if employer:
        examples = [example.replace(f'written submission from {employer} to ',
                                    'written submission from the company to ') for example in examples]
    abbreviated = ABBREVIATED_US_VISA_EXAMPLES.search(question)
    if examples:
        if any(not US_VISA_EXAMPLES.fullmatch(example) and example != 'e.g. visa sponsorship' for example in examples):
            return None
        question = re.sub(r' \(((?:e\.?g\.?|i\.?e\.?|for example|including but not limited to) [^()]*)\)', '', question)
    question = ABBREVIATED_US_VISA_EXAMPLES.sub('', question)
    if employer and re.match(r'^will you now or in the future require sponsorship for an immigration-related employment benefit ', question):
        suffix = question.split('benefit ', 1)[-1]
        firm = employer.split()[0]
        if re.fullmatch(rf'to work for (?:{re.escape(employer)}|{re.escape(firm)}) in (?:the )?{US}', suffix):
            return 'both', 'United States', False
    sponsor = r'our company|the company|this employer|an employer|any employer'
    if employer:
        sponsor = re.escape(employer) + '|' + sponsor
    sponsor = f'(?:{sponsor})'
    action = (
        r'(?:require|need) (?:a )?(?:(?:employer|company|employment visa|immigration|employment|visa|any type of immigration/visa) )?sponsorship'
        r'(?: or support| or transfer)?'
        rf'(?: (?:by|from) {sponsor}(?: to (?:attain or maintain|obtain or maintain) your employment eligibility)?)?'
        r'(?: for (?:any )?(?:(?P<us>u\.?s\.?) )?(?:employment(?: visa status| authorization)?'
        r'|work authorization|an employment visa(?: status)?))?'
        r'(?: for employment by [\w .&-]+?)?'
        rf'(?: to work (?:at|for) {sponsor}| to work legally(?: for {sponsor})?'
        r'| to obtain or maintain authorization to work| to retain or extend your work authorization'
        r'| to maintain that work authorization| to continue working| in order to obtain extend or renew your authorization to work)?'
        rf"|require {sponsor}['’]s sponsorship to continue or extend your work authorization status"
        rf'|require (?:(?:{sponsor}) to |to )(?:commence(?: \("?sponsor"?\)| or sponsor)?|sponsor)'
        r' an immigration case in order to employ you'
        rf'|require {sponsor} to (?:sponsor you for (?:an employment visa|a work permit)'
        r'|sponsor a visa or work permit in order to work|sponsor or extend a work visa or employment authorization'
        r'|sponsor a visa in order for you to be eligible to work)'
        r'|require (?:immigration support or visa sponsorship to continue working|employer sponsored work authorization)'
    )
    match = re.fullmatch(
        rf'(?P<when>{SPONSORSHIP_WHEN}) (?:ever )?(?:{action})'
        r'(?P<combined> now or in the future)?'
        r'(?: (?:to work )?(?:in|within) (?P<region>[^?()]+?))?'
        r'(?P<combined_end> now or in the future)?', question)
    if not match:
        return None
    timing = match['when']
    combined = bool(match['combined'] or match['combined_end'])
    if (timing not in ('do you', 'will you', 'would you') and combined) or (match['combined'] and match['combined_end']):
        return None
    when = {'will you now': 'now', 'will you in the future': 'future', 'in the future will you': 'future'}.get(timing, 'both')
    if 'within the next' in timing:
        when = 'limited'
    named = (match['region'] or '').removeprefix('the ')
    us_explicit = bool(country_mentions or match['us'])
    if named and named not in JOB_LOCATIONS:
        country = country_name(named)
        if us_explicit and country != 'United States':
            return None
    elif us_explicit:
        if named and country and country_name(country) != 'United States':
            return None
        country = 'United States'
    # Global forms reuse US visa examples even for jobs abroad. An example
    # cannot establish the work country when the posting leaves it unclear.
    if abbreviated or any(example != 'e.g. visa sponsorship' for example in examples):
        if country and country_name(country) != 'United States':
            return None
    return when, country, explain


def _eligibility_scope(question: str, employer: str, *, posting_country: str = '') -> tuple[str, str | None] | None:
    """Identify the legal fact and its jurisdiction. A relative question needs posting evidence."""
    question = eligibility_wording(question).replace('to work in this us', 'to work in the us')
    if question in ('work authorization', 'visa sponsorship'):
        return question.replace(' ', '_'), None
    if sponsorship_scope(question, employer, posting_country):
        return 'visa_sponsorship', None
    # These common qualifiers refer to the same jurisdiction as the posting.
    relative = '|'.join(map(re.escape, sorted(JOB_LOCATIONS, key=len, reverse=True)))
    region = rf'(?P<region>(?:the )?(?:{US}|{relative})|[^?()]+?)'
    scope = re.fullmatch(
        rf'(?:(?:are you (?:currently |legally )*(?:authori[sz]ed|eligible|permitted)'
        rf' to work(?: lawfully| legally)?|do you (?:currently )?have (?:the )?'
        rf'(?:full |legal )?(?:right|authorization|work authorization) (?:to work|))'
        rf' (?:in|within) {region}'
        rf'(?: for (?P<employer>.+?))?(?: now and in the future)?'
        rf'|(?:do you have authorization|i have the right) to work'
        rf'(?: for any (?:u\.?s\.? )?employer)? in (?P<us>(?:the )?{US}))', question)
    if scope:
        named_employer = scope['employer']
        if named_employer and named_employer not in (
                eligibility_wording(normalize(employer)), 'any employer', 'any and all employers', 'any us employer', 'any u.s. employer',
                'our company', 'the company', 'this employer'):
            return None
        named = (scope['region'] or scope['us']).removeprefix('the ')
        return 'work_authorization', None if named in JOB_LOCATIONS else country_name(named)
    return None

def _country_answer(profile, key, country):
    name = country_name(country).casefold()
    if not name:
        return None
    scoped = [(k, value) for k, value in profile.get(key, {}).items() if country_name(k).casefold() == name]
    if scoped and all(type(v) is bool and v == scoped[0][1] for _, v in scoped):
        region, value = scoped[0]
        return f'profile.{key}.{region}', 'Yes' if value else 'No'
    return None


def _refers_to_selection(label, employer):
    q = normalize(label).rstrip('?.: ').replace('selected in in your', 'selected in your')
    location = 'the location(s) you selected in your previous response'
    if q == f'are you authorized to work in {location}':
        return 'work_authorization'
    if q == f'will you require {employer} to sponsor you for a work permit now or in the future for {location}':
        return 'visa_sponsorship'
    return None


def _salary(question: str, field: FormField, profile: dict) -> tuple[str, str] | None:
    # Never convert hourly and annual pay or discard a currency to fit a widget.
    target = profile.get('salary_expectation')
    if not target or outside_applicant_section(field):
        return None
    description = normalize(unescape(re.sub(r'<[^>]*>', ' ', field.description)))
    placeholder = normalize(field.placeholder)
    context = ' '.join((question, description, placeholder))
    if re.search(r'\b(?:hourly|weekly|monthly|per (?:hour|week|month)|total compensation|ote|salary history|'
                 r'(?:current|previous|past|prior) (?:annual |base )?salary)\b', context):
        return None
    prompt = (r'(?:desired (?:annual )?(?:base )?salary|(?:annual )?(?:base )?(?:salary|compensation) expectations?'
              r'|expected (?:annual )?(?:base )?salary)(?: (?:in ([a-z]{3})|\(([a-z]{3})\)))?')
    combined = question.endswith(' and notice period')
    if combined and (not profile.get('notice_period') or field.type not in ('text', 'textarea')
                     or re.search(r'number only|numeric|digits only', context)):
        return None
    subject = question.removesuffix(' and notice period').removesuffix(' for this position')
    match = re.fullmatch(r'(?:(?:what (?:are|is)|please advise on) your )?' + prompt, subject)
    if not match and not combined and field.type in ('text', 'textarea', 'number'):
        for hint in (placeholder, description):
            match = re.fullmatch(
                r'(?:(?:please|kindly) )?(?:(?:enter|provide|specify|indicate) )?(?:your )?' + prompt
                + r'(?: for (?:the )?full year base salary)?', hint.rstrip('?.: '))
            if match:
                break
    if not match:
        return None
    currency = target['currency']
    units = {unit.upper() for unit in match.groups() if unit}
    units.update(unit.upper() for unit in re.findall(
        rf'\b(?:usd|cad|eur|gbp|aud|nzd|chf|sgd|inr|jpy|cny|mxn|{currency.lower()})\b', context))
    units.update(code for symbol, code in (('€', 'EUR'), ('£', 'GBP')) if symbol in context)
    if units - {currency} or (field.type == 'number' and not units):
        return None
    amount = str(target['amount'])
    value = amount if units else f'{amount} {currency}'
    if combined:
        value += f". My notice period is {profile['notice_period']}."
    return 'profile.salary_expectation', value


_OTHER_PERSON = re.compile(
    r"\b(?:references?|manager|supervisor|emergency contact|referrer|spouse|dependents?|guardian|"
    r"parents?|partner|relatives?|family|referee|employers?|work history|employment history|children?|"
    r"referrals?|previous employment|employment verification|other contact|conflicts? of interest)\b", re.I)
_APPLICANT_SECTION = re.compile(
    r"questions|location_questions|application|(?:standard |general )?application questions|submit your application|"
    r"general|general questions|(?:standard |general )?application form|join our (?:founding )?team|standard|basic application information|get started|employer form|"
    r"(?:résumé|resume|cv) (?:&|and) professional links|professional links|"
    r"(?:basic|personal|contact|applicant|candidate|your|general) (?:information|details|info)|"
    r"(?:basic|personal) contact information|about you|my information|your profile|profile", re.I)


def outside_applicant_section(field):
    section = field.section.strip()
    if not section or _APPLICANT_SECTION.fullmatch(section):
        return False
    if field.type == 'single_select' and normalize(section) in ('qualifications', 'job specific questions'):
        return False
    if not _OTHER_PERSON.search(section) and re.fullmatch(
            r"[\w.&' -]+ application (?:form|questions)|please answer thoroughly(?: for .+)?|"
            r"thank you for your interest in joining us at [\w.&' -]+!?", section, re.I):
        return False
    if field.type in ('boolean', 'single_select', 'multi_select') and re.search(
            r'\bpartner (?:acknowledg[e]?ment|consent)\b', section, re.I):
        return False
    if field.name.startswith('_systemfield_') and not _OTHER_PERSON.search(section):
        return False
    if re.fullmatch(r'salary(?: [a-z]{2,3})?', normalize(section)) and residence_key(field.label):
        return False
    family = question_family(field.label)
    if family and normalize(section) == 'links' and (
            family.topic == 'linkedin' or family.intent in ('github_url', 'portfolio_url', 'website')):
        return False
    if normalize(section) == 'location' and residence_key(field.label):
        return False
    if family and family.topic in ('employment', 'familiarity', 'contact', 'linkedin', 'legal name', 'middle name', 'preferred name'):
        return True
    return bool(_OTHER_PERSON.search(section))


_CONFLICT = 'Your saved answers disagree. Review the conflicting facts in your profile.'


def residence_conflict(parts, profile):
    values = {part: {normalize(profile[part])} if profile.get(part) else set() for part in parts}
    for label, text in profile.get('answers', {}).items():
        fact = question_family(label)
        if not fact or fact.topic != 'contact' or not text.strip():
            continue
        fields = RESIDENCE_COMPONENTS.get(fact.intent, (fact.intent,))
        if not values.keys() & set(fields):
            continue
        components = text.split(',') if len(fields) > 1 else [text]
        if len(components) != len(fields):
            return True
        for key, component in zip(fields, components):
            if key in values:
                values[key].add(normalize(component))
    return any(len(group) > 1 for group in values.values())


def conflicting_answers(label, profile):
    answers = profile.get('answers', {})
    if not answers:
        return False
    values = {answers[key].strip() for key in family_matches(label, answers)}
    fact = question_family(label)
    if fact and fact.topic == 'contact':
        parts = RESIDENCE_COMPONENTS.get(fact.intent, (fact.intent,))
        if any(part in ('city', 'state', 'country') for part in parts) and residence_conflict(parts, profile):
            return True
    if fact:
        field = {'linkedin': 'linkedin_url', 'notice': 'notice_period'}.get(fact.topic)
        if fact.topic in ('contact', 'employment'):
            field = 'phone' if fact.intent == 'mobile' else fact.intent
            if field == 'full' and profile.get('first_name') and profile.get('last_name'):
                values.add(f"{profile['first_name']} {profile['last_name']}")
        if field and not fact.unit and profile.get(field):
            values.add(profile[field].strip())
    return len(values) > 1


def compatible_answer(kind, text):
    value = text.strip()
    if kind == 'number':
        return bool(re.fullmatch(r'[+-]?(?:\d+\.?\d*|\.\d+)', value))
    if kind == 'date':
        try:
            return date.fromisoformat(value).isoformat() == value
        except ValueError:
            return False
    if kind == 'email':
        return bool(re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', value))
    if kind == 'phone':
        return bool(re.fullmatch(r'\+?[\d ().-]+', value) and sum(c.isdigit() for c in value) >= 7)
    if kind == 'url':
        return bool(re.fullmatch(r'(?:https?://)?[\w.-]+\.[a-zA-Z]{2,}(?:/\S*)?', value))
    return True


def memory_question(field: FormField, answers: dict[str, str]) -> str | None:
    if not answers or field.description or field.survey or field.alternative_group or outside_applicant_section(field):
        return None
    if field.type not in ('text', 'textarea', 'url', 'email', 'phone', 'number', 'date', 'single_select', 'boolean'):
        return None
    # Legacy Greenhouse question IDs and Lever card UUIDs identify a specific control.
    if (answers.get(field.id, '').strip() and re.fullmatch(
            r'question_[0-9]+|cards\[[a-f0-9-]{36}\]\[field[0-9]+\]', field.id)):
        return field.id
    original = confirmed_question(field.label, answers)
    if original and not compatible_answer(field.type, answers[original]):
        return None
    if original and field.type == 'single_select':
        # An opaque option ID is local to its form. Only the displayed answer transfers.
        if not any(normalize(o.label) == normalize(answers[original]) for o in field.options):
            return None
    return original


WORK_COUNTRY_QUESTIONS = {
    'which country do you intend to work from',
    'please select the country or countries you anticipate working in for the role in which you are applying',
}


def professional_link(field, question, profile):
    question = question.removeprefix('would you like to include your ')
    if 'website' not in question or field.type not in ('url', 'text', 'textarea') or outside_applicant_section(field):
        return None
    if normalize(re.sub(r'<[^>]*>', ' ', field.description)).rstrip('.') not in ('', 'optional'):
        return None
    parts = set(re.findall(r'[a-z]+', question))
    if not parts <= {
            'personal', 'professional', 'profile', 'website', 'or', 'url', 'link', 'links', 'to', 'blog',
            'samples', 'portfolio', 'porfolio', 'linkedin', 'github', 'etc'}:
        return None
    variants = parts & {'portfolio', 'porfolio', 'github', 'linkedin'}
    if not variants:
        return None
    keys = ['website']
    if variants & {'portfolio', 'porfolio'}:
        keys.append('portfolio_url')
    if 'github' in variants:
        keys.append('github_url')
    if is_linkedin_profile(profile.get('linkedin_url') or ''):
        keys.append('linkedin_url')
    for key in keys:
        if (value := profile.get(key)) and compatible_answer('url', value):
            return 'profile.' + key, value


def _fact(field: FormField, profile: dict, job: dict, prior_country: str | None,
          reference: str | None, employer: str, *, ats: str = '') -> tuple[str, str] | None:
    q = normalize(field.label).rstrip('?.: ')
    if reference:
        return _country_answer(profile, reference, prior_country) if prior_country else None
    posting_region = job.get('country') or ''
    if re.fullmatch(rf'are you (?:a {US} citizen or otherwise |legally )?(?:authori[sz]ed|eligible) '
                    rf'to work in (?:the )?{US} without (?:current or future )?(?:employer |visa )?sponsorship'
                    r'(?: now or (?:at any point )?in the future)?', eligibility_wording(q)):
        auth = _country_answer(profile, 'work_authorization', 'United States')
        sponsor = _country_answer(profile, 'visa_sponsorship', 'United States')
        if auth and sponsor and auth[1] == 'Yes' and sponsor[1] == 'No':
            return 'profile.us_work_without_sponsorship', 'Yes'
        return None
    if sponsorship := sponsorship_scope(q, employer, posting_region):
        when, country, explain_yes = sponsorship
        if ats == 'workday' and (not posting_region or country_name(country).casefold() != country_name(posting_region).casefold()):
            return None
        # A general profile flag does not specify when a positive need applies.
        answer = _country_answer(profile, 'visa_sponsorship', country)
        return answer if answer and (answer[1] == 'No' or when == 'both' and not explain_yes) else None
    scope = _eligibility_scope(q, employer, posting_country=posting_region)
    if scope:
        field_key, explicit_country = scope
        # A current authorization alone cannot establish future eligibility.
        if field_key != 'work_authorization' or not q.endswith(' now and in the future'):
            if explicit_country is None:
                return _country_answer(profile, field_key, posting_region)
            if answer := _country_answer(profile, field_key, explicit_country):
                return answer
    agreement = restrictive_agreement_answer(field.label, profile.get('has_restrictive_agreement'), employer)
    if agreement is not None:
        return 'profile.has_restrictive_agreement', agreement
    answers = profile.get('answers', {})
    if original := memory_question(field, answers):
        return 'saved_answer.' + original, answers[original]
    # Generic HTML names such as 'email' are also used for references and managers.
    if q in ('github (username only)', 'github username', 'github handle') or (
            q == 'github' and re.search(r'\b(?:user ?name|handle)\b', field.description, re.I)):
        if field.type != 'text' or outside_applicant_section(field):
            return None
        try:
            url = urlsplit(profile.get('github_url') or '')
        except ValueError:
            return None
        if url.hostname == 'github.com' and re.fullmatch(r'/[a-z0-9-]+/?', url.path, re.I):
            return 'profile.github_url', url.path.strip('/')
        return None
    if link := professional_link(field, q, profile):
        return link
    if alias := APPLICANT_ALIASES.get(q):
        label, types = alias
        if field.type not in types or field.description or field.options or outside_applicant_section(field):
            return None
        q = label
    key = profile_label(q)
    context = normalize(re.sub('<[^>]*>', ' ', field.description)).rstrip(' .…')
    if context.rstrip('?: ') == q:
        context = ''
    if context and key in CONTACT_FIELDS | {'full_name'} and _OTHER_PERSON.search(context):
        return None
    if key in ('recent_company', 'full_name') and outside_applicant_section(field):
        return None
    if key == 'location' and context == 'city, state':
        key = 'city_state'
    if q in ('mailing address', 'current mailing address') and context.startswith('address line'):
        key = 'street_address'
    if residence_key(q) and (field.type not in ('text', 'textarea', 'location', 'single_select')
                             or context not in ('', 'select', 'choose one', 'city, state', 'include all that apply: city, state, country',
                                             'please list your current primary residence')
                             and not context.startswith(('city of mailing address', 'we use this location for time zone'))
                             and not (field.options and context == ' '.join(normalize(o.label) for o in field.options))):
        return None
    if key != 'street_address' and field.type in ('text', 'textarea') and re.fullmatch(
            r'(?:(?:(?:what is )?your |current )?mailing address|current home address(?: \(this is required in order for your application to be considered\))?'
            r'|(?:please provide your )?(?:full home|legal) address(?:, including city, state [&,] (?:and )?zip code)?)', q):
        if not outside_applicant_section(field) and all(profile.get(k) for k in ('street_address', 'city', 'state', 'postal_code')):
            return 'profile.home_address', f"{profile['street_address']}, {profile['city']}, {profile['state']} {profile['postal_code']}"
        return None
    if q == 'address line 1':
        if outside_applicant_section(field):
            return None
        key = 'street_address'
    if (q == 'other web profile' and field.type in ('text', 'url')
            and re.fullmatch(r"github, portfolio or other social profile you[’']d like to share\?",
                             normalize(re.sub(r'<[^>]*>', ' ', field.description)))):
        key = 'github_url'
    if key == 'full_name':
        if all(profile.get(k) for k in ('first_name', 'last_name')):
            return 'profile.full_name', profile['first_name'] + ' ' + profile['last_name']
    elif key in RESIDENCE_COMPONENTS:
        parts = RESIDENCE_COMPONENTS[key]
        if all(profile.get(part) for part in parts):
            return 'profile.' + key, ', '.join(profile[part] for part in parts)
    elif key:
        if key == 'recent_company' and profile.get('current_company'):
            key = 'current_company'
        value = profile.get(key)
        if isinstance(value, bool):
            return 'profile.' + key, 'Yes' if value else 'No'
        if isinstance(value, str) and value.strip():
            return 'profile.' + key, value.strip()
    if q == 'if located in the us, in what city and state do you reside':
        if country_name(profile.get('country', '')) == 'United States' and profile.get('city') and profile.get('state'):
            return 'profile.city_state', f"{profile['city']}, {profile['state']}"
    if q in WORK_COUNTRY_QUESTIONS:
        countries = profile.get('work_countries') or []
        if countries and (field.type == 'multi_select' or len(countries) == 1):
            return 'profile.work_countries', '\n'.join(countries)
    matched = _salary(q, field, profile)
    if matched:
        return matched
    # Require US posting context for the separate authorization allowlist.
    region = job.get('country', job.get('location')) or ''
    if (answers and country_name(region) == 'United States' and not field.description
            and not field.alternative_group and not profile.get('work_authorization')
            and re.search(r'\b(?:authorized|eligible)\b', q)):
        equivalent = confirmed_equivalent(profile, field.label, job)
        if equivalent and equivalent[0] in answers:
            return 'confirmed_equivalent.' + equivalent[0], equivalent[1]
    return None


def _choice(field: FormField, value: str, *, country_options=False) -> str | list[str] | None:
    if field.type == 'boolean':
        return {'yes': 'Yes', 'no': 'No', 'true': 'Yes', 'false': 'No'}.get(normalize(value))
    if field.type not in ('single_select', 'multi_select'):
        return value
    # Allow an exact option containing a comma. Use newlines for multiple saved choices.
    selected = []
    labels_only = eligibility_question(field)
    for entry in value.splitlines():
        if country_options:
            name = country_name(entry).casefold()
            matches = [o for o in field.options if o.value and country_name(o.label).casefold() == name]
        else:
            matches = [o for o in field.options if o.value and (
                normalize(entry) == normalize(o.label) or not labels_only and normalize(entry) == normalize(o.value))]
        if len(matches) != 1 or sum(o.value == matches[0].value for o in field.options) != 1:
            return None
        selected.append(matches[0].value)
    if field.type == 'multi_select':
        return selected
    return selected[0] if len(selected) == 1 else None


def residence_choice(field, profile):
    if field.type != 'single_select' or country_name(profile.get('country', '')) != 'United States':
        return None
    state = normalize(profile.get('state') or '')
    state_names = {normalize(name) for name, code in STATE_ABBREVIATIONS.items() if state in (normalize(name), code.lower())}
    city = normalize(profile.get('city') or '')
    city_matches, state_matches = [], []
    for option in field.options:
        region = re.fullmatch(r'(?:us(?:a)?|united states)\s*[-–]\s*([^()]+?)(?: \(([^()]+)\))?',
                              normalize(option.label))
        if not option.value or not region or region[1] not in state_names:
            continue
        if not region[2]:
            state_matches.append(option.value)
        elif city and region[2] in (city, city + ' metro'):
            city_matches.append(option.value)
    matches = city_matches or state_matches
    return matches[0] if len(matches) == 1 else None


def _profile_choice(field: FormField, text: str, source: str, evidence: dict, profile: dict | None = None) -> str | list[str] | None:
    if source == 'profile.location':
        return _choice(field, text) or residence_choice(field, profile or {})
    if source in ('profile.country', 'profile.work_countries'):
        # Legacy residence strings match exact options. A cited residence fact also
        # supports translating the name to a displayed country alias.
        if source == 'profile.country' and not evidence.get(source) and _choice(field, text) is None:
            return None
        return _choice(field, text, country_options=True)
    if source == 'profile.state' and field.type == 'single_select':
        return _choice(field, text) or _choice(field, next(
            (name for name, code in STATE_ABBREVIATIONS.items() if code.casefold() == text.casefold()), text))

    if source.startswith(('profile.work_authorization.', 'profile.visa_sponsorship.')) and field.options:
        labels = {normalize(text)}
        # Some options restate the entire question. Compare their displayed meaning.
        # “Yes, now” and “Yes, in the future” each require a fact about timing.
        if source.startswith('profile.work_authorization.'):
            verb = 'am' if text == 'Yes' else 'am not'
            labels.add(f'{text.lower()}, i {verb} currently legally authorized to work in the country where the job is located')
            labels.add(f'{text.lower()}, i {verb} currently legally authorized to work in the country where the jobs is located')
            if text == 'Yes':
                labels.add('i am authorised to work in the country which this role is located (citizen, permanent resident etc)')
        if source.startswith('profile.visa_sponsorship.') and text in ('Yes', 'No'):
            # “No, I do not require sponsorship now or in the future” restates a plain No.
            if text == 'No':
                labels.add('no, i do not require any type of visa sponsorship or transfer now or in the future')
                labels.add('no, i do not require sponsorship now or in the future')
                labels.add('no, i do not require visa sponsorship now or in the future')
                labels.add('no, i do not and will not require sponsorship')
                labels.add('no, i do not and will not require immigration sponsorship to legally work in the country where the job is located')
                labels.add('no, i do not require sponsorship to work in the country where this role is located')
                if source.endswith('.United States'):
                    labels.add('i do not (and will not ever) require sponsorship in order to work in the us')
            else:
                labels.add('yes, i will require sponsorship now or in the future')
                if source.endswith('.United States'):
                    labels.add('i do currently (or will eventually) require sponsorship in order to work in the us')
                labels.add('yes, i will require visa sponsorship now or in the future')
        choices = [o.value for o in field.options if o.value and normalize(o.label).rstrip('.') in labels]
        if len(choices) != 1 or sum(o.value == choices[0] for o in field.options) != 1:
            return None
        return choices if field.type == 'multi_select' else choices[0]
    return _choice(field, text)


def _survey_answer(field: FormField, profile: dict, job_answers: dict[str, str]) -> Answer:
    blank = Answer(reason='No explicit survey choice matching an offered option.')
    if not field.options or field.type not in ('single_select', 'multi_select'):
        return blank
    explicit = job_answers.get(field.id) or job_answers.get(field.label)
    if explicit:
        chosen = _choice(field, explicit)
        if chosen is not None:
            return Answer(value=chosen, source='job_answer', reason='Explicit answer for this job.')
        return blank
    question = normalize(field.label).rstrip('?.: ')
    topic = next((topic for topic, labels in EEO_LABELS.items() if question in labels), None)
    choice = normalize(profile.get('eeo', {}).get(topic, ''))
    if not choice:
        return blank
    acceptable = DECLINE_OPTIONS if choice in DECLINE_OPTIONS else {choice}
    matches = [o.value for o in field.options if o.value and normalize(o.label) in acceptable]
    if len(matches) != 1:
        return blank
    value = matches if field.type == 'multi_select' else matches[0]
    return Answer(value=value, source=f'profile.eeo.{topic}', reason='Explicit candidate survey choice. Review before use.')


def draft_evidence(facts: list[dict], profile: dict, *, resume_id: str | None = None) -> dict[str, list[dict]]:
    """Cite the facts behind the frozen application values and the selected original attachment."""
    evidence = {}
    sources = application_evidence(facts)
    for path, rows in sources.items():
        key, _, detail = path.partition('.')
        saved = profile.get(key)
        value = saved.get(detail) if detail and isinstance(saved, dict) else saved
        if value == application_value(path, sources):
            evidence['profile.' + path] = rows if value == rows[0]['value'] else [*rows, *sources['state']]
    for dest, parts in {
            **RESIDENCE_COMPONENTS, 'full_name': ('first_name', 'last_name'),
            'home_address': ('street_address', 'city', 'state', 'postal_code')}.items():
        if all('profile.' + part in evidence for part in parts):
            if dest == 'city_state' and 'profile.country' in evidence:
                parts = (*parts, 'country')
            evidence['profile.' + dest] = list({f['id']: f for part in parts for f in evidence['profile.' + part]}.values())
    auth = 'profile.work_authorization.United States'
    sponsor = 'profile.visa_sponsorship.United States'
    if auth in evidence and sponsor in evidence:
        evidence['profile.us_work_without_sponsorship'] = evidence[auth] + evidence[sponsor]
    for fact in facts:
        if fact['key'].startswith(PREFIX) and usable(fact) and fact['source_kind'] == 'interview':
            evidence['profile.' + fact['key']] = [fact]
    if resume_id:
        evidence['document.resume'] = [f for f in facts
            if f['key'] == 'document.resume.' + resume_id and f['status'] == 'active']
    return evidence


FORM_SOURCE = 'profile.' + PREFIX


def confirmed_form_answer(form, field, evidence, *, selected=''):
    key = 'profile.application.response.' + field_key(form, field, selected)
    if rows := evidence.get(key):
        text = rows[0]['value']
        if value := _choice(field, text):
            return Answer(value=value, source=key, needs_review=False, evidence=rows,
                          reason='You confirmed this answer for this job and question.')


def draft_form(form: ApplicationForm, profile: dict, files: dict[str, str], *, job: dict | None = None,
               job_answers: dict[str, str] | None = None,
               fact_evidence: dict[str, list[dict]] | None = None,
               selected_letters: dict[str, Answer] | None = None,
               use_drafted_country: bool = True,
               assess: Callable[[list[str]], list[dict]] | None = None) -> Draft:
    """File values are attachment roles, never an employer- or model-supplied path."""
    answers: dict[str, Answer] = {}
    prose = []
    job = dict(job or {})
    if form.country and 'country' not in job:
        job['country'] = posting_country(form)
    # Relative eligibility questions need an actual country selection on this form.
    # Clear that context when an unrelated question interrupts the sequence.
    prior_country = None
    employer = normalize(job.get('company') or form.board)
    labels = Counter(normalize(f.label) for f in form.fields if not f.survey and f.type != 'hidden')
    for f in form.fields:
        reference = _refers_to_selection(f.label, employer)
        selected = prior_country if follows_country(f) else ''
        if not reference:
            prior_country = None
        answer = Answer()
        if f.type in ('hidden', 'unsupported'):
            answer = Answer(reason='Employer-managed or unsupported control.', needs_review=f.type != 'hidden')
        elif human_only(f):
            answer = Answer(reason='This field requires a personal acknowledgement or consent on the employer form.')
        elif f.survey or question_category(f.label) == 'demographic':
            answer = _survey_answer(f, profile, job_answers or {})
        elif selected_letters and f.id in selected_letters:
            answer = selected_letters[f.id]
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
        elif outside_applicant_section(f) and question_family(f.label):
            answer = Answer(reason='This section needs its own answer.')
        elif conflicting_answers(f.label, profile):
            answer = Answer(source='memory conflict', reason=_CONFLICT)
        elif fact := _fact(f, profile, job, prior_country, reference, employer, ats=form.ats):
            source, text = fact
            value = _profile_choice(f, text, source, fact_evidence or {}, profile)
            if value is not None:
                answer = Answer(value=value, source=source, needs_review=False, reason='Matched supplied answer.')
            else:
                answer = Answer(reason='Saved answer does not uniquely match an offered option.')
        elif fact_evidence and (confirmed := confirmed_form_answer(form, f, fact_evidence, selected=selected)):
            answer = confirmed
        elif (f.type in ('text', 'textarea') and f.label and not f.alternative_group
              and not eligibility_question(f) and question_category(f.label) in ('qualification', 'motivation')
              and re.search(r'\b(why|describe|tell us|what interests|what is something)\b', f.label, re.I)):
            prose.append(f)
        if answer.source.startswith(('saved_answer.', 'confirmed_equivalent.')):
            source, _, original = answer.source.partition('.')
            path = 'profile.answers.' + original
            answer.source = source
        else:
            path = 'document.' + str(answer.value) if answer.source == 'document' else answer.source
        if answer.value is not None and fact_evidence:
            answer.evidence = list(fact_evidence.get(path, []))
            if prior_country and reference and answer.source.startswith('profile.' + reference + '.'):
                answer.evidence.extend(fact_evidence.get('profile.work_countries', []))
        if answer.source in ('saved_answer', 'confirmed_equivalent') and path.startswith('profile.answers.'):
            answer.evidence = [dict(row, original_question=original) for row in answer.evidence or [
                dict(source_kind='confirmed_answer', key='application.answers.' + original, quote=text)]]
        if use_drafted_country and answer.source == 'profile.work_countries' and len(profile['work_countries']) == 1:
            prior_country = profile['work_countries'][0]
        if (use_drafted_country and answer.source.startswith(FORM_SOURCE)
                and normalize(f.label).rstrip('?.: ') in WORK_COUNTRY_QUESTIONS):
            prior_country = answer.evidence[0]['value']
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
