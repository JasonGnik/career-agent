"""Ordered application question catalog and candidate-controlled Review defaults."""
import re
from dataclasses import dataclass
from datetime import date

from .application_judgment import normalize
from .ats_drafting import (Answer, DECLINE_OPTIONS, _choice, _country_answer, compatible_answer,
                           outside_applicant_section, residence_conflict)
from .ats_locations import label_country
from .career_interview import parsed_edit
from .posting_guard import clean_posting
from .deck_age import age_answer, age_requirement
from .deck_answers import NYC, SF, discovery_answer, salary_answer
from .deck_profile_answers import completed_date
from .employment_history import NEVER
from .intake_claims import linkedin_question
from .profile_import import STATE_ABBREVIATIONS, is_linkedin_profile


@dataclass(frozen=True)
class Rule:
    policy: str
    pattern: str
    setting: str = ''


DISCLOSURES = {
    'veteran_spouse': r'(?:spouse|partner).+veteran|veteran.+(?:spouse|partner)',
    'veteran': r'\bveteran(?:s|status)?\b',
    'disability': r'\b(?:disabilit(?:y|ies)(?:status)?|form cc-305)\b',
    'pronouns': r'\bpronouns?\b',
    'sexual_orientation': r'sexual orientation',
    'transgender': r'\btransgender\b',
    'gender': r'\bgender\b|^sex$',
    'hispanic_or_latino': r'^(?:are you )?hispanic',
    'race': r'\brace\b|\bracial\b',
    'ethnicity': r'\bethnic(?:ity|ities| group| background)\b',
    'education': r'^educational and learning experiences\b',
}
ATTENTION = r'(?<!if you )\b(?:select|choose|pick|type|enter|write) (?:the (?:option|word) )?["“‘\']([^"”’\'\n]{1,80})["”’\']'
AFFIRMATIVE = r'^(?:yes\b|(?:i )?(?:agree[ds]?|accept|acknowledge|understand|consent|confirm|certify)\b)'
AGREE = 'agree_acknowledgements'
LOCATION = 'willing_any_location'
DRAFT = 'draft_unverified'

