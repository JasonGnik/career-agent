"""Editable fallbacks for questions the verified answer paths could not resolve."""
import re

from .application_judgment import normalize
from .ats_drafting import Answer, _choice
from .deck_profile_answers import evidence_rows
from .deck_writing import prohibits_writing
from .interview_resume import experience_years, history
from .posting_guard import clean_posting

DRAFT_CATEGORIES = {'experience', 'skill', 'proficiency', 'language', 'tenure', 'narrative'}
GENERIC = set("""
    a an at be by in on to as via if so then got can tell it any about and are best comfortable
    describe did do doe experience field for from full
    have how industry least level many more most of or please post professional proficient role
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
             and (not focus or focus & terms(row['value']))}
    if re.search(r'full.time|post.graduat', question):
        roles -= {row['key'].split('.')[1] for row in rows if row['key'].endswith('.title')
                  and re.search(r'\b(?:intern|summer|part.time)\b', row['value'], re.I)}
    related = [row for row in rows if row['key'].startswith('experience.') and row['key'].split('.')[1] in roles]
    jobs, _ = history(related)
    dated = [job for job in jobs if job.get('previous_start') and job.get('previous_end')]
    for job in dated:
        if normalize(job['previous_end']) in ('now', 'present', 'current', 'ongoing'):
            job['previous_end'] = today.strftime('%Y-%m')
    years = int(experience_years(dated) or 0)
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


def narrative(field, profile, job, rows):
    text = normalize(field.label)
    description = job.get('description') or ''
    if (job.get('posting_flag') or clean_posting(description)[1]
            or prohibits_writing(description, [field.label, field.description])):
        return None
    role = job.get('title') or 'this role'
    company = job.get('company')
    target = f'{role} at {company}' if company else role
    opening = f'I’m interested in {target}.'
    motivation = re.search(r'\b(why|motivat\w*|interested|cover letter)\b', text)
    bullets = [row for row in rows if '.bullet' in row['key']]
    focus = terms(text)
    if motivation:
        focus |= terms(role + ' ' + description)
    teaching = bool(focus & {'taught', 'teach'})
    if teaching:
        focus = {'taught', 'teach', 'mentored', 'coached', 'training', 'workshop'}
    if 'api' in focus:
        focus.update(('integration', 'connected'))
    if bullets:
        example = max(bullets, key=lambda row: len(focus & terms(row['value'])))
        sentences = re.split(r'(?<=[.!?])\s+', example['value'].strip())
        sentence = max(sentences, key=lambda s: len(focus & terms(s))).rstrip('.')
        if re.match(r'(?:[A-Z]\w*ed|Built|Led|Grew|Ran|Made|Brought|Wrote|Taught|Co-founded)\b', sentence):
            prefix = 'I was ' if sentence.startswith(('Brought in ', 'Selected to ', 'Promoted to ')) else 'I '
            sentence = prefix + sentence[:1].lower() + sentence[1:]
        value = sentence + '.'
        if motivation:
            value = opening + ' ' + value
        elif teaching:
            value += ' I’d teach that work by demonstrating one step, then asking the learner to try it independently.'
        elif 'api' in focus and 'api' not in terms(value):
            value += ' For an API integration, I’d start by testing one request and checking the response.'
        elif 'app' in focus and 'difference' in focus:
            value += ' I’d recommend an app to a teammate if it saves a step in an everyday task.'
        return draft(value, 'Based on a résumé example. Check the connection and add any missing details.', [example])
    skills = [row for row in rows if row['key'].startswith('skills.')][:3]
    if skills:
        opening += ' My skills include ' + ', '.join(row['value'] for row in skills) + '.'
    elif profile.get('current_title'):
        opening += f" I currently work as {profile['current_title']}."
    return draft(opening, 'Add a specific example from your work before using this answer.', skills)


def review_draft(field, profile, job, rows, today, category) -> Answer | None:
    preferences = profile.get('answer_preferences', {})
    if (category not in DRAFT_CATEGORIES or not preferences.get('draft_unverified', True)
            or field.type not in ('text', 'textarea', 'number', 'boolean', 'single_select', 'multi_select')
            or field.survey or clean_posting(field.label + ' ' + field.description)[1]):
        return None
    rows = [r for r in rows if r['key'].startswith(('experience.', 'skills.'))
            and isinstance(r['value'], str) and r['value'].strip()]
    if category == 'narrative' and field.type in ('text', 'textarea'):
        return narrative(field, profile, job, rows)
    if category == 'tenure' or re.search(r'\byears?\b', field.label, re.I):
        if estimate := tenure(field, rows, today):
            return estimate
    focus = terms(field.label)
    examples = [row for row in rows if not row['key'].endswith(('.company', '.start', '.end'))]
    related = [row for row in examples if focus & terms(row['value'])]
    overlap = focus & set().union(*(terms(row['value']) for row in related))
    match = len(overlap) >= min(3, max(1, len(focus) // 2))
    if 'startup' in focus:
        founders = [row for row in examples if 'founder' in terms(row['value'])]
        if founders:
            related, match = founders, True
    if category == 'language':
        match = bool(focus & terms(preferences.get('languages') or ''))
        related = []
    reason = ('Related experience suggests this answer. Check the exact scope and proficiency.' if match else
              'No direct evidence in your profile. Check this tentative answer.')
    if field.type == 'number':
        return draft('1' if match else '0', reason, related[:2])
    if field.type in ('text', 'textarea') and not re.match(r'(?:do|are|can|have|did) you\b', normalize(field.label)):
        if re.search(r'\b(?:level|rate|proficiency)\b', field.label, re.I):
            return draft('Intermediate' if match else 'Beginner', reason, related[:2])
        return narrative(field, profile, job, rows)
    if value := _choice(field, 'Yes' if match else 'No'):
        return draft(value, reason, related[:2])
    return menu_draft(field, examples)


def menu_draft(field, examples):
    options = [o for o in field.options if o.value and not re.search(r'select (?:an|one)|please select', o.label, re.I)]
    if not options:
        return None
    names = {normalize(row['value']): row for row in examples if row['key'].startswith('skills.')}
    exact = [o for o in options if normalize(o.label) in names]
    if exact:
        labels = exact if field.type == 'multi_select' else exact[:1]
        value = [o.value for o in labels] if field.type == 'multi_select' else labels[0].value
        return draft(value,
                     'Matched skill names. Confirm how you used each one.', [names[normalize(o.label)] for o in labels])
    neutral = next((o for o in options if re.match(
        r'(?:none|neither|no |not applicable|beginner)', normalize(o.label))), None)
    vocabulary = set().union(*(terms(row['value']) for row in examples))
    if vocabulary & {'dashboard', 'track', 'tracking'}:
        vocabulary.add('monitoring')

    def score(option):
        words = terms(option.label)
        return len(words & vocabulary) / max(1, len(words))

    best = max(options, key=score)
    if neutral and score(best) < 1:
        best = neutral
    value = [best.value] if field.type == 'multi_select' else best.value
    return draft(value, 'No exact match. Check this menu choice against your experience.',
                 [row for row in examples if terms(row['value']) & terms(best.label)][:2])
