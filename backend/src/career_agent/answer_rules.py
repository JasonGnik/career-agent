"""Ordered application question catalog and candidate-controlled Review defaults."""
import re
from dataclasses import dataclass
from datetime import date

from .application_judgment import eligibility_question, normalize
from .ats_consent import biometric, restrictive_agreement_answer
from .ats_drafting import (Answer, DECLINE_OPTIONS, US, _choice, _country_answer, compatible_answer,
                           outside_applicant_section, residence_conflict)
from .ats_locations import label_country
from .career_interview import parsed_edit
from .posting_guard import clean_posting
from .deck_age import age_answer, age_requirement
from .deck_answers import (NEEDS_AUTHORIZATION, NYC, SF, clearance_answer, confirmed_interview_answer, discovery_answer, eligibility_choice,
                           eligibility_key, eligibility_profile_value, question_context, remembered_choice, salary_answer,
                           us_work_status)
from .deck_screening import RESIDENCE_IN, residence_answer
from .employment_history import NEVER
from .finder.salary import AMOUNT, amount
from .intake_claims import linkedin_question
from .profile_import import STATE_ABBREVIATIONS, is_linkedin_profile
from .profile_projection import country_name


@dataclass(frozen=True)
class Rule:
    policy: str
    pattern: str
    setting: str = ''


MILITARY = re.compile(r'\b(?:army|navy|air force|marines?|marine corps|coast guard|national guard|military|armed forces|'
                      r'veteran|servicemember|sergeant|lieutenant|platoon)\b', re.I)
NO_SERVICE = re.compile(r'(?:no, )?(?:i am )?not a veteran(?: or active(?: duty)? member.*)?|no military service')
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
    'job_board': Rule('rule', r'^(?:where|how) did you (?:first )?(?:hear|find|learn)|^source of application|^where have you learned about|^where have you seen .* prior to applying|^(?:please )?tell us how you heard about'),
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
    'clearance': Rule('verified', r'\bclearances?\b'),
    'conflict': Rule('no', r'government (?:official|employee|agency)|(?:worked|employed).*(?:government|public sector)|conflict of interest', 'no_conflicts'),
    'referral': Rule('no', r'\b(?:referred|referrals?|referrer)\b|if .*employee.*name', 'no_referrals'),
    'family': Rule('no', r'\b(?:related to|relatives?|family member|personal relationship|family relationship|personal and professional connections)\b', 'no_referrals'),
    'applied': Rule('no', r'\b(?:previously applied|applied (?:to|at|here|for|before))\b'),
    'ties': Rule('no', r'\b(?:affiliations?|affiliated with us|know (?:anyone|anybody|someone|any employees?)|'
                 r'ever interviewed|previously interviewed|interviewed (?:at|with|for|here)|'
                 r'(?:outstanding|pending|competing|other|active|current|any) (?:job )?(?:offers?|deadlines?)|'
                 r'offer deadlines?|currently (?:work|working) (?:for|at)|(?:are you|currently) (?:an? )?(?:current )?employee of)\b'),
    'prior_employment': Rule('draft', r'\b(?:worked (?:for|at|here)|been employed|been an employee|former (?:.+ )?employee|employment history$|'
                             r'(?:ever been a volunteer at|are you a current .+ employee|were you previously an? .+ employee)|'
                             r'previous employee|current or previous .+ employee|previously employed|ever been,? an employee)\b', DRAFT),
    'future_workplace': Rule('draft', r'(?:which|what) city and state .*work(?:ing)? from|where will you (?:be )?work(?:ing)? from', DRAFT),
    'travel': Rule('yes', r'\btravel(?:ling|ing)?\b', LOCATION),
    'schedule': Rule('yes', r'\b(?:weekends?|on[ -]call|overtime|shifts?|schedule|work nights|commit to (?:a )?(?:part|full)[ -]time|'
                     r'(?:work(?:ing)?|core|office|business) hours|work (?:during|outside).*(?:hours|time zone)|'
                     r'work(?:ing)? (?:in |on )?(?:[epcm][ds]?t|utc|gmt|cet|(?:pacific|central|eastern|mountain) time))\b', LOCATION),
    'workplace': Rule('yes', rf'\b(?:commut\w*|relocat\w*|{RESIDENCE_IN}[a-z ]+ or willing to move|(?<!microsoft )offices?|'
                       r'on[ -]?site|in[ -]person|approved location|hybrid|flexwork|work remotely|work at any location)\b', LOCATION),
    'acknowledgement': Rule('yes', r'\b(?:acknowledg\w*|agree|arbitration agreement|indicate your agreement|attest|certify|i (?:confirm|understand|accept|affirm)|'
                            r'signature|applicant declaration)\b', AGREE),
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
    'residence': Rule('verified', r'\b(?:reside|resident of|residence|live in|location|located|based in|work arrangement|city and state|state & country|time ?zone)\b'),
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
    if (question == 'from where do you intend to work' and field.type in ('text', 'textarea')
            and re.match(r'(?:please )?(?:list |provide )?(?:your )?city and state\b', question_context(field))):
        return 'future_workplace'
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
    if len(found) == 1 and sum(o.value == found[0] for o in field.options) == 1:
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
            label = label.replace('’', "'").replace("don't", 'do not')
            if re.match(r'no,? i (?:have never had|do not have) a disability\b', label):
                return 'no'
            if re.match(r'yes,? i have a disability\b', label):
                return 'yes'
            return label
        return unique_option(field, lambda label: disability(label) == disability(choice))
    if key == 'ethnicity' and choice in ('hispanic or latino', 'hispanic or latinx'):
        return unique_option(field, lambda label: re.match(r'(?:hispanic|latin[aox])\b', label))
    if key == 'hispanic_or_latino' and choice in ('yes', 'no'):
        return unique_option(field, lambda label: label == choice or label.startswith(choice + ', '))
    return unique_option(field, lambda label: label == choice)


