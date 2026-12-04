"""Map imported candidate facts and stated preferences onto application controls."""
import re
from collections import defaultdict
from datetime import date, datetime

from .application_judgment import normalize
from .ats_drafting import Answer, _choice
from .ats_education import ashby_education_part, main_label, words
from .profile_projection import usable


EDUCATION_PROMPTS = {
    'degree_held': r'do you have (?:a college|a bachelor.s) degree|did you graduate from a 4.year university',
    'school': (r'undergraduate institution|university or school attended|(?:school|college|university)(?: name)?'
               r'|what institution\(s\) did you graduate from|where did you attend and graduate from your undergraduate studies'
               r'|if you did graduate from a 4.year university, which one did you earn your degree'),
    'degree': r'(?:highest )?(?:education level|degree(?: type)?)|what (?:college )?degree did you earn',
    'major': r'(?:undergraduate )?major|field of study|discipline|what was your undergraduate major',
    'minor': r'(?:academic )?minor',
    'major_minor': r'what was your major/minor',
    'graduation': r'date of graduation|graduation date|graduation month and year',
    'year': r'graduation year|year of graduation',
    'education': r'education|educational background',
}

PROJECT_OUTCOME_QUESTION = 'how did you know it worked? what did success actually look like?'


def evidence_rows(rows):
    return [{key: row[key] for key in ('id', 'quote', 'source_kind', 'source_ref') if key in row} for row in rows]


def education_month(value):
    for fmt in ('%B %Y', '%b %Y', '%b. %Y'):
        try:
            return datetime.strptime(value, fmt).date().replace(day=1)
        except ValueError:
            continue
    return None


def completed_date(value):
    month = education_month(value)
    return month is not None and month < date.today().replace(day=1)


def education_records(rows):
    schools = defaultdict(dict)
    for row in rows:
        parts = row['key'].split('.')
        if len(parts) == 3 and parts[0] == 'education' and usable(row):
            schools[parts[1]].setdefault(parts[2], []).append(row)
    return schools


def ashby_education_answer(field, rows):
    part = ashby_education_part(field)
    if not part:
        return None
    schools = education_records(rows)
    if len(schools) != 1:
        return Answer(reason='Confirm the school record to enter in the employer’s education history.')
    record = next(iter(schools.values()))
    data = {key: items[0]['value'] for key, items in record.items()
            if len(items) == 1 and isinstance(items[0]['value'], str)}
    if not data.get('school'):
        return Answer(reason='The profile has no unique school for this education record.')
    degree = data.get('degree', '')
    level, separator, _ = degree.partition(' in ')
    dates = re.split(r'\s*(?:[–—]|\s-\s|\sto\s)\s*', data.get('dates', ''), maxsplit=1)
    start = education_month(dates[0]) if len(dates) == 2 else None
    end = education_month(dates[-1])
    values = {
        'school': data['school'].removesuffix(', UP'),
        'degree': level if separator else degree,
        'major': data.get('discipline') or (main_label(degree) if separator else ''),
        'startDate-month': str(start.month) if start else '',
        'startDate-year': str(start.year) if start else '',
        'endDate-month': str(end.month) if end else '',
        'endDate-year': str(end.year) if end else '',
        'isCurrent': 'No' if end and completed_date(dates[-1]) else '',
    }
    if not values.get(part):
        return Answer(reason='The imported education record does not specify this detail.')
    return Answer(value=values[part], source='profile.education', needs_review=False,
                  reason='Matched the imported education record.',
                  evidence=evidence_rows(row for items in record.values() for row in items))


def reconcile_ashby_education(form, answers, rows, *, edits=(), previous_school=None):
    if form.ats != 'ashby':
        return
    fields = {part: field for field in form.fields if (part := ashby_education_part(field))}
    if not fields:
        return
    school = fields['school']
    current = answers[school.id]['value'] or ''
    changed = (school.id in edits or previous_school) and words(current) != words(previous_school or '')
    imported = ashby_education_answer(school, rows).value or ''
    same_school = bool(current and words(current) == words(imported))
    for part, field in fields.items():
        if part == 'school':
            continue
        answer = answers[field.id]
        stale_manual = changed and answer['source'] == 'job_answer' and field.id not in edits
        if stale_manual or (not same_school and answer['source'] == 'profile.education'):
            answers[field.id] = Answer(reason='Enter the details for the selected school.').model_dump()
    if answers[fields['isCurrent'].id]['value'] == 'Yes':
        for part in ('endDate-month', 'endDate-year'):
            key = fields[part].id
            if key in edits and answers[key]['value']:
                raise ValueError('Clear the education end date for a current student.')
            answers[key] = Answer(needs_review=False, reason='The selected school is marked as current.').model_dump()