CATALOG = {
    'attention': Rule('rule', ATTENTION),
    'sponsorship': Rule('verified', r'sponsor|immigration support'),
    'authorization': Rule('verified', r'authori[sz].*work|work authori[sz]|(?:eligible|permitted) to work|work permit|right to work'),
    'job_board': Rule('rule', r'^(?:where|how) did you (?:first )?(?:hear|find|learn)|^source of application|^where have you seen .* prior to applying|^(?:please )?tell us how you heard about'),
    'consent': Rule('yes', r'\b(?:consent|gdpr)\b|^point of data transfer$|privacy (?:policy|notice)|(?:can|may) we contact|can contact me|'
                    r'\b(?:collect\w*|process\w*|shar\w*)\b.*\b(?:personal (?:data|information)|contact information|my resume|your resume)\b|'
                    r'\b(?:sms|whatsapp messages?|text messages?)\b|(?:willing|agree|submit|undergo|authorize).*(?:background check|drug (?:test|screen))', AGREE),
    **{key: Rule('interview', pattern) for key, pattern in DISCLOSURES.items()},
    'date_of_birth': Rule('interview', r'^(?:(?:what is |please enter )?your )?(?:date of birth|birth ?date|dob)$'),
    'age': Rule('verified', r'\b(?:at least|over|under) \d{2} years old'),
    'gpa': Rule('interview', r'\bgpa\b|grade point average'),
    'preferred_name': Rule('interview', r'^(?:what is your )?preferred (?:first )?name(?: \| what would you like us to call you)?$'),
    'address_type': Rule('rule', r'^(?:address type|type of address)$'),
    'linkedin_url': Rule('interview', r'^linked ?in(?: profile)?(?: url| link)?$'),
    'criminal_history': Rule('interview', r'criminal (?:record|history|conviction)|convicted|felon(?:y|ies)'),
    'languages': Rule('interview', r'^(?:what |which )?languages?(?: spoken| do you speak| are you fluent in| skills?| skill\(s\))?(?: \(check all that apply\))?$'),
    'compensation': Rule('yes', r'^(?=.*\b(?:compensation|salary|pay|wage)\b).*(?:comfortable|accept|agree|align|'
                         r'works? for you|within your|non.negotiable|willing|ok(?:ay)? with)', 'accept_compensation'),
    'salary': Rule('rule', r'\b(?:salary|compensation|pay range|wages?|hourly rate)\b', 'accept_compensation'),
    'noncompete': Rule('draft', r'non[ -]?(?:compet|solicitation)|agreements? that may restrict|restrictive (?:agreement|covenant)|contractual obligations?', 'no_conflicts'),
    'clearance_willing': Rule('yes', r'(?:willing|agree|open to).*(?:obtain|pursue|apply for).*clearance', AGREE),
    'clearance': Rule('no', r'security clearance|(?:hold|have|active).*clearance', 'no_conflicts'),
    'conflict': Rule('no', r'government (?:official|employee|agency)|(?:worked|employed).*(?:government|public sector)|conflict of interest', 'no_conflicts'),
    'referral': Rule('no', r'\b(?:referred|referrals?|referrer)\b|if .*employee.*name', 'no_referrals'),
    'family': Rule('no', r'\b(?:related to|relatives?|family member|personal relationship|family relationship|personal and professional connections)\b', 'no_referrals'),
    'applied': Rule('no', r'\b(?:previously applied|applied (?:to|at|here|for|before))\b'),
    'ties': Rule('no', r'\b(?:affiliations?|know (?:anyone|anybody|someone|any employees?)|'
                 r'ever interviewed|previously interviewed|interviewed (?:at|with|for|here)|'
                 r'fired|terminated|dismissed|separated from|laid off|asked to resign|'
                 r'(?:outstanding|pending|competing|other|active|current|any) (?:job )?(?:offers?|deadlines?)|'
                 r'offer deadlines?|currently (?:work|working) (?:for|at)|(?:are you|currently) (?:an? )?(?:current )?employee of)\b'),
    'prior_employment': Rule('draft', r'\b(?:worked (?:for|at|here)|been employed|been an employee|former (?:.+ )?employee|employment history|'
                             r'previous employee|current or previous .+ employee|previously employed|ever been,? an employee)\b', DRAFT),
    'future_workplace': Rule('draft', r'(?:which|what) city and state .*work(?:ing)? from|where will you (?:be )?work(?:ing)? from', DRAFT),
    'travel': Rule('yes', r'\btravel(?:ling|ing)?\b', LOCATION),
    'schedule': Rule('yes', r'\b(?:weekends?|on[ -]call|overtime|shifts?|schedule|work nights|commit to (?:a )?(?:part|full)[ -]time|'
                     r'(?:work(?:ing)?|core|office|business) hours|work (?:during|outside).*(?:hours|time zone)|'
                     r'work(?:ing)? (?:in |on )?(?:[epcm][ds]?t|utc|gmt|cet|(?:pacific|central|eastern|mountain) time))\b', LOCATION),
    'workplace': Rule('yes', r'\b(?:commut\w*|relocat\w*|(?<!microsoft )offices?|on[ -]?site|in[ -]person|approved location|hybrid|flexwork|work remotely|work at any location)\b', LOCATION),
    'acknowledgement': Rule('yes', r'\b(?:acknowledg\w*|agree|arbitration agreement|indicate your agreement|attest|certify|i (?:confirm|understand|accept|affirm)|'
                            r'essential functions|provide documentation|signature|applicant declaration)\b', AGREE),
    'start_date': Rule('verified', r'^availability$|\bstart date|\b(?:can|could|able to|available to) (?:you )?start\b'),
    'notice_period': Rule('verified', r'notice period|how much notice'),
    'email': Rule('verified', r'^(?:what is your |your )?e-?mail(?: address)?$'),
    'phone': Rule('verified', r'^(?:what is your |your )?(?:mobile |cell )?(?:phone|telephone|mobile)(?: number| country)?$'),
    'name': Rule('verified', r'^(?:(?:legal|first|last|and|full|middle) )*name$'),
    'city': Rule('verified', r'^(?:current )?city$|what city'),
    'state': Rule('verified', r'^(?:current )?(?:state|province)$|which state'),
    'country': Rule('verified', r'^(?:current )?country(?: of residence)?$'),
    'postal_code': Rule('verified', r'^(?:zip|postal)(?: code)?$'),
    'street_address': Rule('verified', r'(?:home|street|mailing) address|^address'),
    'residence': Rule('verified', r'\b(?:reside|resident of|residence|live in|location|located|based in|city and state|state & country|time ?zone)\b'),
    'github_url': Rule('verified', r'\bgithub\b'),
    'portfolio_url': Rule('verified', r'\bportfolio\b'),
    'website': Rule('verified', r'website|web profile|other url'),
    'employer': Rule('verified', r'(?:current|recent) (?:company|employer)|^employer$'),
    'title': Rule('verified', r'(?:current|recent|job) (?:job )?(?:title|position)'),
    'graduation': Rule('verified', r'graduation|when .*graduate'),
    'school': Rule('verified', r'^(?:school|college|university)(?: name)?$|(?:college|university) (?:did|do)|select your college'),
    'major': Rule('verified', r'\bmajor\b|field of study|discipline'),
    'degree': Rule('verified', r'\bdegree\b|level of education'),
    'narrative': Rule('narrative', r'cover letter|\bwhy |tell us|describe your|briefly describe|explain your|elaborate|how would you|what would you|'
                      r'anything else|what (?:do|would) you do|what interests|think of |message to |provide an example|what excites|how are you using', DRAFT),
    'tenure': Rule('draft', r'\b(?:years?|months?) (?:of |have |in |with |using )|how long have', DRAFT),
    'language': Rule('draft', r'\b(?:fluent|speak|speaking|languages?|bilingual|english)\b', DRAFT),
    'proficiency': Rule('draft', r'\b(?:proficien\w*|comfortable|familiar\w*|experience level)\b', DRAFT),
    'skill': Rule('draft', r'\b(?:tools?|platforms?|skills?|technologies|software|frameworks|microsoft office)\b', DRAFT),
    'experience': Rule('draft', r'\b(?:experience|worked|managed|implemented|led|built|assess|coordinated|used|deployed)\b', DRAFT),
    'other': Rule('verified', r'.*'),
}