def not_a_veteran(field, rows):
    """The plain no-service choice, when nothing on the résumé mentions military service."""
    if any(MILITARY.search(str(row['value'])) for row in rows):
        return None
    return unique_option(field, lambda label: NO_SERVICE.fullmatch(label))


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


def disclosure_fallback(field):
    if (field.type not in ('boolean', 'single_select', 'multi_select') or outside_applicant_section(field)
            or eligibility_question(field)):
        return None
    kind = category(field)
    if kind in DISCLOSURES or field.survey:
        if value := disclosure(field, kind, 'Decline to answer'):
            return Answer(value=value, source='review draft',
                          reason='No matching interview disclosure. Check the proposed response.')


def work_status_answer(field, question, profile, job, country, cfg, interview):
    if field.type not in ('boolean', 'single_select', 'multi_select'):
        return None
    if (not field.survey and field.type in ('boolean', 'single_select')
            and question_context(field).rstrip(' .…') in ('', 'select', 'choose one')
            and (interview or {}).get('work_authorization.status') in ('us_citizen', 'us_permanent_resident')
            and (profile.get('visa_sponsorship') or {}).get('United States') is False
            and (profile.get('work_authorization') or {}).get('United States') is True):
        conditional = re.fullmatch(
            r'if applying for new york: will you require visa sponsorship either now or in the future '
            r'in order to work in the us\? \(applying for brussels\? select no\.\)', question)
        maintenance = re.fullmatch(
            r'will you now,? or in the future,? require visa sponsorship to maintain work eligibility'
            r'(?:\? \(i\.e\. f1, h1b, etc\.\))?', question)
        if conditional or (maintenance and (country == 'United States' or (
                not country and profile.get('country') == 'United States'
                and re.search(r'\bnew york, ny\b', normalize(job.get('location') or ''))
                and re.search(r'\bnyc location\b', normalize(job.get('description') or ''))))):
            if value := remembered_choice(field, 'No'):
                return Answer(value=value, source='review draft', needs_review=True,
                              reason='Based on your US work rights. Confirm you’re applying for the US location.')
    if (country == 'United States' and (interview or {}).get('work_authorization.status') in (
            'us_citizen', 'us_permanent_resident') and (profile.get('visa_sponsorship') or {}).get(country) is False
            and (profile.get('work_authorization') or {}).get(country) is True
            and question == ('are you currently eligible to work in the country outlined for this position, '
                             f"and authorized to work for {normalize(job.get('company', ''))} on an ongoing indefinite basis")
            and question_context(field).rstrip(' .…') in ('', 'select', 'choose one')):
        return Answer(value=remembered_choice(field, 'Yes'), source='review draft',
                      reason='Check your unrestricted US work status against the location of this role.')
    if key := eligibility_key(field, job.get('company', ''), country):
        if text := eligibility_profile_value(profile, key):
            if value := eligibility_choice(field, key, text):
                return Answer(value=value, source='profile.' + key.replace(':', '.'), needs_review=False,
                              reason='Matched your work eligibility profile.')
    if (question_context(field).rstrip(' .…') in ('', 'select', 'choose one') and re.fullmatch(
            rf'(?:do|will|would) you (?:now,? or (?:will you )?in the future,? )?{NEEDS_AUTHORIZATION}'
            rf'(?: to (?:legally )?work(?: legally)?)? in (?:the )?{US}', question)):
        if fact := _country_answer(profile, 'work_authorization', 'United States'):
            value = remembered_choice(field, 'No' if fact[1] == 'Yes' else 'Yes')
            if value:
                return Answer(value=value, source='review draft', reason='Used your US work authorization answer.')
    return us_work_status(field, question, profile, cfg, country, interview)


