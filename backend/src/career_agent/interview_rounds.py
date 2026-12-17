"""Ask in batches. Only the last answer of a round needs a model request."""
from .interview_schema import FIELDS

OPENERS = [
    ('target_roles levels.keep employment_types families.excluded', 'What roles are you going after?'),
    ('locations.tiers work_modes willing_to_relocate travel.cut_above travel.rank_lower_above',
     'Where would you work, in priority order? Include remote, relocation and travel limits.'),
    ('skills years.stretch management_experience domains application_story',
     'What should we add beyond your résumé? Include extra skills, leadership and how far to stretch on years. '
     'If you have an example, tell me what you did on a rollout or technical problem, which tools you used, and what changed.'),
    ('pay.minimum_annual_usd salary_expectation salary_depends start_date notice_period',
     'What’s your pay floor, what should we quote employers, and when could you start?'),
    ('work_authorization.status authorized work_authorization.needs_sponsorship clearance.held clearance.will_obtain has_restrictive_agreement work_countries',
     'What’s your US work status? Include sponsorship, restrictions and clearance. Would you get one if required?'),
    ('street_address city state postal_code country linkedin_url github_url portfolio_url website', ''),
    ('posting_age picks period excluded_companies cover_letters cover_letter_voice',
     'How recent should postings be, how many will you review per day or week, and should we include letters in a particular style?'),
    ('eeo_gender eeo_race eeo_ethnicity eeo_hispanic_or_latino eeo_veteran eeo_disability reference',
     'Any optional EEO answers or references to include? You can skip, decline all disclosures or specify individual answers.'),
]
GROUPS = [
    'legal_name email phone phone_country phone_country_code',
    'street_address city state postal_code country location',
    'linkedin_url github_url website portfolio_url',
    'current_company current_title current_start current_duties',
    'previous_company previous_title previous_start previous_end previous_duties',
    'school credential major school_dates degree.held',
    'experience_summary years.experience skills domains management_experience',
    *(keys for keys, _ in OPENERS),
]


def opening(values):
    queue = []
    for names, prompt in OPENERS:
        keys = names.split()
        if not prompt:
            keys = [k for k in keys if k not in values]
            if not keys:
                continue
            prompt = 'What should we use for your ' + ', '.join(FIELDS[k]['label'] for k in keys) + '?'
        queue.append(dict(keys=keys, prompt=prompt))
    return queue


def followups(draft, skipped):
    values, fields = draft['values'], draft['fields']
    gaps = set(draft['optional']).difference(skipped)
    gaps.update(draft['missing'])
    if values.get('families.wanted'):
        gaps.discard('target_roles')
    if values.get('salary_depends'):
        gaps.discard('salary_expectation')
    if values.get('degree.held') == 'none' and not values.get('school'):
        gaps.difference_update(('school', 'credential', 'major', 'school_dates'))
    if 'current_company' in skipped:
        gaps.difference_update(('current_title', 'current_duties', 'current_start'))
    if 'previous_company' in skipped:
        gaps.difference_update(('previous_title', 'previous_start', 'previous_end', 'previous_duties'))
    gaps.difference_update(k for k in fields if k.startswith('eeo_') or k == 'reference')
    gaps.update(draft['issues'])
    queue = []
    for group in [*GROUPS, *fields]:
        keys = [k for k in group.split() if k in gaps]
        if not keys:
            continue
        gaps.difference_update(keys)
        labels = ', '.join(fields[k]['label'] for k in keys)
        prompt = 'What should we use for ' + labels + '?'
        if len(keys) == 1:
            k = keys[0]
            prompt = draft['issues'].get(k) or (fields[k]['label'] if k.startswith('form_') else fields[k]['description'])
            if k not in draft['issues']:
                prompt = {
                    'target_roles': 'What roles are you going after?',
                    'clearance.will_obtain': 'Would you get a clearance if required?',
                    'postal_code': 'What’s your ZIP or postal code?',
                    'years.experience': 'How many years of relevant experience should we count?',
                    'work_authorization.needs_sponsorship': 'Will you need sponsorship now or in the future?',
                    'salary_expectation': 'What salary should we quote, or does it depend on the posting?',
                    'levels.keep': 'Which seniority levels should we include?',
                    'employment_types': 'Full-time, part-time, contract, temporary or internship?',
                }.get(k, prompt)
            if k.startswith('form_') and fields[k]['options']:
                prompt += ' (' + ', '.join(fields[k]['options']) + ')'
        queue.append(dict(keys=keys, prompt=prompt))
    return queue


def question(session, values):
    queue = session.get('queue')
    if queue is None:
        queue = opening(values)
    index = session.get('index', 0)
    if index < len(queue):
        return dict(**queue[index], index=index + 1, total=len(queue), round=session.get('round', 1))