def category(field):
    question = normalize(field.label).rstrip('?.: ')
    if age_requirement(field):
        return 'age'
    if linkedin_question(field) or re.fullmatch(r'(?:please )?(?:insert|enter|provide) (?:your )?linkedin(?: profile)?(?: link| url)?', question):
        return 'linkedin_url'
    if question == 'i identify as' and any(normalize(o.label) == 'transgender' for o in field.options):
        return 'transgender'
    if field.options and all(re.match(r'^(?:i (?:have read and )?)?(?:acknowledge|agree|consent|confirm|accept)\b',
                                      normalize(o.label)) for o in field.options if o.value):
        return 'acknowledgement'
    if field.type in ('text', 'textarea') and re.search(
            r'(?:^|[.?!] )(?:how (?:would|do|will) you|why (?:would|do|did) you|describe (?:your|a))\b', question):
        return 'narrative'
    if re.search(r'\bare you (?:currently )?local to\b', question) and not re.search(
            r'\bor (?:are you )?(?:willing|able|open) to (?:relocat|mov)', question):
        return 'residence'
    for key, rule in CATALOG.items():
        if key == 'other' and any(re.match(r'^i (?:acknowledge|understand|agree|consent)\b', normalize(o.label))
                                  for o in field.options):
            return 'acknowledgement'
        if key in ('workplace', 'travel', 'schedule') and re.search(
                r'\b(?:experience|worked|used|proficient|have you ever|working with|travel industry|travel software)\b',
                question):
            continue
        if re.search(rule.pattern, question):
            return key


def unique_option(field, matches):
    found = [o.value for o in field.options if o.value and matches(normalize(o.label).rstrip('. '))]
    if len(found) == 1:
        return found if field.type == 'multi_select' else found[0]


def disclosure(field, key, saved):
    if not saved or field.type not in ('text', 'textarea', 'single_select', 'multi_select', 'boolean'):
        return None
    if not field.options:
        return _choice(field, saved)
    choice = normalize(saved).replace('’', "'").rstrip('. ')
    decline = DECLINE_OPTIONS | {'decline to state', 'declined', 'i prefer not to disclose', 'do not wish to disclose'}
    if choice in decline:
        return unique_option(field, lambda label: label.replace('’', "'") in decline)
    if key == 'gender' and choice in ('male', 'man', 'female', 'woman'):
        aliases = {'man', 'male'} if choice in ('male', 'man') else {'woman', 'female'}
        return unique_option(field, aliases.__contains__)
    if key == 'pronouns':
        pronouns = {'she/her': 'she/her/hers', 'he/him': 'he/him/his', 'they/them': 'they/them/theirs'}
        return unique_option(field, lambda label: pronouns.get(label, label) == pronouns.get(choice, choice))
    if key == 'veteran':
        protected = 'protected veteran' in normalize(field.label)
        if choice in ('yes', 'no') and not protected:
            return None

        def veteran(label):
            if label in ('yes', 'no') and not protected:
                return None
            if re.fullmatch(r"(?:no,? )?(?:i am |i'm )?not a protected veteran", label):
                return 'no'
            if re.fullmatch(r'(?:yes,? )?(?:i am |i identify as )?(?:a protected veteran|'
                            r'one or more of the classifications of (?:a )?protected veterans?(?: listed below)?)', label):
                return 'yes'
            return label
        return unique_option(field, lambda label: veteran(label) == veteran(choice))
    if key == 'disability':
        def disability(label):
            if re.match(r'no,? i (?:have never had|do not have) a disability\b', label):
                return 'no'
            if re.match(r'yes,? i have a disability\b', label):
                return 'yes'
            return label
        return unique_option(field, lambda label: disability(label) == disability(choice))
    if key == 'ethnicity' and choice in ('hispanic or latino', 'hispanic or latinx'):
        return unique_option(field, lambda label: re.match(r'hispanic\b', label))
    if key == 'hispanic_or_latino' and choice in ('yes', 'no'):
        return unique_option(field, lambda label: label == choice or label.startswith(choice + ', '))
    return unique_option(field, lambda label: label == choice)