def location_choice(field, question, profile, job):
    if not field.options:
        return None
    city = normalize(profile.get('city') or '')
    current = re.search(r'\b(?:current (?:home|location)|commutable|commuting distance|where you live)\b', question)
    preference = re.search(r'\b(?:prefer\w*|planning (?:on working|to work) from|ideal(?:ly)?)\b', question)
    if preference and not current:
        answers = profile.get('answers', {})
        arrangement = normalize(answers.get('Preferred work arrangement') or '')
        if arrangement and 'office' not in question:
            def matches_arrangement(label):
                return label == arrangement or (arrangement == 'remote' and
                        re.fullmatch(r"(?:i['’]d |i would )?work remotely", label))

            if value := unique_option(field, matches_arrangement):
                return value
        preferred = normalize(answers.get('Preferred work location') or '')
        if preferred and (value := unique_option(field, lambda label: label == preferred)):
            return value
    if (not current and not preference and re.search(
            r'which office|which of our offices|which location|^office location$', question)):
        locations = normalize(job.get('location') or '')
        sites = {site.partition(',')[0].strip().removesuffix(' city') for site in locations.split(';')}

        def listed(label):
            name = re.sub(r"^i['’]d work (?:hybrid )?from ", '', label).removesuffix(' hq')
            city, _, state = name.partition(', ')
            return city.removesuffix(' city') in sites or bool(state and f'{city} ({state})' in locations)

        matches = [o.label for o in field.options if o.value and listed(normalize(o.label))]
        if matches and (len(matches) == 1 or field.type == 'multi_select'):
            return remembered_choice(field, '\n'.join(matches))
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
    if profile.get('willing_to_relocate') is False:
        return None
    return unique_option(field, lambda label: (
        re.search(r"\b(?:willing to|would|open to|plan to|i['’]d) (?:relocat(?:e|ing|ion)|mov(?:e|ing))\b", label)
        and not re.search(r'\b(?:not willing|not open|not plan|would not|already|never|cannot)\b', label)))


