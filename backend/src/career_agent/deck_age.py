"""Derive age eligibility from a private birth date or confirmed threshold."""
from datetime import date, timedelta
import html
import re

from .application_judgment import normalize
from .ats_consent import human_only
from .ats_drafting import Answer, _choice, outside_applicant_section

BIRTH_KEY = 'identity.date_of_birth'
BIRTH_QUESTION = 'What is your date of birth?'
AGE_SOURCE = 'profile.age_eligibility'

_THRESHOLD = re.compile(
    r'(?P<subject>are you(?: or will you be)?|will you be|i am) '
    r'(?:(?:currently|now|as of today|aged) )?'
    r'(?:(?P<comparison>at least|no less than|under|younger than|over|above|older than|>=|≥) *)?'
    r'(?:(?:the )?age of )?(?P<years>[1-9]\d)(?P<plus> *\+)?'
    r'(?: (?:years?|yrs?)(?: old| of age)?)?'
    r'(?P<older> or (?:older|above|over))?'
    r'(?: within (?:the next )?(?P<days>\d{1,3}) days?'
    r'(?: (?:of|from) (?:today|(?:this |the |my )?application(?: date)?))?)?'
)


def age_requirement(field):
    if field.type not in ('boolean', 'single_select') or field.survey or field.alternative_group:
        return None
    label = normalize(field.label.replace(',', ' ')).rstrip('?.: ')
    match = _THRESHOLD.fullmatch(label)
    if not match or human_only(field) or outside_applicant_section(field):
        return None
    if normalize(html.unescape(re.sub('<[^>]*>', ' ', field.description))).rstrip('. …') not in ('', 'select', 'choose one'):
        return None
    if field.type == 'single_select' and sorted(normalize(o.label) for o in field.options if o.value) != ['no', 'yes']:
        return None
    if not match['days'] and 'will' in match['subject']:
        return None
    comparison = match['comparison']
    if comparison in ('under', 'younger than'):
        if match['older'] or match['plus'] or match['days']:
            return None
    elif not (comparison or match['older'] or match['plus']):
        return None
    return match


def age_answer(field, birth_date, *, today=None, over_18=False):
    if not birth_date and over_18 is not True:
        return None
    if not (requirement := age_requirement(field)):
        return None
    if not birth_date:
        if requirement['years'] == '18' and requirement['comparison'] not in ('under', 'younger than'):
            return Answer(value=_choice(field, 'Yes'), source=AGE_SOURCE, needs_review=False,
                          reason='You confirmed that you are over 18.')
        return None
    today = today or date.today()
    try:
        born = date.fromisoformat(birth_date)
    except (TypeError, ValueError):
        return None
    if born.isoformat() != birth_date or born > today:
        return None
    deadline = today + timedelta(days=int(requirement['days'] or 0))
    years = deadline.year - born.year - ((deadline.month, deadline.day) < (born.month, born.day))
    minimum = int(requirement['years'])
    meets = years >= minimum
    if requirement['comparison'] in ('under', 'younger than'):
        meets = not meets
    elif requirement['comparison'] in ('over', 'above', 'older than'):
        meets = years > minimum
    value = _choice(field, 'Yes' if meets else 'No')
    if value is not None:
        return Answer(value=value, source=AGE_SOURCE, needs_review=False,
                      reason=f'Calculated from your saved date of birth as of {deadline.isoformat()}.')