def language_choice(field, saved, question):
    if not saved:
        return None
    fluent = 'fluent' in question
    if not fluent and field.type in ('text', 'textarea'):
        return saved
    entries = []
    for part in re.split(r'[,;\n]+', saved):
        part = normalize(part)
        if not part:
            continue
        skill = re.search(r'[ (:\-]+(native|fluent|bilingual|basic|beginner|intermediate|advanced|conversational)\)?$', part)
        if fluent and (not skill or skill[1] not in ('native', 'fluent', 'bilingual')):
            return None
        name = part[:skill.start()] if skill else part
        if field.options:
            choices = [o.label for o in field.options if re.sub(r' \([a-z]{2,4}\)$', '', normalize(o.label)) == name]
            if len(choices) != 1:
                return None
            name = choices[0]
        entries.append(name)
    return _choice(field, '\n'.join(entries)) if entries else None


def gpa_choice(field, saved):
    if not saved or not re.fullmatch(r'\d+(?:\.\d+)?', str(saved)):
        return None
    if value := _choice(field, str(saved)):
        return value

    def contains(label):
        if band := re.fullmatch(r'(\d+(?:\.\d+)?)\s*(?:[-–—]|to)\s*(\d+(?:\.\d+)?)', label):
            return float(band[1]) <= float(saved) <= float(band[2])
        if below := re.fullmatch(r'(?:below|under|less than|<) *(\d+(?:\.\d+)?)', label):
            return float(saved) < float(below[1])
        if above := re.fullmatch(r'(\d+(?:\.\d+)?) *(?:\+|or above|or higher)', label):
            return float(saved) >= float(above[1])
        return False

    return unique_option(field, contains)


def negative_choice(field):
    return _choice(field, 'No') or unique_option(field, lambda label: (
        re.match(r'^no\b|^none(?: of the above)?$|^never$', label) or NEVER.fullmatch(label)))


def choice_fallback(field, evidence):
    if field.type not in ('boolean', 'single_select', 'multi_select') or outside_applicant_section(field):
        return None
    options = [o for o in field.options if o.value and o.label.strip()
               and normalize(o.label).rstrip(' .…') not in ('select', 'choose one', 'please select')]
    kind = category(field)
    question = normalize(field.label)
    reason = 'Check this estimate against your experience.'
    value = None
    if kind in DISCLOSURES or field.survey:
        value = disclosure(field, kind, 'Decline to answer')
        reason = 'No matching interview disclosure. Check the proposed response.'
    elif kind in ('experience', 'proficiency', 'skill', 'tenure', 'other'):
        skills = [normalize(r['value']) for r in evidence.get('rule_rows', [])
                  if r['key'].startswith('skills.') and isinstance(r['value'], str)]
        mentioned = [skill for skill in skills if re.search(r'\b' + re.escape(skill) + r'\b', question)]
        levels = (r'limited or no|none|no experience|neither|no exposure|0', r'beginner|basic|novice|entry')
        for pattern in reversed(levels) if mentioned else levels:
            if value := unique_option(field, lambda label: re.match(rf'^(?:{pattern})\b', label)):
                break
    if not value:
        value = negative_choice(field)
        reason = 'Proposed a conservative answer because no profile detail directly matches this question.'
    if not value and options:
        fallback = next((o for o in options if normalize(o.label) in ('n/a', 'not applicable', 'other')), options[0])
        value = [fallback.value] if field.type == 'multi_select' else fallback.value
        reason = 'No exact match in your profile. Check this option.'
    if value:
        return Answer(value=value, source='review draft', reason=reason)


def eligibility_guess(field, question, key, profile, job):
    if field.type not in ('boolean', 'single_select', 'multi_select'):
        return None
    sponsorship = key == 'sponsorship'
    fact = 'visa_sponsorship' if sponsorship else 'work_authorization'
    countries = list((profile.get(fact) or {}).keys())
    if not countries:
        return None
    explicit = next((c for c in countries if re.search(r'\b' + re.escape(normalize(c)) + r'\b', question)), '')
    if re.search(r'\bu\.?s\.?(?:a\b|\b)', question) and not re.search(r'\b(?:for|with|by) us\b', question):
        explicit = 'United States'
    site = label_country(job.get('location') or '')
    country = explicit or site or (countries[0] if len(countries) == 1 else profile.get('country', ''))
    answer = _country_answer(profile, fact, country)
    if not answer:
        return None
    yes = answer[1] == 'Yes'
    if sponsorship and re.search(r'\bwithout\b.*\bsponsor', question):
        yes = not yes
    if not sponsorship and re.search(r'\b(?:need|require) work authori[sz]ation', question):
        yes = not yes
    if value := _choice(field, 'Yes' if yes else 'No'):
        return Answer(value=value, source='review draft',
                      reason=f'Used your {country} work status. Check which location and time period apply.')