def reusable_edit(field, value, job):
    if (not value or field.file_upload or field.alternative_group or job.get('posting_flag')
            or outside_applicant_section(field) or clean_posting(field.label + ' ' + field.description)[1]):
        return None
    key = category(field)
    if key == 'clearance':
        never = clearance_answer(field, {}, {'ever_held_clearance': False})
        if never and never.source.endswith('.ever_held_clearance') and never.value == value:
            return parsed_edit([], 'application.answer_preferences.ever_held_clearance', 'No')
    if key == 'age' and (requirement := age_requirement(field)):
        if (requirement['years'] == '18' and requirement['comparison'] in ('over', 'above', 'older than')
                and not requirement['days'] and value == _choice(field, 'Yes')):
            return parsed_edit([], 'application.answer_preferences.over_18', 'Yes')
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


CONTACT_FIELDS = {
    'first name (given name)': 'first_name', 'last name (family name)': 'last_name',
    'primary phone': 'phone', 'mobile phone': 'phone',
    'address 1': 'street_address', 'address1': 'street_address', 'county': 'county', 'region/state': 'state',
}


def contact_detail(field, question, profile):
    if field.survey or field.description or field.type not in ('text', 'phone', 'single_select'):
        return None
    value = None
    if key := CONTACT_FIELDS.get(question):
        if profile.get(key) and not residence_conflict((key,), profile):
            value = _choice(field, profile[key])
    elif field.type == 'single_select':
        if question == 'country' and profile.get('country') and not residence_conflict(('country',), profile):
            value = _choice(field, profile['country'], country_options=True)
        elif question == 'phone device type' and profile.get('phone'):
            if value := unique_option(field, lambda label: label == 'mobile'):
                return Answer(value=value, source='review draft', reason='Check whether the saved number is a mobile phone.')
        elif question in ('country phone code', 'phone country code'):
            country, code = profile.get('phone_country'), profile.get('phone_country_code')
            if country and code:
                suffix = f' ({code})'
                value = unique_option(field, lambda label: label.endswith(suffix) and
                                      country_name(label.removesuffix(suffix)).casefold() == country_name(country).casefold())
    if value:
        return Answer(value=value, source='review draft', reason='Check the contact details from your profile.')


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
        pattern = {'mm/dd/yyyy': '%m/%d/%Y', 'dd/mm/yyyy': '%d/%m/%Y'}.get(normalize(field.placeholder))
        value = today.strftime(pattern) if field.type == 'text' and pattern else today.isoformat()
        return Answer(value=value, source='review draft', reason='Used today’s date for the disclosure.')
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


def profile_menu(field, question, profile, interview, rows, job, cfg):
    if field.type not in ('single_select', 'multi_select') or field.survey:
        return None
    if normalize(field.section) == 'work authorization & preferences':
        field = field.model_copy(update={'section': ''})
    if eligibility_question(field):
        return None
    prefs = profile.get('answer_preferences', {})
    value = None
    if question in ('earliest start date from offer', 'notice period'):
        if notice := re.fullmatch(r'(\d+) weeks?', normalize(profile.get('notice_period') or '')):
            def includes_notice(label):
                weeks = re.fullmatch(r'(\d+)(?:\s*[-–]\s*(\d+))? weeks?', label)
                return weeks and int(weeks[1]) <= int(notice[1]) <= int(weeks[2] or weeks[1])
            value = unique_option(field, includes_notice)
            reason = 'Check this start window against your saved notice period.'
    elif question == 'preferred employment type':
        wanted = interview.get('employment_types', ())
        preferred = job.get('employment_type')
        if field.type == 'single_select' and preferred in wanted:
            wanted = [preferred]
        labels = [o.label for o in field.options if normalize(o.label).replace('-', '_').replace(' ', '_') in wanted]
        value = _choice(field, '\n'.join(labels)) if labels else None
        reason = 'Check the employment types you selected in your interview.'
    elif question == 'which type of employment arrangement are you open to for this role':
        wanted = set(interview.get('employment_types', ()))
        employee = bool(wanted & {'full_time', 'part_time'})
        if employee and 'contract' in wanted:
            value = remembered_choice(field, 'Open to either W2 or 1099')
        elif employee:
            value = unique_option(field, lambda label: label in ('w2 employee', 'w-2 employee'))
        elif 'contract' in wanted:
            value = remembered_choice(field, '1099 Contractor')
        reason = 'Your interview lists employment types. Confirm the proposed arrangement for this role.'
    elif question == 'salary expectations' and prefs.get('accept_compensation'):
        estimate = salary_answer(field.model_copy(update={'type': 'number'}), question, job, cfg)
        if estimate.value and str(estimate.value).isdigit() and '(USD)' in estimate.reason:
            def includes_salary(label):
                band = re.fullmatch(rf'\$({AMOUNT})\s*[-–]\s*\$({AMOUNT})', label)
                return band and amount(band[1]) <= int(estimate.value) < amount(band[2])
            value = unique_option(field, includes_salary)
            reason = estimate.reason
    elif question == 'gpa (undergraduate)' and interview.get('degree.held') == 'bachelor':
        degrees = [r for r in rows if r['key'].startswith('education.') and r['key'].endswith('.degree')]
        saved = str(prefs.get('gpa'))
        if (len(degrees) == 1 and re.search(r'\bbachelor', degrees[0]['value'], re.I)
                and re.fullmatch(r'[0-3](?:\.\d+)?|4(?:\.0+)?', saved)):
            value = remembered_choice(field, f'{float(saved):.1f} out of 4.0')
            reason = 'Rounded the saved GPA to one decimal. Confirm the degree and scale.'
    elif question in ('gpa (graduate)', 'gpa (doctorate)') and interview.get('degree.held') == 'bachelor':
        value = unique_option(field, lambda label: label in (
            'not applicable', 'other/not applicable', 'not applicable/do not recall'))
        reason = 'Your highest reported degree is a bachelor’s. Confirm that this GPA does not apply.'
    if value:
        return Answer(value=value, source='review draft', reason=reason)


