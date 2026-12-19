"""Editable fallbacks for questions the verified answer paths could not resolve."""
import re

from .application_judgment import normalize
from .ats_drafting import Answer, _choice
from .deck_profile_answers import evidence_rows
from .interview_resume import experience_years, history
from .posting_guard import clean_posting

DRAFT_CATEGORIES = {'experience', 'skill', 'proficiency', 'language', 'tenure'}
GENERIC = set("""
    a an at be by in on to as via if so then got can tell it any about and are best comfortable
    describe did do doe experience field for from full
    have how industry least level many more most of or please post professional proficient role fluent speak speaking
    specific than that the these this time tool total use used using what when which with work
    worked working year you your specify one them will
""".split())


def terms(text):
    words = re.findall(r'[a-z][a-z0-9+#]*', text.casefold())
    return {word.removesuffix('s') if len(word) > 3 else word for word in words} - GENERIC


def draft(value, reason, rows=()):
    return Answer(value=value, source='review draft', needs_review=True,
                  reason=reason, evidence=evidence_rows(rows))


def includes_years(label, years):
    bounds = re.findall(r'\d+', label)
    if not bounds:
        return False
    low = int(bounds[0])
    if label.startswith(('less', 'under', '<')):
        return years < low
    if label.startswith(('more than', 'over', '>')):
        return years > low
    if '+' in label or 'or more' in label:
        return years >= low
    return low <= years <= int(bounds[-1])


def tenure(field, rows, today):
    question = normalize(field.label)
    minimum = re.search(r'\b(\d{1,3}|one|two|three|four|five)\+? years?\b', question)
    focus = terms(question) - {'graduate', 'postgraduate', 'one', 'two', 'three', 'four', 'five', 'relevant', 'minimum'}
    roles = {row['key'].split('.')[1] for row in rows if row['key'].startswith('experience.')
             and (not focus or focus <= terms(row['value']))}
    if re.search(r'full.time|post.graduat', question):
        roles -= {row['key'].split('.')[1] for row in rows if row['key'].endswith('.title')
                  and re.search(r'\b(?:intern|summer|part.time)\b', row['value'], re.I)}
    related = [row for row in rows if row['key'].startswith('experience.') and row['key'].split('.')[1] in roles]
    jobs, _ = history(related)
    dated = [job for job in jobs if job.get('previous_start') and job.get('previous_end')]
    for job in dated:
        if normalize(job['previous_end']) in ('now', 'present', 'current', 'ongoing'):
            job['previous_end'] = today.strftime('%Y-%m')
    duration = experience_years(dated)
    if duration is None:
        return None
    years = int(duration)
    reason = (f'Estimated {years} full years from related roles. Check how much of each role qualifies.'
              if years else 'No full year established by matching role dates. Check the estimate.')
    if minimum:
        number = minimum[1]
        threshold = int(number) if number.isdigit() else ('zero', 'one', 'two', 'three', 'four', 'five').index(number)
        label = 'Yes' if years >= threshold else 'No'
    else:
        label = next((o.label for o in field.options if includes_years(normalize(o.label), years)), str(years))
    if value := _choice(field, label):
        return draft(value, reason, related)


def review_draft(field, profile, rows, today, category) -> Answer | None:
    preferences = profile.get('answer_preferences', {})
    if (category not in DRAFT_CATEGORIES or not preferences.get('draft_unverified', True)
            or field.type not in ('text', 'textarea', 'number', 'boolean', 'single_select', 'multi_select')
            or field.survey or clean_posting(field.label + ' ' + field.description)[1]):
        return None
    rows = [r for r in rows if r['key'].startswith(('experience.', 'skills.'))
            and isinstance(r['value'], str) and r['value'].strip()]
    if category == 'tenure' or re.search(r'\byears?\b', field.label, re.I):
        return tenure(field, rows, today)
    if field.type not in ('boolean', 'single_select', 'multi_select'):
        return None
    skills = {normalize(row['value']): row for row in rows if row['key'].startswith('skills.')}
    exact = [o for o in field.options if o.value and normalize(o.label) in skills]
    if exact and (len(exact) == 1 or field.type == 'multi_select'):
        value = [o.value for o in exact] if field.type == 'multi_select' else exact[0].value
        return draft(value, 'Matched skill names. Confirm how you used each one.',
                     [skills[normalize(o.label)] for o in exact])
    focus = terms(field.label)
    if not focus:
        return None
    if category == 'language':
        if focus <= terms(preferences.get('languages') or '') and (value := _choice(field, 'Yes')):
            return draft(value, 'Matched your saved languages. Check the requested proficiency.')
        return None
    related = [row for row in rows if not row['key'].endswith(('.company', '.start', '.end'))
               and focus <= terms(row['value'])]
    if related and (value := _choice(field, 'Yes')):
        return draft(value, 'Related experience suggests this answer. Check the scope and proficiency.', related[:2])