def education_answer(field, question, rows):
    key = next((key for key, pattern in EDUCATION_PROMPTS.items() if re.fullmatch(pattern, question)), None)
    if not key:
        return None
    requires_completion = key in ('degree_held', 'degree', 'graduation', 'year', 'education') or 'graduate' in question
    bachelor_required = 'year university' in question or 'bachelor' in question
    records = []
    for record in education_records(rows).values():
        if any(len(items) != 1 or not isinstance(items[0]['value'], str) for items in record.values()):
            return None
        data = {key: items[0]['value'] for key, items in record.items()}
        if requires_completion and not completed_date(data.get('dates', '')):
            continue
        level = 3 if re.search(r'\b(?:master|ph\.?d|doctorate|mba)\b', data.get('degree', ''), re.I) else (
            2 if re.search(r'\b(?:bachelor|b\.?[as]\.?)\b', data.get('degree', ''), re.I) else 1)
        if ('undergraduate' in question or bachelor_required) and level != 2:
            continue
        records.append((level, data, record))
    if not records:
        return None
    highest = max(item[0] for item in records)
    matches = [item for item in records if item[0] == highest]
    if len(matches) != 1:
        return None
    level, data, record = matches[0]
    degree = data.get('degree', '')
    major = data.get('discipline') or (main_label(degree) if re.search(r'\bin\s', degree, re.I) else '')
    minor_match = re.search(r'\bminor in ([^,;]+)', degree, re.I)
    minor = data.get('minor') or (minor_match[1] if minor_match else '')
    graduated = data.get('dates', '')
    separate = completed_date(graduated)
    school = data.get('school', '').removesuffix(', UP')
    values = {
        'degree_held': 'Yes' if degree and separate and (not bachelor_required or level == 2) else '',
        'school': school, 'degree': degree, 'major': major, 'minor': minor,
        'major_minor': ', '.join(filter(None, (major, f'minor in {minor}' if minor else ''))),
        'graduation': graduated if separate else '',
        'year': re.search(r'\b(?:19|20)\d{2}\b', graduated)[0] if separate else '',
        'education': ', '.join(filter(None, (school, degree, graduated))),
    }
    value = values[key]
    if not value or ('graduate' in question and not separate):
        return None
    picked = _choice(field, value)
    if picked is None and field.options:
        aliases = [value]
        if key == 'degree' and level == 2:
            if re.match(r'bachelor of science\b', normalize(degree)):
                aliases += ['Bachelor of Science', 'BS', 'B.S.']
            elif re.match(r'bachelor of arts\b', normalize(degree)):
                aliases += ['Bachelor of Arts', 'BA', 'B.A.']
            aliases += ["Bachelor's Degree", 'Bachelors']
        matches = [o.value for o in field.options if o.value and words(o.label) in {words(alias) for alias in aliases}]
        if len(matches) == 1:
            picked = matches if field.type == 'multi_select' else matches[0]
    if picked is not None:
        return Answer(value=picked, source='profile.education', needs_review=False,
                      reason='Matched the imported education record.',
                      evidence=evidence_rows(row for items in record.values() for row in items))
    return None


def start_date_answer(field, question, profile):
    if not re.fullmatch(r'how quickly are you looking to start a new role|'
                        r'when (?:is the earliest you can start(?: full time)?|can you start(?: working)?|are you available to start)|'
                        r'(?:earliest |available )?start date', question):
        return None
    if not (value := profile.get('start_date')):
        return None
    picked = _choice(field, value)
    if picked is None and field.type == 'single_select':
        day = date.fromisoformat(value)
        season = ('Winter' if day.month in (12, 1, 2) else 'Spring' if day.month <= 5 else
                  'Summer' if day.month <= 8 else 'Fall')
        options = [o for o in field.options if o.value and normalize(o.label) in (
            normalize(f'{season} {day.year}'), normalize(f'{season} {day.year - 1}') if day.month < 3 else '')]
        if len(options) == 1:
            return Answer(value=options[0].value, source='profile.start_date', needs_review=True,
                          reason=f'Your calculated start date is {value}. Confirm the employer’s season label.')
    if picked is not None:
        return Answer(value=picked, source='profile.start_date', needs_review=False,
                      reason='Calculated from your saved start-date preference.')
    return None