def policy_choice(field, question, prefs):
    if not prefs.get(AGREE) or field.survey or field.type not in ('single_select', 'multi_select', 'boolean'):
        return None
    if (question in ('gdpr', 'note to california residents')
            and re.search(r'personal (?:data|information)', question_context(field))):
        return unique_option(field, lambda label: label in ('acknowledge', 'acknowledge / confirm'))
    if question.startswith('please note that some positions may not be authorized or eligible for sponsorship') and (
            question.endswith('to signify that you have read and understand this notice')):
        return remembered_choice(field, 'Acknowledge')
    if question == 'ai policy for interviewers' and 'if you have read and agree' in question_context(field):
        return remembered_choice(field, 'Yes')
    if question == ('if yes you will require sponsorship: are you willing to answer questions to help the '
                    'company evaluate potential sponsorship of a work visa'):
        return remembered_choice(field, 'Yes')


OFFICE_VISIT = (r'(?:(?:able|willing) to|can) (?:work (?:in|from)|commute to) (?:our|the) office'
                r'(?: (?:for )?(?:once|twice|(?:two|three|[1-5]) days) (?:a|per) week)?')


def workplace_requirement(field, question, key, prefs):
    if key not in ('workplace', 'schedule', 'travel') or not prefs.get(LOCATION):
        return False
    wording = re.sub(r'\b(?:please )?confirm you (?:are able to|can) |meet (?:this|these|the) '
                     r'(?:(?:in-office|travel|scheduling) )?requirements?\b', '', question)
    wording = re.sub(r"\bif you need an accommodation, we(?:['’]ll| will) (?:work|partner) with you[^?.!]*\. ", '', wording)
    if visit := re.fullmatch(rf'({RESIDENCE_IN}[a-z ]+|are you (?:able|willing) to (?:travel|relocate|commute)) '
                             rf'and {OFFICE_VISIT}', question):
        wording = visit[1]
    return wording != question and not eligibility_question(field.model_copy(update={'label': wording}))


def biometric_review(field):
    decline = unique_option(field, lambda label: bool(re.match(r'^(?:no$|i (?:do not consent|decline)\b)', label)))
    return Answer(value=decline, source='review draft',
                  reason='Review this biometric check. Declining may prevent you from continuing.')


