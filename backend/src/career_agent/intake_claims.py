"""Identity and input constraints for explicit, reviewable interview responses."""
import hashlib
import json
import re
from calendar import month_name
from datetime import date, datetime

from .application_judgment import normalize
from .confirmed_memory import question_family
from .profile_import import is_linkedin_profile

QUALIFICATION_PREFIX = 'application.response.qualification-'
LINKEDIN_KEY = 'identity.linkedin_url'


def answer_format(field):
    q = normalize(field.label).rstrip('?.: ')
    if field.type in ('single_select', 'boolean'):
        return 'choice'
    if field.type == 'date':
        return 'date'
    if re.fullmatch(r'(start|end|graduation) date (month|year)', q):
        return q.split()[-1]
    if re.fullmatch(r'(?:how many |total |number of )?years? (?:of |with |using |in ).*', q):
        return 'years'
    return 'number' if field.type == 'number' else 'text'


def linkedin_question(field):
    family = question_family(field.label)
    return field.type in ('text', 'textarea', 'url') and family and family.topic == 'linkedin'


def normalize_edit(field, value):
    """Keep partial dates editable. Never infer a missing year or day."""
    value = value.strip()
    kind = answer_format(field)
    if kind not in ('month', 'date') and 'start date' not in normalize(field.label):
        return value
    for month in range(1, 13):
        name = month_name[month]
        word = name.casefold()
        spellings = {word, word[:3]}
        spellings.update(word[:i] + word[i:i + 2][::-1] + word[i + 2:] for i in range(len(word) - 1))
        if value.casefold() in spellings:
            return str(month) if kind == 'month' else name
    if kind == 'date':
        for fmt in ('%B %d, %Y', '%b %d, %Y', '%d %B %Y', '%Y/%m/%d'):
            try:
                return datetime.strptime(value, fmt).date().isoformat()
            except ValueError:
                continue
    return value


def valid_value(field, value):
    if linkedin_question(field):
        return is_linkedin_profile(value)
    kind = answer_format(field)
    if kind == 'date':
        try:
            return date.fromisoformat(value).isoformat() == value
        except ValueError:
            return False
    if kind == 'month':
        return bool(re.fullmatch(r'0?[1-9]|1[0-2]', value))
    if kind == 'year':
        return bool(re.fullmatch(r'(19|20)[0-9]{2}', value))
    if kind in ('number', 'years'):
        return bool(re.fullmatch(r'[0-9]{1,12}(?:\.[0-9]+)?', value)) and (
            kind != 'years' or float(value) <= 100)
    return bool(value.strip())


def history_slot(field):
    return re.fullmatch(r'(company-name|title|duties|responsibilities|start-date-month|start-date-year|'
                        r'end-date-month|end-date-year)-(\d+)', field.name)


def previous_interview(question, company):
    return company and re.fullmatch(
        rf'have you (?:ever |previously )?interviewed (?:at|with|for) (?:{re.escape(company)}|us|our company)(?: before)?',
        question)


def intake_key(field, job, response, *, canonical_interview=False):
    """Refine existing reuse boundaries. Share exact employer history and policy across its openings."""
    if not response or response == LINKEDIN_KEY or response.startswith(QUALIFICATION_PREFIX):
        return response
    q = normalize(field.label).rstrip('?.: ')
    company = normalize(job['company'])
    section = field.section
    scope = response
    description = field.description
    if (canonical_interview and field.type in ('boolean', 'single_select') and previous_interview(q, company)
            and normalize(description).rstrip(' .…') in ('', 'select', 'choose one')):
        scope = ('previous-interview', company)
        section = description = ''
    elif slot := history_slot(field):
        scope = ('employment', slot[0], q)
    elif re.fullmatch(r'(?:sat|act|gre) score|gpa \((?:undergraduate|graduate|doctorate)\)', q):
        scope = ('education', q)
    elif re.fullmatch(r'do you know anyone currently at [\w .&-]+', q):
        scope = ('acquaintance', q)
    elif company and (q == 'ai policy for application' or (
            company in q and re.search(r'\b(interviewed|worked|employed|consulted|employment history|know anyone)\b', q)
            and not re.search(r'\b(this role|this position|job|location|team|office)\b', q))):
        scope = (company, field.label)
    elif section in ('Employment', 'Education', 'Experience'):
        scope = (response, job.get('url'), field.id)
    elif re.fullmatch(r'(?:start|end) date (?:month|year)|title|company name|employer|'
                      r'additional information|please specify|description|duties|responsibilities', q):
        scope = (job.get('url'), field.id, q)
    elif re.search(r'\b(?:this (?:job|role|position)|the role|the position|here|above|below|'
                   r'this location|your area|this office|these requirements|this opportunity)\b', q):
        scope = (job.get('url'), field.id, q)
    elif re.search(r'\b(?:our|us at|policy|attest|certify|confirm)\b', q):
        scope = (company, field.label)
    identity = [scope, section, description, answer_format(field),
                sorted(normalize(o.label) for o in field.options if o.value) if field.options else
                ['no', 'yes'] if field.type == 'boolean' else []]
    return 'application.response.intake-' + hashlib.sha256(json.dumps(identity).encode()).hexdigest()


