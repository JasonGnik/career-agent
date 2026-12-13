"""Reviewable defaults for choices left unanswered by the profile matcher."""
import re

from .application_judgment import normalize, question_category
from .ats_consent import human_only
from .ats_drafting import DECLINE_OPTIONS, Answer, _choice

CHOICE_TYPES = ('boolean', 'single_select', 'multi_select')
REVIEW_REQUIRED = 'personal decision'
CHOICE_PROPOSAL = 'choice proposal'


def choice_proposal(field, answer, evidence):
    if (answer.get('memory') or field.type not in CHOICE_TYPES or answer.get('source') == 'job_answer'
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
    if q.rstrip('?.: ') == 'what is your current right to work status':
        return Answer(source=REVIEW_REQUIRED, reason='Choose your exact immigration status.')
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
        return Answer(source=REVIEW_REQUIRED, reason='Choose how to identify yourself. No decline option is offered.')

    criteria = evidence.get('criteria') or {}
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

    return Answer(source=REVIEW_REQUIRED, reason='Choose an answer. Your saved information does not settle this question.')