def rule_answer(field, profile, job, rows, today, applied=False, *, cfg=None, country='', interview=None):
    if biometric(field):
        return biometric_review(field)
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
    if 'highest' in question and field.type == 'single_select':
        if answer := confirmed_interview_answer(field, question, interview, prefs):
            return answer
    if prefs.get(DRAFT, True) and (proposal := profile_menu(field, question, profile, interview or {}, rows, job, cfg)):
        return proposal
    if value := policy_choice(field, question, prefs):
        return Answer(value=value, source='review draft', reason='Check the employer’s terms before you agree.')
    if (prefs.get(LOCATION) and field.type in ('text', 'textarea')
            and re.fullmatch(r'given we sponsor your visa, are you able to relocate to [a-z, ]+', question)):
        return Answer(value='Yes, I’m willing to relocate.', source='review draft',
                      reason='This answers only the relocation question. Check whether sponsorship applies.')
    if (key == 'other' and question == 'which of the following communities do you belong to? please select all that apply'
            and (value := remembered_choice(field, 'I prefer not to answer'))):
        return Answer(value=value, source='review draft', reason='Check whether you’d prefer to share these details.')
    if eligibility_question(field) and not workplace_requirement(field, question, key, prefs):
        if (field.type in ('single_select', 'boolean') and not field.survey
                and question == 'will you require the company to sponsor a visa or work permit now or in the future'
                and question_context(field).rstrip(' .…') in ('', 'select', 'choose one')
                and (country == 'United States' or (
                    not country and normalize(job.get('location') or '') == 'new york; united states'
                    and re.search(r'[-–—] new york$', normalize(job.get('title') or ''))))
                and (interview or {}).get('work_authorization.status') in ('us_citizen', 'us_permanent_resident')
                and (profile.get('work_authorization') or {}).get('United States') is True
                and (profile.get('visa_sponsorship') or {}).get('United States') is False
                and (value := remembered_choice(field, 'No'))):
            return Answer(value=value, source='review draft', needs_review=True,
                          reason='Your US work status covers the US role. Check the location before applying.')
        if answer := confirmed_interview_answer(field, question, interview, prefs):
            return answer
        if key not in ('criminal_history', 'noncompete', 'age'):
            return work_status_answer(field, question, profile, job, country, cfg, interview)
    if prefs.get(DRAFT, True) and (detail := contact_detail(field, question, profile)):
        return detail
    if detail := applicant_detail(field, question, profile, today, job.get('company', '')):
        return detail
    if key == 'travel' and (match := re.fullmatch(
            r'do you currently reside in ([a-z ]+), ([a-z]{2}), and can travel on-site to .+', question)):
        if profile.get('state') and not residence_conflict(('state',), profile) and (
                normalize(profile['state']) in map(str.lower, STATE_ABBREVIATIONS.values())
                and normalize(profile['state']) != match[2]):
            return Answer(value=remembered_choice(field, 'No'), source='review draft',
                          reason='Your state differs from the required current residence.')
        return None
    if key == 'workplace':
        question = re.sub(r'\s*/\s*(?=(?:willing|open|able) to (?:relocat|mov))', ' or ', question)
    source, reason = 'standing rule', 'Used your standing application preference.'
    value = None
    if (key == 'residence' and prefs.get(LOCATION) and field.options
            and (re.search(r'\b(?:ideal|preferred) work location|work arrangement', question)
                 or question in ('what is your current location status', 'where are you currently located',
                                 'which location are you applying for')
                 or question.endswith('please indicate your location status'))
            and (site := location_choice(field, question, profile, job))):
        return Answer(value=site, source='review draft', reason='Check the proposed location or relocation option.')
    if (key == 'residence' and prefs.get(LOCATION) and field.type in ('text', 'textarea')
            and re.search(r'\bare you (?:currently )?local to\b', question) and 'willing to work' in question
            and re.search(r'\b(?:on[ -]?site|office|in[ -]person)\b', question)
            and profile.get('city') and profile.get('willing_to_relocate') is not False):
        return Answer(value=f"I’m based in {profile['city']} and willing to relocate to work on site.",
                      source='review draft', reason='Check your location and willingness to relocate.')
    if key == 'residence':
        if (question == 'what is your location' and field.options and profile.get('country')
                and not residence_conflict(('country',), profile)):
            return Answer(value=remembered_choice(field, profile['country']), source='review draft',
                          reason='Check the country against where you plan to work.')
        return residence_answer(field, question, profile, {}, job)
    if rule.policy == 'interview':
        source, reason = 'profile.interview', 'Matched your saved interview answer.'
        if key in DISCLOSURES:
            value = disclosure(field, key, profile.get('eeo', {}).get(key))
            if not value and key == 'veteran' and normalize(profile.get('eeo', {}).get(key) or '') in (
                    'not a protected veteran', 'i am not a protected veteran', 'no'):
                value = not_a_veteran(field, rows)
                source = 'review draft'
                reason = 'You said you are not a protected veteran and your résumé shows no service. Check this.'
                if not value:
                    value = disclosure(field, key, 'Decline to answer')
                    reason = 'Your protected veteran status does not establish military service. Check this choice.'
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
            value = language_choice(field, prefs.get(key), question)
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
    elif key == 'language' and (saved := prefs.get('languages')):
        if match := re.fullmatch(r'(?:can|do) you speak ([a-z ]+?) fluently|are you fluent in ([a-z ]+)', question):
            language = re.escape(match[1] or match[2])
            if re.search(rf'(?:^|[,;\n])\s*{language}[ (:\-]+(?:native|fluent|bilingual)\)?\s*(?:$|[,;\n])',
                         normalize(saved)):
                value = remembered_choice(field, 'Yes')
                source, reason = 'review draft', 'Check this against your saved language proficiency.'
    elif key == 'age':
        return age_answer(field, cfg.date_of_birth if cfg else None, today=today, over_18=prefs.get('over_18'))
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
            for board in ('LinkedIn', 'LinkedIn Jobs', 'Indeed', 'Glassdoor', 'Built In', 'ZipRecruiter'):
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
        agreement = restrictive_agreement_answer(question, profile.get('has_restrictive_agreement'), job.get('company', ''))
        if profile.get('has_restrictive_agreement') is False and re.fullmatch(
                r'are you subject to a restrictive covenant, such as a non-compete or a non-solicit, '
                r'with a current or former employer', question):
            agreement = 'No'
        if not agreement:
            return None
        source, reason = 'review draft', 'Check whether any agreement limits this role.'
        value = remembered_choice(field, agreement)
    elif key == 'prior_employment':
        if re.search(r'worked (?:at|for) (?:a|an) ', question):
            return None
        source, reason = 'review draft', 'Used your default for prior employment. Check for related employers.'
        value = negative_choice(field)
    elif key == 'future_workplace':
        if residence_conflict(('city', 'state'), profile):
            return None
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
        if key == 'conflict' and re.search(r'\b(?:government|public sector)\b', question):
            public = next((row['value'] for row in rows
                           if row['key'].startswith('experience.') and row['key'].endswith('.company')
                           and re.search(r'\b(?:government|department of|city of|county of|public schools|authority)\b',
                                         row['value'], re.I)), None)
            if public:
                broad_history = re.match(
                    r'have you ever (?:worked for|been (?:directly )?employed by) (?:\(1\) )?(?:any |a )?government\b',
                    question)
                agency = re.search(r'\b(?:department of|city of|county of|public schools|state of)\b', public, re.I)
                authority = 'authority' in normalize(public) and any(
                    re.search(r'\b' + re.escape(name) + r'\b', public, re.I) for name in STATE_ABBREVIATIONS)
                if broad_history and (agency or authority) and ' and ' not in question:
                    return Answer(value=remembered_choice(field, 'Yes'), source='review draft',
                                  reason=f'Check whether your employment at {public} counts under this definition.')
                source = 'review draft'
                reason = f'Your default is No. Check whether your work at {public} counts under this definition.'
        details = key in ('referral', 'family') and re.search(
            r'who (?:referred|were you referred)|their name|referrer name|specify (?:name|who)|list all', question)
        if details and not field.required:
            return None
        if key == 'referral' and question.startswith('if you were referred'):
            details = True
        value = _choice(field, 'N/A') if details else negative_choice(field)
    elif rule.policy == 'yes':
        if key == 'consent':
            question = re.sub(r'\breply [“"\']?stop[”"\']? to opt out\b', '', question)
        if re.search(r"\b(?:cannot|unable|unwilling|disagree|decline|do not (?:agree|consent)|opt out)\b", question):
            return None
        if key in ('workplace', 'schedule', 'travel') and re.search(
                r'\b(?:citizen\w*|clearance|years?|sign|non[ -]?compete|contract|license|using|proof|over 18)\b', question):
            return None
        if key in ('workplace', 'schedule', 'travel') and (local := re.search(
                rf'\b({RESIDENCE_IN}[a-z ]+?(?:, [a-z]{{2}})?)(?: (?:metro )?area)?,? and '
                r'((?:able|can|willing|have time)\b.*)', question)):
            residence = residence_answer(field, local[1], profile, {}, job)
            if not residence:
                return None
            if residence.value != _choice(field, 'No') and not re.fullmatch(OFFICE_VISIT, local[2]):
                return None
            return Answer(value=residence.value, source='review draft',
                          reason='Check your current residence and the required work schedule.')
        if (key == 'workplace' and profile.get('city') and not residence_conflict(('city',), profile)
                and (sites := re.search(r'\bare you currently based in ([a-z ]+)$', question))):
            city = normalize(profile['city'])
            places = sites[1].split(' or ')
            home = next((pattern for pattern in (NYC, SF) if re.fullmatch(pattern, city)), re.escape(city))
            if any(re.fullmatch(home, place) for place in places):
                value = _choice(field, 'Yes') or location_choice(field, question, profile, job)
            else:
                cities = {normalize(o.label).partition(',')[0] for o in field.options if ',' in o.label}
                if set(places) <= cities or (len(places) == 1 and label_country(places[0]) == 'United States'
                                             and places[0].title() not in STATE_ABBREVIATIONS
                                             and country_name(places[0]) != 'United States'):
                    value = _choice(field, 'No')
            if value:
                return Answer(value=value, source='review draft', reason='Check the listed offices against your home city.')
        if key == 'workplace' and (value := location_choice(field, question, profile, job)):
            return Answer(value=value, source='review draft', needs_review=True,
                          reason='Confirm this site or relocation option against your work preferences.')
        if key in ('workplace', 'schedule', 'travel') and re.search(
                r'\b(?:do you (?:currently )?(?:live|reside)|are you (?:currently )?(?:located|based))\b', question
        ) and not re.search(r'\bor (?:are (?:you )?)?(?:willing|open|able) to (?:relocate|relocation|move)\b', question):
            return None
        if key in ('workplace', 'schedule', 'travel') and not re.search(
                r'\b(?:willing|open to relocation|excited to be|are you happy commuting|can you|able(?: and willing)? to|available (?:for|to)|open to|comfortable|'
                r'would you|acknowledge|does (?:this|that align)|i understand|work for you|you can accommodate|are you ok(?:ay)?|'
                r'confirm you can commit|(?:is (?:it|this|that) )?(?:do-?able|feasible)|excited to work|able to accommodate)\b', question):
            return None
        if key == 'acknowledgement' and re.search(r'full name|signature', question):
            if profile.get('first_name') and profile.get('last_name'):
                value = _choice(field, f"{profile['first_name']} {profile['last_name']}")
        elif key == 'travel' and field.type == 'number':
            value = '100'
        else:
            value = _choice(field, 'Yes') or unique_option(field, lambda label: (
                re.match(AFFIRMATIVE, label) or key == 'acknowledgement'
                and label.startswith(('i will read ', 'i have read and agree to '))))

    if value:
        return Answer(value=value, source=source, reason=reason, needs_review=source == 'review draft')
