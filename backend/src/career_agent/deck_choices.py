"""Reviewable defaults for choices left unanswered by the profile matcher."""
import html
import re

from .application_judgment import normalize, question_category
from .ats_consent import human_only
from .ats_drafting import Answer

CHOICE_TYPES = ('boolean', 'single_select', 'multi_select')
REVIEW_REQUIRED = 'personal decision'
CHOICE_PROPOSAL = 'choice proposal'

SENSITIVE_PROPOSALS = {
    'eligibility proposal', 'export status proposal', 'export follow-up proposal',
    'work history proposal', 'experience draft', 'profile draft', 'salary proposal', 'acknowledgement proposal',
}
PERSONAL_CHOICE = re.compile(
    r'\b(?:gpa|grade point average|field of study|time ?zone|(?:live|reside) in|relocat(?:e|ion|ing)|willing to travel|'
    r'essential functions|flexwork|work out of .+ office|(?:hybrid|onsite) (?:format|setting)|'
    r'comfortable working with (?:\w+ ){0,3}teams)\b'
)
PERSONAL_FACT = re.compile(
    r'\b(?:employment|employer|employers|employed|employees?|contractors?|'
    r'(?:work|job|career|professional|industry) (?:history|experience)|years? of experience|'
    r'(?:(?:you|i) (?:have )?|^have |ever |previously )'
    r'(?:(?:ever|previously|already|personally|recently|before|also) )*'
    r'(?:used|managed|worked|been working|led|developed|designed|implemented|operated|supported|held)|'
    r'(?:used|worked) (?:before|in the past)|'
    r'did you (?:ever |previously )?(?:use|work|manage|lead|build|develop|design|implement|operate|support|hold)|'
    r'(?:prior|previous|past) use of|'
    r'(?:you have|your|prior|previous|past) (?:\w+ ){0,4}experience|experience \w+ing|'
    r'experience (?:with|using|in)|years? (?:of )?\w+ing|'
    r'worked (?:at|for|with|here|in)|work(?:ing)? (?:at|for) (?:us|this company)|'
    r'(?:previous|prior|former|current|recent|last) (?:worker|company|position|role)|job title|'
    r'eligible|eligibility|(?:right|permission|permitted|allowed|entitled|legally able) to work|'
    r'underage|old enough|(?:are you|you are) (?:(?:currently|still|now) )?a minor|'
    r'(?:permission|permitted|allowed|entitled|right|legally able) to '
    r'(?:be hired|(?:accept|take|start) (?:a|this|the) (?:job|position|role))|'
    r'work (?:permission|legally|lawfully)|lawfully work|(?:legally|lawfully) (?:be hired|hire you)|'
    r'legally work|nationality|permanent residen(?:t|cy)|green card|h ?1b|e verify|'
    r'legal status|legal restrictions?|clearance|export (?:control|license)|itar|criminal|'
    r'convict(?:ed|ions?)|felon(?:y|ies)|'
    r'non ?compet(?:e|ition)|non ?solicitation|contractual obligations?|conflict of interest|'
    r'pay|wages?|remuneration|earnings|hourly rate|base comp|'
    r'eeo|demographics?|self identification|hispanic|latino|'
    r'(?:test|exam|examination) (?:scores?|results?)|sat|gre|gmat|lsat|mcat|toefl|ielts)\b'
)


PAST_ACTION = re.compile(
    r"\b(?:you|i|we)(?:['’]ve| have| had)? (?:previously |once |recently )?"
    r"(?!interested\b|excited\b|need\b|wanted\b)"
    r"(?:\w+ed|taught|ran|wrote|made|took|gave|won|drove|grew|built|led|done|been)\b"
)