# Specific prompts need evidence about the requested action. Broad prompts can
# use an example suited to the role. Neither implies tools or facts absent from the resume.
EXPERIENCE_PROMPTS = (
    (r'\b(?:career accomplishments|hardest problem|proud (?:to share|of)|most impactful thing|most impressive thing|'
     r'exceptional ability|something cool you.ve built|piece of work|what did you build or try to build)\b',
     r'\b(?:built|implemented|led|grew|co-founded)\b'),
    (r'\b(?:case|problem|time)\b.*\b(?:client|business team|production)\b|most recent production software project',
     r'\b(?:cutover|go-live|hospital implementation)\b'),
    (r'\b(?:experience|working)\b.*\b(?:large data sets|sql, python|logs, metrics)\b',
     r'\b(?:python|power bi|thousands of records|resolve issues)\b'),
    (r'\b(?:fit for this role|aligns with your strengths|good fit|strengths would you bring)\b',
     r'\b(?:built|implemented|led|grew|co-founded)\b'),
    (r'\bwhat languages are you most comfortable coding in\b', r'\bbuilt a python\b'),
    (r'\bexperience working with apis\b', r'\b(?:ticketmaster|api)\b'),
    (r'\b(?:anything else (?:you want to share|worth sharing)|additional information|personal note)\b',
     r'\b(?:built|implemented|led|grew|co-founded)\b'),
    (r'\b(?:most complex product|experience working with healthcare|experience.*external customers)\b',
     r'\b(?:hospital|clinical|cutover|grand central)\b'),
    (r'\b(?:biggest challenge|real-world problem would you try to solve)\b',
     r'\b(?:cutover|go-live|issues|testing)\b'),
)

EVIDENCED_YES = (
    (r'^do you have hands-on experience with healthcare systems, apis, or hipaa-compliant patient data\??$',
     r'\b(?:switch from legacy systems to epic|hospital implementation|grand central implementation)\b'),
)

EXPERIENCE_PROPOSALS = (
    (r'^do you have previous experience working with external customers\??$',
     r'\bgrand central implementation across three hospitals\b'),
    (r'^when faced with a technical issue .*are you comfortable independently researching, troubleshooting',
     r'\bresolve issues\b'),
    (r'^are you comfortable explaining technical concepts .*working with cross-functional teams',
     r'\bclinical staff, app teams, and leadership\b'),
    (r'^do you have in-depth knowledge of one or more major ehr systems',
     r'\b(?:grand central implementation|m-?apped record testing)\b'),
)