def residence_guess(field, question, profile):
    if field.type not in ('boolean', 'single_select'):
        return None
    match = re.search(r'\b(?:resident of|reside in|live in|located in|based in) (.+)', question)
    if not match:
        return None
    state = normalize(profile.get('state') or '')
    places = {normalize(profile.get(key) or '') for key in ('city', 'country')} | {state}
    for name, code in STATE_ABBREVIATIONS.items():
        if state in (normalize(name), code.lower()):
            places.update((normalize(name), code.lower()))
    if places == {''}:
        return None
    if selected := unique_option(field, places.__contains__):
        return Answer(value=selected, source='review draft', reason='Matched the listed location to your residence.')
    local = any(re.search(r'\b' + re.escape(place) + r'\b', match[1]) for place in places if place)
    if value := _choice(field, 'Yes' if local else 'No'):
        return Answer(value=value, source='review draft', reason='Compared the listed locations with your residence.')


def location_choice(field, question, profile, job):
    if not field.options:
        return None
    city = normalize(profile.get('city') or '')
    if re.search(r'which office|which of our offices|which location', question):
        sites = [normalize(site).split(',')[0].removesuffix(' city') for site in (job.get('location') or '').split(';')]
        if value := unique_option(field, lambda label: label.removesuffix(' city') in sites):
            return value
    if city and not residence_conflict(('city',), profile):
        place = next((pattern for pattern in (NYC, SF) if re.fullmatch(pattern, city)), re.escape(city))

        def local(label):
            if re.fullmatch(place, label.partition(', ')[0]):
                return True
            match = re.fullmatch(r"(?:yes,? )?(?:i (?:currently )?live|(?:i am|i['’]m) (?:currently )?"
                                 r"(?:based|located|living)) in (.+)", label)
            if not match or re.search(r'\b(?:and|not|must|will|can|need)\b', match[1]):
                return False
            return any(re.fullmatch(place, part.strip()) for part in re.split(r'\bor\b|/', match[1]))

        if value := unique_option(field, local):
            return value
    return unique_option(field, lambda label: (
        re.search(r'\b(?:willing to|would|open to) (?:relocat(?:e|ing|ion)|mov(?:e|ing))\b', label)
        and not re.search(r'\b(?:not willing|not open|would not|already)\b', label)))


def reusable_edit(field, value, job):
    if (not value or field.file_upload or field.alternative_group or job.get('posting_flag')
            or outside_applicant_section(field) or clean_posting(field.label + ' ' + field.description)[1]):
        return None
    key = category(field)
    if key not in DISCLOSURES and key not in ('date_of_birth', 'gpa', 'preferred_name', 'languages',
                                               'address_type', 'criminal_history'):
        return None
    if key == 'languages' and (field.options or 'fluent' in normalize(field.label)):
        return None
    if key == 'gpa' and normalize(field.label).rstrip(':? ') not in ('gpa', 'grade point average'):
        return None
    if isinstance(value, list):
        if len(value) != 1:
            return None
        value = value[0]
    text = next((o.label for o in field.options if o.value == value), value)
    if key in DISCLOSURES:
        path = 'application.eeo.' + key
        if normalize(text).replace('’', "'").rstrip('. ') in DECLINE_OPTIONS:
            text = 'Decline to answer'
    elif key == 'date_of_birth':
        path = 'identity.date_of_birth'
    else:
        if key == 'criminal_history' and not re.fullmatch(CRIMINAL, normalize(field.label).rstrip('?.: ')):
            return None
        path = 'application.answer_preferences.' + key
    if len(text) <= 4000 and text.strip():
        fact = parsed_edit([], path, text)
        if fact and fact['value'] is not None:
            return fact


CRIMINAL = r'(?:do you have (?:a |any )?)?criminal (?:history|record)|have you ever been convicted of a crime'