OFFICE_KEY = 'application.response.relocation-and-office'
OFFICE_QUESTION = 'Are you willing to relocate to the job location and work in the office at any cadence, including hybrid?'
OFFICE_REVIEW = 'Decide separately for each job'
WORKPLACE = re.compile(r'\b(?:offices?|on[ -]?site|in[ -]person|hybrid|relocat\w*|commut\w*)\b')


def office_preference(field):
    if field.type not in ('boolean', 'single_select', 'text', 'textarea') or field.survey or field.file_upload:
        return False
    if field.type == 'single_select' and sorted(normalize(o.label) for o in field.options if o.value) != ['no', 'yes']:
        return False
    label = normalize(field.label)
    if not WORKPLACE.search(label):
        return False
    if field.description or label.count('?') > 1 or re.search(
            r'\b(?:travel|trips?|customer|client|own expense|cost|reimbursement|assistance|package|'
            r'weekends?|saturdays?|sundays?|nights?|overtime|shifts?|hours?|availability|license|clearance|'
            r'sponsorship|visa|authori\w+|eligible|legal\w*|residen\w*|tax|within|immediately|before|'
            r'citizen\w*|proof|non[ -]?compet\w*|sign\w*|contract\w*|agreement\w*|certif\w*|disclos\w*|'
            r'and (?:are|can|have|do|will|would) you|and (?:provide|submit|accept|confirm)|'
            r'previous|interview|currently work|without|not|no|never|unable|unwilling|remote only|'
            r'elected|public office|political|how|where|which|what|why|describe|explain|experience|years?|months?|'
            r'preferred|preferences?|if so|if yes|personal vehicle|own car|drive|valid|passport|drug|background|'
            r'vaccin\w*|security|accommodations?|reasonable|essential functions|and also|additionally|excited)\b', label):
        return False
    if (re.search(r'\b(?:local|currently|located|based in|reside|live in|living)\b', label)
            and re.search(r'\b(?:are you|do you|candidates?)\b.{0,30}\b(?:local|located|based|reside|live|living)\b', label)
            and not re.search(r'\bor (?:are you )?(?:willing|open|able) to relocate\b', label)):
        return False
    intent = re.search(
        r'\b(?:are you|would you be|will you be|can you|could you|does this|is this) '
        r'(?:willing|open|comfortable|ok|able|work|come|meet|commute|commit|align|fit|acceptable)\b|'
        r'\bor (?:are you )?(?:willing|open|able) to relocate\b', label)
    if not intent:
        return False
    # A workplace mentioned in the preamble does not determine what the applicant is agreeing to.
    return bool(WORKPLACE.search(label, intent.start())
                or re.fullmatch(r'(?:(?: with| to)? (?:this|that)(?: (?:arrangement|schedule|requirement))?|'
                                r' (?:for you|your schedule))?\??', label[intent.end():]))


def shared_key(field, job, response):
    if response and office_preference(field):
        return OFFICE_KEY
    if (response and field.section == 'Education' and not field.description
            and field.type in ('number', 'text') and re.fullmatch(r'(start|end)-(month|year)--0', field.name)
            and answer_format(field) in ('month', 'year')):
        return 'application.response.education-' + field.name
    return intake_key(field, job, response, canonical_interview=True)