def experience_proposal(field, job, question, rows):
    pattern = next((evidence for prompt, evidence in EVIDENCED_YES if re.search(prompt, question)), None)
    proposal = next((evidence for prompt, evidence in EXPERIENCE_PROPOSALS if re.search(prompt, question)), None)
    if (pattern or proposal) and field.type in ('boolean', 'single_select'):
        matched = [row for row in rows if re.search(pattern or proposal, row['value'], re.I)]
        if matched and (value := _choice(field, 'Yes')) is not None:
            return Answer(value=value, source='experience draft' if proposal else 'profile.experience',
                          needs_review=bool(proposal),
                          reason='Supported by the documented implementation experience.',
                          evidence=evidence_rows(matched[:1]))
    if field.type not in ('text', 'textarea'):
        return None
    if re.search(r'\bfavorite activation function\b|^have you used\b', question):
        return None
    ai_example = re.search(r'\b(?:ai|llms?|agents?)\b', question) and re.search(
        r'\b(?:built|describe|tell us|workflow|tools)\b', question)
    document_capacity = re.fullmatch(
        r'how many documents (?:fit in|can you process in) a (?:day|monday|tuesday|wednesday|thursday|friday)', question)
    pattern = next((evidence for prompt, evidence in EXPERIENCE_PROMPTS if re.search(prompt, question)), None)
    if ai_example:
        pattern = r'\b(?:built a python scheduling engine|agentic|llm|artificial intelligence)\b'
    elif document_capacity:
        pattern = r'\bthousands of records\b'
    if not pattern:
        return None
    terms = set(re.findall(r'[a-z]{4,}', question + ' ' + normalize(job.get('title', ''))))
    candidates = []
    for row in rows:
        text = row['value'].strip()
        if not re.search(pattern, text, re.I) or not re.match(r'[A-Z].+', text):
            continue
        # A resume bullet usually omits the subject. Avoid joining unrelated bullets
        # or answering a follow-up about outcome with a different project.
        if not re.match(r'(?:Led|Built|Implemented|Managed|Developed|Co-founded|Designed|Grew|Coordinated|Brought)\b', text):
            continue
        relevance = len(terms & set(re.findall(r'[a-z]{4,}', normalize(text))))
        candidates.append((relevance, text, row))
    if not candidates:
        return None
    _, example, row = max(candidates, key=lambda item: item[0])
    sentences = re.split(r'(?<=[.!?])\s+', example)
    example = ' '.join(sentences[:2]).rstrip('.')
    value = 'I ' + example[0].lower() + example[1:] + '.'
    reason = 'Draft based on a documented example from your background.'
    if document_capacity:
        value = ('I would time a representative batch through extraction, validation, and exception review. '
                 'For example, six hours at 100 validated documents an hour would give us 600 documents. '
                 'I would track that throughput alongside the backlog and the share that needs manual review. '
                 + value)
    if ai_example and not re.search(r'\b(?:ai|llms?|agents?)\b', example, re.I):
        value = 'A relevant workflow I built was a scheduling tool for software implementations. ' + value
        reason = 'The resume supports this automation example. Add the AI tools or outcomes the employer asks for.'
    if 'what languages are you most comfortable coding in' in question:
        value = 'Python is the language I used for my scheduling project. ' + value
    if 'biggest challenge' in question:
        value = ('I expect a key challenge will be finding and resolving implementation risks early while keeping '
                 'the teams responsible for the rollout aligned.')
    if 'real-world problem would you try to solve' in question:
        value = ('I would test whether it can surface the implementation issues that deserve attention first, '
                 'so teams can agree on priorities and resolve them before go-live.')
    return Answer(value=value, needs_review=True, source='experience draft', reason=reason,
                  evidence=evidence_rows([row]))


def project_outcome_proposal(previous_field, previous_answer):
    if (previous_field.type not in ('text', 'textarea')
            or 'most impactful thing' not in normalize(previous_field.label)
            or previous_answer.get('source') != 'experience draft'):
        return None
    evidence = previous_answer.get('evidence', [])
    if len(evidence) != 1 or evidence[0].get('source_kind') != 'resume':
        return None
    quote = ' '.join(evidence[0].get('quote', '').split())
    result = re.fullmatch(r'Built (.+?) that (gave .+? visibility into .+)\.', quote)
    if result and previous_answer.get('value') == 'I ' + quote[0].lower() + quote[1:]:
        return Answer(value=f'The {result[1]} {result[2]}.', source='experience draft',
                      reason='Draft based on the documented result of the example above.', evidence=evidence)
    return None


def experience_range_proposal(field, years):
    matching = []
    for option in field.options:
        if not option.value:
            continue
        bounds = re.fullmatch(r'(\d+)(?:\s*[-–—]\s*(\d+))?(\+)?\s+years?', normalize(option.label))
        if not bounds:
            return None
        low = int(bounds[1])
        high = int(bounds[2] or bounds[1])
        if high < low:
            return None
        if low <= years and (bounds[3] or years <= high):
            matching.append(option.value)
    if len(matching) == 1:
        return Answer(value=matching[0], source='profile.experience_years', needs_review=True,
                      reason=f'Your profile records {years} years of overall experience. Confirm this range '
                             'for the jobs you held after graduating, excluding internships and personal projects.')
    return None