def applicant_detail(field, question, profile, today, company):
    if field.type not in ('text', 'textarea', 'url', 'date'):
        return
    section = normalize(field.section)
    keys = ()
    if re.fullmatch(r'linkedin(?: profile)?[ /,]+(?:x|portfolio|website)\b.*', question):
        keys = ('linkedin_url', 'website', 'portfolio_url')
    elif re.fullmatch(r'portfolio(?: url| link)?', question):
        keys = ('portfolio_url', 'github_url', 'website')
    elif field.type == 'url' and section == 'links' and question == normalize(company):
        keys = ('website', 'linkedin_url')
    if field.type in ('url', 'text'):
        for key in keys:
            link = profile.get(key)
            if key == 'linkedin_url' and not is_linkedin_profile(link or ''):
                continue
            if link and compatible_answer('url', link):
                return Answer(value=link, source='review draft', reason='Check that this is the right professional link.')
    if field.type == 'url':
        return
    disclosure_form = field.survey and re.search(r'self.identification|veteran|disability', section)
    if disclosure_form and question == 'date':
        return Answer(value=today.isoformat(), source='review draft', reason='Used today’s date for the disclosure.')
    first, last = profile.get('first_name'), profile.get('last_name')
    if first and last and (disclosure_form and question == 'name' or re.fullmatch(
            r'(?:what is your |your )?(?:legal first and last|full legal|legal full) name', question)):
        return Answer(value=f'{first} {last}', source='review draft', reason='Check the name against your legal documents.')
    if first and question.startswith('preferred name') and 'call you' in question:
        return Answer(value=profile.get('answer_preferences', {}).get('preferred_name') or first,
                      source='review draft', reason='Check the name you prefer to go by.')
    if first and re.search(r'name pronunciation|pronounce your name', question + ' ' + normalize(field.description)):
        syllables = re.sub(r'(?<=[aeiou])(?=[bcdfghjklmnpqrstvwxyz][aeiou])', '-', first, flags=re.I)
        return Answer(value=syllables, source='review draft', reason='Estimated the pronunciation from the spelling.')
    if re.match(r'who do you know|did someone refer you', question):
        return Answer(value='None', source='review draft', reason='Used your default for referrals and connections.')


