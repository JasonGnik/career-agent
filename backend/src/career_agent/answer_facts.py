"""Identify portable career facts without borrowing the employer's context."""

import hashlib
import re

from .application_judgment import normalize, question_category
from .ats_consent import human_only
from .ats_schema import FormField
from .deck_writing import prohibits_writing
from .finder.job_key import normalize_company
from .posting_guard import clean_posting
from .profile_import import PHONE


FACT_PREFIX = 'application.experience.'
TEXT_FIELDS = ('text', 'textarea')

_CONTEXT = re.compile(
    r'\b(?:our|here|(?:join|work(?:ed|ing)? (?:for|with|at)|apply to|at|with|for) us'
    r'(?=$|[?.,:;!)]| (?:before|previously|recently|again|once|today|last|as|to|on|in the past)\b)|'
    r'(?:this|the posted|the advertised) (?:job|role|position|company|employer|organi[sz]ation|'
    r'opportunity|team|location|application|posting|product|platform|office|business)|'
    r'(?:the|your) (?:hiring team|job posting|recruiter)|'
    r'the (?:company|employer|organi[sz]ation|team|platform|product)\b|'
    r'(?:your|the) (?:role|company) (?:at|with|for)|when you (?:join|work with|work for) us|'
    r'in (?:the|this) application|why (?:apply|join)|(?:above|previous) (?:answer|question)|'
    r'if (?:you (?:selected|answered)|applicable|yes|no|so))\b')
_ANSWER_CONTEXT = re.compile(
    r'\byour (?:team|clients?|customers?|platform|systems?|products?|business|roadmap|workflows?|'
    r'opening|company|mission|values)\b')
_BRAND_SUFFIXES = {'studio', 'studios', 'group', 'systems', 'solutions', 'software', 'technologies'}
_IMPLEMENTATIONS = r'(?:implementations?|implementation projects?)'
_KINDS = r'(?:types?|kinds?|categor(?:y|ies))'
_PRIMARY = r'(?:primarily|mainly|mostly|typically|usually|most often|most frequently)'
_MANAGED = r'(?:managed|led|overseen|run|directed)'
_MANAGE = r'(?:manage|lead|oversee|run|direct)'
_SALESFORCE = r'(?:crm\s*/\s*salesforce|salesforce(?: crm)?)'
_TOPICS = {
    'implementation-types-managed': re.compile(
        rf'(?:(?:what|which) {_KINDS} of {_IMPLEMENTATIONS}|'
        rf'(?:describe|list|tell us about) the (?:types|kinds|categories) of {_IMPLEMENTATIONS}) '
        rf'(?:(?:have you|you(?: have|\'ve)?) (?:{_PRIMARY} {_MANAGED}|{_MANAGED} {_PRIMARY})'
        rf'|did you (?:{_PRIMARY} {_MANAGE}|{_MANAGE} {_PRIMARY}))'
        rf'|(?:what|which) (?:are|were) the (?:main|primary|most common) {_KINDS} of {_IMPLEMENTATIONS} '
        rf'you(?: have|\'ve)? {_MANAGED}'
        rf'|(?:describe|list|tell us about) the (?:main|primary|most common) {_KINDS} of {_IMPLEMENTATIONS} '
        rf'you(?: have|\'ve)? {_MANAGED}'),
    'salesforce-experience-level': re.compile(
        rf'(?:(?:what is|what\'s|rate|describe|indicate|select) )?your {_SALESFORCE} '
        rf'(?:experience level|level of experience|proficiency(?: level)?)'
        rf'|{_SALESFORCE} (?:experience level|level of experience|proficiency(?: level)?)'
        rf'|(?:what is|what\'s|rate|describe|indicate|select) your (?:level of experience|proficiency(?: level)?) '
        rf'(?:with|in|using) {_SALESFORCE}'
        rf'|what (?:level of {_SALESFORCE} experience|level of experience (?:with|in|using) {_SALESFORCE}) do you have'
        rf'|rate your {_SALESFORCE} experience'
        rf'|how (?:would you rate|do you rate) your (?:{_SALESFORCE} (?:experience|proficiency)(?: level)?|'
        rf'(?:experience|proficiency) (?:with|in|using) {_SALESFORCE})'
        rf'|how (?:experienced|proficient) are you (?:with|in|using) {_SALESFORCE}'),
}
_CAREER_QUESTION = re.compile(
    r'^(?:(?:describe|summari[sz]e|tell us about|share|explain|list) '
    r'(?:your\b|(?:an? |one )?(?:example|instance|project|time|tool)\b|'
    r'(?:how|what|which|an?|one)\b.*\byou\b)|'
    r'(?:give|provide) (?:an? |one )example\b|'
    r'(?:what|which|how)\b.*\b(?:have you|did you|you(?: have|\'ve)|your experience|your proficiency|'
    r'your background|your responsibilities|your skills)\b|'
    r'(?:what|which)\b.*\byou (?:led|managed|built|implemented|used|supported|onboarded|delivered)\b)')
