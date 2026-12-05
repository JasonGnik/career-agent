"""Reviewable defaults for choices left unanswered by the profile matcher."""
import re

from .application_judgment import normalize, question_category
from .ats_consent import human_only
from .ats_drafting import DECLINE_OPTIONS, Answer, _choice

CHOICE_TYPES = ('boolean', 'single_select', 'multi_select')
REVIEW_REQUIRED = 'personal decision'
CHOICE_PROPOSAL = 'choice proposal'


def choice_proposal(field, answer, evidence):
    if (field.type not in CHOICE_TYPES or answer.get('source') == 'job_answer'
            or not (field.required or answer.get('needs_review'))):
        return None
    if human_only(field) or re.search(r'\bbackground checks?\b', normalize(field.label)):
        if answer.get('value'):
            return None
        if re.search(r'\b(?:future job openings|communications consent)\b', normalize(field.label)):
            if (value := _choice(field, 'No')) is not None:
                return Answer(value=value, source=CHOICE_PROPOSAL, reason='No opt-in is recorded. Confirm your preference.')
        return Answer(source=REVIEW_REQUIRED, reason='Review this request and make your own selection.')
    if answer.get('value'):
        return None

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

    if field.survey or question_category(q) == 'demographic':
        if proposal := propose([label for label in options if label in DECLINE_OPTIONS][:1],
                               'The form offers an option to decline. Confirm your preference.'):
            return proposal
        if 'pronoun' in q and (proposal := propose(['they/them'], 'Suggested neutral pronouns. Choose how you want to be addressed.')):
            return proposal
        return Answer(source=REVIEW_REQUIRED, reason='Choose how to identify yourself. No decline option is offered.')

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
    if q == 'which of these fields have you worked in?' and any(
            re.search(r'\bconsult(?:ant|ing)\b', str(row['value']), re.I)
            for row in evidence.get('work_history', []) if row['key'].endswith('.title')):
        if proposal := propose(['consulting'], 'The résumé lists a consulting title. Confirm that it matches this category.'):
            return proposal
    if not options:
        return Answer(source=REVIEW_REQUIRED, reason='The employer form supplied no selectable options.')

    # Prefer uncertainty or an explicit negative over asserting experience, a qualification, or a preference.
    for pattern in (r'(?:not sure|unknown|unsure)', r'(?:n/?a|not applicable|none(?: of the above)?)',
                    r'(?:no|no\b.*(?:not interested|prefer not))', r'(?:no\b|not yet\b|0\b|less than\b).*',
                    r'other'):
        if label := next((label for label in options if re.fullmatch(pattern, label)), None):
            return propose([label], 'Your saved information does not settle this question. Confirm this selection.')
    return propose([next(iter(options))], 'The profile does not distinguish the offered choices. Confirm this selection.')