def rule_answer(field, profile, job, rows, today, applied=False, *, cfg=None):
    if field.file_upload or field.type in ('hidden', 'file', 'unsupported') or outside_applicant_section(field):
        return None
    if re.search(r"\b(?:referee|reference|manager|parent|supervisor|guardian|spouse|child|dependent)['’]s\b",
                 normalize(field.label)):
        return None
    key = category(field)
    rule = CATALOG[key]
    prefs = profile.get('answer_preferences', {})
    if rule.setting and not prefs.get(rule.setting, True):
        return None
    if rule.policy == 'draft' and not prefs.get(DRAFT, True):
        return None
    question = normalize(field.label).rstrip('?.: ')
    if detail := applicant_detail(field, question, profile, today, job.get('company', '')):
        return detail
    if key == 'workplace':
        question = re.sub(r'\s*/\s*(?=(?:willing|open|able) to (?:relocat|mov))', ' or ', question)
    source, reason = 'standing rule', 'Used your standing application preference.'
    value = None
    if (key == 'residence' and prefs.get(LOCATION) and field.options
            and question in ('what is your current location status', 'where are you currently located')
            and (site := location_choice(field, question, profile, job))):
        return Answer(value=site, source='review draft', reason='Check the proposed location or relocation option.')
    if (key == 'residence' and prefs.get(LOCATION) and field.type in ('text', 'textarea')
            and re.search(r'\bare you (?:currently )?local to\b', question) and 'willing to work' in question
            and re.search(r'\b(?:on[ -]?site|office|in[ -]person)\b', question)
            and profile.get('city')):
        return Answer(value=f"I’m based in {profile['city']} and willing to relocate to work on site.",
                      source='review draft', reason='Check your location and willingness to relocate.')
    if key in ('sponsorship', 'authorization'):
        if key == 'sponsorship' and 'willing to answer' in question:
            return Answer(value=_choice(field, 'Yes'), source='review draft',
                          reason='Willing to answer if sponsorship applies.')
        return eligibility_guess(field, question, key, profile, job)
    if key == 'residence':
        if re.search(r'\b(?:university|school|college)\b', question):
            schools = [r['value'] for r in rows if r['key'].startswith('education.') and r['key'].endswith('.school')]
            if schools and 'united states' in question:
                dates = [r['value'] for r in rows if r['key'].startswith('education.') and r['key'].endswith('.dates')]
                if 'currently attending' in question and dates and all(completed_date(d) for d in dates):
                    return Answer(value=_choice(field, 'No'), source='review draft',
                                  reason='Your recorded degrees are complete. Check for any current enrollment.')
                us = any(re.search(r'\b' + re.escape(state) + r'\b', school, re.I)
                         for school in schools for state in STATE_ABBREVIATIONS)
                return Answer(value=_choice(field, 'Yes' if us else 'No'), source='review draft',
                              reason='Check the location of your school and whether you are currently enrolled.')
        return residence_guess(field, question, profile)
    if rule.policy == 'interview':
        source, reason = 'profile.interview', 'Matched your saved interview answer.'
        if key in DISCLOSURES:
            value = disclosure(field, key, profile.get('eeo', {}).get(key))
            if not value and key == 'veteran' and normalize(profile.get('eeo', {}).get(key) or '') in (
                    'not a protected veteran', 'i am not a protected veteran', 'no'):
                value = disclosure(field, key, 'Decline to answer')
                source, reason = 'review draft', 'Your protected veteran status does not establish military service. Check this choice.'
            if not value and key == 'race':
                value = disclosure(field, 'ethnicity', profile.get('eeo', {}).get('ethnicity'))
        elif key == 'linkedin_url':
            link = profile.get(key) or profile.get('website')
            if field.type in ('url', 'text', 'textarea') and link and is_linkedin_profile(link):
                value = link
        elif key == 'date_of_birth' and cfg and cfg.date_of_birth and field.type in ('text', 'date'):
            try:
                born = date.fromisoformat(cfg.date_of_birth)
            except ValueError:
                return None
            if born <= today:
                value = born.isoformat()
        elif key == 'gpa' and not re.search(r'\b(?:undergraduate|graduate|doctorate|major|high school|minimum|at least|above|below|requirement|on a .* scale)\b', question):
            if 'scale' in question:
                if re.fullmatch(r'[0-3](?:\.\d+)?|4(?:\.0+)?', str(prefs.get(key))):
                    value = unique_option(field, lambda label: re.fullmatch(r'(?:0\s*[-–]\s*)?4(?:\.0+)?', label))
                    source, reason = 'review draft', 'Your GPA fits a four-point scale. Check the scale on your transcript.'
            else:
                value = gpa_choice(field, prefs.get(key))
        elif key == 'criminal_history':
            if type(prefs.get(key)) is bool and re.fullmatch(CRIMINAL, question):
                value = _choice(field, 'Yes' if prefs[key] else 'No')
        elif key == 'languages':
            value = language_choice(field, prefs.get(key) or 'English', question)
            if not prefs.get(key):
                source, reason = 'review draft', 'Proposed English because your interview lists no languages.'
        elif key == 'preferred_name' and (saved := prefs.get(key)):
            value = _choice(field, saved)
        elif key == 'preferred_name' and field.required and profile.get('first_name'):
            source, reason = 'review draft', 'Confirm whether you use your first name.'
            value = _choice(field, profile['first_name'])
    elif key == 'website' and field.type in ('url', 'text', 'textarea') and re.fullmatch(
            r'(?:personal |linkedin(?: profile)? or )?website(?: url)?', question):
        source, reason = 'profile.interview', 'Used your website or public professional profile.'
        value = profile.get('website')
        if not value and (link := profile.get('linkedin_url')) and is_linkedin_profile(link):
            value = link
    elif key == 'language' and field.type in ('boolean', 'single_select'):
        languages = prefs.get('languages') or 'English'
        matched = any(re.search(r'\b' + re.escape(name) + r'\b', question)
                      for name in re.findall(r'\b[a-z]{3,}\b', normalize(languages))
                      if name not in ('fluent', 'native', 'bilingual', 'advanced', 'basic', 'conversational'))
        value = _choice(field, 'Yes' if matched else 'No')
        source, reason = 'review draft', 'Check language proficiency. Assumed English if no languages were listed.'
    elif key == 'age':
        if calculated := age_answer(field, cfg.date_of_birth if cfg else None, today=today):
            return calculated
        if (requirement := age_requirement(field)) and requirement['years'] == '18':
            value = _choice(field, 'No' if requirement['comparison'] in ('under', 'younger than') else 'Yes')
            source, reason = 'review draft', 'No saved birth date. Check the assumption that you are over 18.'
    elif key == 'attention':
        match = re.search(ATTENTION, field.label, re.I)
        if ('referred' in question and 'if not' in question and prefs.get('no_referrals')
                and match and normalize(match[1]) in ('n/a', 'na', 'none')):
            return Answer(value=_choice(field, match[1]), source='review draft',
                          reason='Proposed the employer’s fallback based on your referral preference.')
        if match and re.search(r'\b(?:if|unless|otherwise|when)\b', question):
            if (not prefs.get(LOCATION) or not prefs.get(DRAFT) or not profile.get('city')
                    or normalize(profile['city']) in normalize(job.get('location') or '')
                    or not job.get('location') or 'remote' in normalize(job['location'])
                    or job.get('remote_status') == 'remote'
                    or not re.search(r'\bif you (?:would )?need to relocate,? (?:please )?(?:type|enter) ', question)
                    or normalize(match[1]) != 'relocating'):
                return None
            source, reason = 'review draft', 'Confirm you would need to move for this work location.'
        if match:
            value = _choice(field, match[1])
            if source == 'standing rule':
                reason = 'Followed the explicit instruction in this question.'
    elif key == 'address_type':
        saved = prefs.get(key) or 'Home'
        value = _choice(field, saved)
        if not value and normalize(saved) == 'home':
            value = _choice(field, 'Residential')
    elif key == 'job_board':
        result = discovery_answer(field, question, job)
        if result and result.value:
            return result.model_copy(update={'source': source, 'needs_review': False})
        value = unique_option(field, lambda label: label in ('other job board', 'online job board', 'job board'))
        if not value:
            for board in ('LinkedIn', 'Indeed', 'Glassdoor', 'Built In', 'ZipRecruiter'):
                if value := (_choice(field, board) or _choice(field, 'Career Search - ' + board)):
                    break
        if not value:
            value = unique_option(field, lambda label: re.search(r'\b(?:job board|third-party career site)\b', label))
        source, reason = 'review draft', 'Confirm the job board where you found this position.'
    elif key == 'salary':
        result = salary_answer(field, question, job, cfg)
        if result.source in ('salary proposal', 'review draft'):
            return result
        if result.value:
            return result.model_copy(update={'source': source, 'needs_review': False})
    elif key == 'noncompete':
        source, reason = 'review draft', 'Check whether any agreement limits this role.'
        value = _choice(field, 'Yes' if profile.get('has_restrictive_agreement') else 'No')
    elif key == 'prior_employment':
        if re.search(r'worked (?:at|for) (?:a|an) ', question):
            return None
        source, reason = 'review draft', 'Used your default for prior employment. Check for related employers.'
        value = negative_choice(field)
    elif key == 'future_workplace':
        source, reason = 'review draft', 'Your current location may differ from where you plan to work.'
        location = ', '.join(filter(None, (profile.get('city'), profile.get('state'))))
        if location:
            value = _choice(field, location) or location_choice(field, question, profile, job)
    elif question in ('how should we communicate with you', 'preferred method of contact') and profile.get('email'):
        value = _choice(field, 'Email')
        source, reason = 'review draft', 'Proposed the email address in your application. Confirm your preferred channel.'
    elif key == 'notice_period' and profile.get('notice_period') and field.type in ('text', 'textarea'):
        value = profile['notice_period']
        source, reason = 'profile.interview', 'Used your saved notice period.'
    elif rule.policy == 'no':
        if key == 'clearance' and re.search(r'eligible|able to obtain|qualified', question):
            return None
        if key == 'conflict' and re.search(r'\b(?:government|public sector)\b', question):
            public = next((row['value'] for row in rows
                           if row['key'].startswith('experience.') and row['key'].endswith('.company')
                           and re.search(r'\b(?:government|department of|city of|county of|public schools|authority)\b',
                                         row['value'], re.I)), None)
            if public:
                source = 'review draft'
                reason = f'Your default is No. Check whether your work at {public} counts under this definition.'
        details = key in ('referral', 'family') and re.search(
            r'who (?:referred|were you referred)|their name|referrer name|specify (?:name|who)|list all', question)
        if details and not field.required:
            return None
        value = _choice(field, 'N/A') if details else negative_choice(field)
    elif rule.policy == 'yes':
        if key == 'consent':
            question = re.sub(r'\breply [“"\']?stop[”"\']? to opt out\b', '', question)
        if re.search(r"\b(?:cannot|unable|unwilling|disagree|decline|do not (?:agree|consent)|opt out)\b", question):
            return None
        if key in ('workplace', 'schedule', 'travel') and re.search(
                r'\b(?:citizen\w*|clearance|years?|sign|non[ -]?compete|contract|license|using|proof|over 18)\b', question):
            return None
        if key == 'workplace' and profile.get('city') and question.endswith('are you currently based in ' + normalize(profile['city'])):
            return Answer(value=_choice(field, 'Yes'), source='review draft', reason='Check this office against your home city.')
        if key == 'workplace' and (value := location_choice(field, question, profile, job)):
            return Answer(value=value, source='review draft', needs_review=True,
                          reason='Confirm this site or relocation option against your work preferences.')
        if key in ('workplace', 'schedule', 'travel') and re.search(
                r'\b(?:do you (?:currently )?(?:live|reside)|are you (?:currently )?(?:located|based))\b', question
        ) and not re.search(r'\bor (?:are (?:you )?)?(?:willing|open|able) to (?:relocate|relocation|move)\b', question):
            return None
        if key in ('workplace', 'schedule', 'travel') and not re.search(
                r'\b(?:willing|open to relocation|excited to be|can you|able(?: and willing)? to|available (?:for|to)|open to|comfortable|'
                r'would you|acknowledge|does this|work for you|you can accommodate|are you ok(?:ay)?|'
                r'(?:is (?:it|this|that) )?(?:do-?able|feasible)|excited to work|able to accommodate)\b', question):
            return None
        if key == 'acknowledgement' and re.search(r'full name|signature', question):
            if profile.get('first_name') and profile.get('last_name'):
                value = _choice(field, f"{profile['first_name']} {profile['last_name']}")
        elif key == 'travel' and field.type == 'number':
            value = '100'
        else:
            value = _choice(field, 'Yes') or unique_option(field, lambda label: (
                re.match(AFFIRMATIVE, label) or key == 'acknowledgement' and label.startswith('i will read ')))

    if value:
        return Answer(value=value, source=source, reason=reason, needs_review=source == 'review draft')