def sensitive_question(field, *, model_draft=False):
    if field.survey or human_only(field) or normalize(field.section) == 'experience':
        return True
    parts = (field.label, field.section, field.description, field.name, field.id, field.control_id,
             field.data_qa, *(option.label for option in field.options))
    years = (r'(?:[1-9]\d|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|'
             r'twenty(?: (?:one|two|three|four|five|six|seven|eight|nine))?)')
    for part in filter(None, parts):
        text = re.sub(r'<[^>]+>', ' ', html.unescape(part))
        text = re.sub(r'(?<=[a-z])(?=[A-Z])', ' ', text)
        q = normalize(re.sub(r'[_‐‑–—-]', ' ', text))
        if (field.type in CHOICE_TYPES or model_draft) and (PAST_ACTION.search(q) or re.search(
                r'\b(?:(?:have|had|did|were) you|(?:has|have|had|did|was|were) your)\b', q)):
            return True
        if model_draft and re.search(
                r"\b(?:(?:a|the|one) time (?:when |where )?you|"
                r"(?:past|prior|previous|former|last) (?:jobs?|projects?|teams?|work))\b", q):
            return True
        # Category detection treats any standalone "age" as demographic.
        q = re.sub(r'\b(?:children|kids|students|clients|patients|people|customers|adults|youth) (?:of )?age\b'
                   r'|\bage of (?:your |the )?(?:equipment|computer|laptop|device|vehicle)\b', 'subject', q)
        q = re.sub(r'\b(children|kids|students|clients|patients|people|adults) '
                   r'((?:(?:under|over|above|below) )?\w+ years?) of age\b', r'\1 \2 old', q)
        if question_category(q) in ('legal', 'salary', 'demographic', 'consent') or PERSONAL_FACT.search(q):
            return True
        # Split compact form identifiers such as isOver18 and age18Plus.
        age = re.sub(r'(?<=[a-z])(?=\d)|(?<=\d)(?=[a-z])', ' ', q)
        if age.isdecimal():
            continue  # A numeric field ID alone is not an age prompt.
        age = normalize(age.replace('+', ' plus ').replace(',', ' '))
        # Bind thresholds to the applicant or a standalone prompt. Other people
        # and equipment can also be described as "18 years old".
        if re.search(r'\bage\b', age) or re.search(
                r'(?:^|\b(?:are you|you are|you will be|will you|must be|i am|'
                r'am i|turn(?:ed|ing)?|reached|applicants? (?:is|are))\b\s*|^is )'
                r'(?:(?:currently|now|already|presently|today|still|at present|as of today|'
                r'at this time|at the moment|on your start date|going to be|aged|be) )*'
                r'(?:at least |over |under |above |below |older than |younger than |no less than |[<>≥≤]\s*=?\s*)?'
                rf'{years}\b(?: plus)?(?: (?:years?|yrs?\.?))?'
                rf'(?: (?:old|y/o|yo|(?:or|and) (?:older|younger|over|above|under|more))\b'
                rf'|(?=\s*(?:$|[?.,!:;)]|\b(?:by|on|when|at|as of|before|to work)\b)))', age):
            return True
        if re.search(r'\bact\b', q) and (q.rstrip('?:.') == 'act' or re.search(
                r'\b(?:scores?|percentile|composite|verbal|math|reading|writing)\b', q)):
            return True
    return False


def automatic_salary(answer):
    return (answer.get('source') == 'salary estimate'
            or answer.get('source') == 'standard answer' and answer.get('reason', '').startswith((
                'Used the advertised pay range', 'Used your saved fallback salary range')))