_QUALIFICATION = re.compile(
    r'\b(?:experience|proficiency|background|skills?|project\w*|tools?|responsibilit\w*|'
    r'implementations?|customers?|clients?|products?|'
    r'managed|led|oversaw|built|designed|developed|implemented|deployed|delivered|used|supported|'
    r'onboarded|trained|tested|achieved|worked|handled|automated|improved|measured|ran|launched|owned|'
    r'migrated|configured|maintained|coordinated|'
    r'you (?:use|manage|lead|build|deliver|design|work|implement|deploy|support|train|test|handle|automate|'
    r'improve|measure|run|launch|own|onboard|migrate|configure|maintain|coordinate))\b')
_PRIVATE_OR_SENSITIVE = re.compile(
    r'\b(?:religion|marriage|(?:medical|health) (?:status|history|condition)|disability|accommodations?|'
    r'citizenship|nationality|criminal|clearance|conflict of interest|non[ -]?compet\w*|'
    r'current (?:employer|job|role|title|pay)|reason for leaving|reference contacts?|'
    r'cover[ _-]?letter|(?:home|mailing|street|email) address|social security|'
    r'phone number|postal code|zip code|password|credential|\bssn\b)\b')


def company_context(text: str, company: str, *, answer: bool = False) -> bool:
    visible = clean_posting(text)[0]
    normalized = normalize(visible)
    if _CONTEXT.search(normalized) or answer and _ANSWER_CONTEXT.search(normalized):
        return True
    name = normalize(clean_posting(company)[0])
    if not name:
        return False
    brand = normalize_company(company).split('-')
    if len(name) == 1:
        return bool(re.search(rf'(?<!\w){re.escape(company.strip())}(?!\w)', visible))
    aliases = {re.escape(name)}
    if all(brand) and sum(map(len, brand)) > 1:
        aliases.add(r'[\W_]*'.join(map(re.escape, brand)))
        if len(brand) == 2 and len(brand[0]) >= 3 and brand[1] in _BRAND_SUFFIXES:
            aliases.add(re.escape(brand[0]))
    return any(re.search(rf'(?<!\w){alias}(?!\w)', normalized) for alias in aliases)


def _question(field: FormField, job: dict) -> str | None:
    if (field.file_upload or field.survey or field.alternative_group or field.description
            or normalize(field.section) in ('employment', 'education', 'experience', 'employment history')
            or job.get('posting_flag') or human_only(field)):
        return None
    label, flagged = clean_posting(field.label)
    if (flagged or not label or len(label) > 350 or '?' in label.rstrip('? ')
            or question_category(label) != 'qualification' or company_context(label, job.get('company', ''))
            or prohibits_writing(job.get('description') or '', [label])):
        return None
    normalized = normalize(label).replace('’', "'").removeprefix('please ').rstrip('?.: ')
    if not _PRIVATE_OR_SENSITIVE.search(normalized):
        return normalized
    return None


def local_fact_key(field: FormField, job: dict) -> str | None:
    if field.type in (*TEXT_FIELDS, 'single_select') and (question := _question(field, job)):
        for topic, pattern in _TOPICS.items():
            if pattern.fullmatch(question):
                return FACT_PREFIX + topic
    return None


def semantic_question(field: FormField, job: dict) -> str | None:
    if field.type not in TEXT_FIELDS or not (question := _question(field, job)):
        return None
    if (_CAREER_QUESTION.search(question) and _QUALIFICATION.search(question)
            and not re.search(r'\b(?:would|could|if you|hypothetical(?:ly)?)\b', question)):
        return question
    if any(pattern.fullmatch(question) for pattern in _TOPICS.values()):
        return question
    return None


def fact_key(field: FormField, job: dict, response_key: str | None) -> str | None:
    if not response_key:
        return None
    if topic := local_fact_key(field, job):
        return topic
    if semantic_question(field, job):
        return FACT_PREFIX + 'observation-' + hashlib.sha256(response_key.encode()).hexdigest()
    return None


def portable_value(text: str, company: str) -> bool:
    if not text.strip() or len(text) > 1600 or clean_posting(text)[1]:
        return False
    return not (company_context(text, company, answer=True) or _PRIVATE_OR_SENSITIVE.search(normalize(text))
                or PHONE.search(text) or re.search(r'https?://|\S+@\S+', text))


def fact_value(field: FormField, job: dict, text: str) -> bool:
    return field.type in (*TEXT_FIELDS, 'single_select') and portable_value(text, job.get('company', ''))