def resume_screening_proposal(field, question, rows):
    """Keep evidence-backed interpretations of employer screening questions reviewable."""
    if question == 'please select what type of industry experience you have' and field.type == 'multi_select':
        titles = [row for row in rows if row['key'].endswith('.title')
                  and re.search(r'\b(?:supply chain|supply management|procurement)\b', row['value'], re.I)]
        if titles and (value := _choice(field, 'General Logistics / Supply Chain')) is not None:
            return Answer(value=value, source='experience draft', evidence=evidence_rows(titles),
                          reason='Proposed from the supply management or procurement role on your resume.')

    if re.fullmatch(r'do you have at least 1 year of experience in technical support, customer success, '
                    r'pre-sales, or a similar customer-facing technical role', question):
        profiles = defaultdict(dict)
        for row in rows:
            key = row['key'].split('.')
            if len(key) >= 3 and key[-1] in ('title', 'start', 'end'):
                profiles[key[1]].setdefault(key[-1], []).append(row)
        for key, record in profiles.items():
            if any(len(record.get(part, [])) != 1 for part in ('title', 'start', 'end')):
                continue
            start, end = (education_month(record[part][0]['value']) for part in ('start', 'end'))
            if not start or not end or (end.year - start.year) * 12 + end.month - start.month <= 12:
                continue
            supported = [row for row in rows if row['key'].startswith(f'experience.{key}.bullet.')
                         and re.search(r'\b(?:clinical staff|customers?|clients?)\b', row['value'], re.I)
                         and re.search(r'\b(?:implementation|resolve issues|technical support)\b', row['value'], re.I)]
            if supported and (value := _choice(field, 'Yes')) is not None:
                return Answer(value=value, source='experience draft',
                              evidence=evidence_rows([record['start'][0], record['end'][0], supported[0]]),
                              reason='The dated resume role spans more than a year and includes technical implementation for customers.')

    if question == 'are you proficient in speaking and writing in english' and field.type in ('boolean', 'single_select'):
        presentations = [row for row in rows if re.search(r'\b(?:presented|briefed)\b.*\bleadership\b', row['value'], re.I)]
        if presentations and (value := _choice(field, 'Yes')) is not None:
            return Answer(value=value, source='experience draft', evidence=evidence_rows(presentations[:1]),
                          reason='Proposed from the English-language resume and documented presentations. Confirm your proficiency.')

    if question == 'do you have experience working with apis? if so, elaborate' and field.type in ('text', 'textarea'):
        for row in rows:
            if (re.search(r'\b(?:ticketmaster|apis?|endpoints?)\b', row['value'], re.I)
                    and not re.search(r'\b(?:csv|spreadsheet|manually|no apis?|without (?:an? )?apis?)\b', row['value'], re.I)
                    and (match := re.search(r'\b(pulls events [^.]+ from [^.]+)\.', row['value'], re.I))):
                value = ('One project on my resume ' + match[1] +
                         '. I can confirm those data sources and would need to verify the API details.')
                return Answer(value=value, source='experience draft',
                              evidence=evidence_rows([row]),
                              reason='Draft describes the data integration on your resume. Confirm the API or import method used.')
    return None


def search_preference_answer(field, question, criteria, job):
    """Use saved search selections where the employer asks for a similar preference."""
    if not criteria or not field.options:
        return None
    labels = []
    if question == 'where would you ideally like to work':
        for option in field.options:
            label = re.sub(r' office$', '', normalize(option.label))
            if any(normalize(city).startswith(label) for city in criteria['cities']):
                labels.append(option.label)
    elif question == 'what is your preferred work environment':
        selected = {'on-site': 'in-office', 'hybrid': 'hybrid', 'remote': 'remote'}
        workplaces = {selected.get(normalize(value)) for value in criteria['workplace']}
        labels = [o.label for o in field.options if normalize(o.label) in workplaces]
        arrangement = {'hybrid': 'hybrid', 'onsite': 'in-office', 'remote': 'remote'}.get(job.get('remote_status'))
        if len(labels) > 1:
            labels = [label for label in labels if normalize(label) == arrangement]
    elif question == 'what company stages are you interested in' and criteria['prefer_startups']:
        labels = [o.label for o in field.options if normalize(o.label) in ('seed', 'series a')]
    elif (question == 'which industries are you interested in'
          and 'AI Engineer' in criteria.get('role_categories', [])):
        labels = [o.label for o in field.options if normalize(o.label) == 'vertical ai']
    elif (question == 'what type(s) of opportunities are you interested in'
          and normalize(job.get('employment_type') or '') in ('full-time', 'full time', 'full_time', 'fulltime')):
        labels = [o.label for o in field.options if normalize(o.label).startswith('full-time operating role')]
    if labels and (value := _choice(field, '\n'.join(labels))) is not None:
        return Answer(value=value, source='workplace proposal', needs_review=True,
                      reason='Proposed from your saved Finder criteria. Adjust it if your preference for this role differs.')
    return None