def needs_confirmation(field, answer):
    if field.type == 'hidden':
        return False
    source = answer.get('source', '')
    if source in ('standing rule', 'review draft', 'profile.interview') and answer.get('value'):
        return False
    # Drafting reuses confirmed source names for automatic declines and pay estimates.
    if source == 'job_answer' and answer.get('value'):
        return answer.get('reason') == 'Required survey decline option.'
    if automatic_salary(answer):
        return True
    if (field.type in CHOICE_TYPES and (not answer.get('value') or source == CHOICE_PROPOSAL)
            and PERSONAL_CHOICE.search(normalize(field.label))):
        return True
    if (source == 'profile draft' and answer.get('value') and answer.get('evidence')
            and field.type in ('text', 'textarea') and not field.survey and not human_only(field)
            and question_category(field.label) in ('qualification', 'motivation')):
        return False
    if source in SENSITIVE_PROPOSALS or (source in ('profile.experience_years', 'profile.previous_employers', REVIEW_REQUIRED)
                                         and answer.get('needs_review')):
        return True
    if (source == 'candidate memory' and answer.get('value') and not answer.get('needs_review')
            and any(row.get('key') == 'identity.country' for row in answer.get('evidence', []))):
        return False
    if answer.get('value') and not answer.get('needs_review') and (
            source.startswith('profile.') or source in {
                'standard answer', 'answer memory', 'saved_answer', 'confirmed_equivalent',
                'derived follow-up', 'survey decline', 'document',
            }):
        return False
    value = answer.get('value')
    model_draft = source == 'model draft' and isinstance(value, str) and bool(value)
    if (model_draft and answer.get('evidence') and field.type in ('text', 'textarea')
            and answer.get('reason') == 'Review this draft. Checked against the cited profile facts and posting.'
            and not human_only(field)
            and question_category(field.label) not in ('legal', 'salary', 'demographic', 'consent')):
        return False
    if model_draft and PAST_ACTION.search(normalize(value)):
        return True
    return sensitive_question(field, model_draft=model_draft)


def choice_proposal(field, answer, evidence):
    if field.type not in CHOICE_TYPES or not field.required or answer.get('source') == 'job_answer':
        return None
    if answer.get('value') or answer.get('source') == 'profile.previous_employers':
        return None
    if needs_confirmation(field, answer):
        source = answer.get('source')
        return Answer(source=source if source in SENSITIVE_PROPOSALS else REVIEW_REQUIRED,
                      reason='Choose your own answer for this question.')

    q = normalize(field.label)
    options = {normalize(o.label): o.value for o in field.options if o.value and o.label.strip()}
    if field.type == 'boolean':
        options = {'yes': 'Yes', 'no': 'No'}

    def propose(labels, reason):
        selected = list(dict.fromkeys(options[label] for label in labels if label in options))
        if selected:
            value = selected if field.type == 'multi_select' else selected[0]
            return Answer(value=value, source=CHOICE_PROPOSAL, reason=reason)
        return None

    criteria = evidence.get('criteria') or {}
    if field.section == 'Education' and q.endswith('start month'):
        if proposal := propose(['september'], 'The school start month is missing. September is a proposed academic-year start.'):
            return proposal
    if q.startswith('before seeing this job posting, how familiar were you'):
        return propose(['never heard of it before'], 'No prior familiarity is recorded. Choose the level that fits.')
    if q.startswith('do you speak fluent english'):
        return propose(['yes'], 'Your résumé is in English and describes work with US teams. Confirm the stated fluency level.')
    if q.startswith('what tangible factors are most important'):
        priorities = ['career growth']
        if criteria.get('salary_min'):
            priorities.append('compensation')
        if 'Remote' in criteria.get('workplace', []):
            priorities.append('remote work')
        priorities.extend(['leadership', 'work-life balance'])
        return propose(priorities[:3], 'Proposed from your role and pay criteria. Confirm how you rank these factors.')
    if q.startswith('what company size') and 'headcount' in q and criteria.get('prefer_startups'):
        sizes = [label for label in options if re.match(r'(?:1|11|51)\s*[-–]', label)]
        if proposal := propose(sizes, 'Your Finder criteria favor startups. Confirm which team sizes you want.'):
            return proposal
    if not options:
        return Answer(source=REVIEW_REQUIRED, reason='The employer form supplied no selectable options.')

    # Prefer uncertainty or an explicit negative over asserting experience, a qualification, or a preference.
    for pattern in (r'(?:not sure|unknown|unsure)', r'(?:n/?a|not applicable|none(?: of the above)?)',
                    r'(?:no|no\b.*(?:not interested|prefer not))', r'(?:no\b|not yet\b|0\b|less than\b).*',
                    r'other'):
        if label := next((label for label in options if re.fullmatch(pattern, label)), None):
            return propose([label], 'Your saved information does not settle this question. Confirm this selection.')
    return Answer(source=REVIEW_REQUIRED, reason='Choose an option. No saved answer matches these choices.')
