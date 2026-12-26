"""Map imported candidate facts and stated preferences onto application controls."""
import re
from collections import defaultdict
from datetime import date, datetime

from .application_judgment import normalize
from .ats_drafting import Answer, _choice, outside_applicant_section, profile_label
from .ats_education import ashby_education_part, education_match, main_label, words
from .profile_projection import usable


EDUCATION_PROMPTS = {
    'degree_held': r'do you have a (?:college|bachelor.s|(?:four|4)[ -]year) degree|did you graduate from a 4.year university',
    'school': (r'(?:please )?select your (?:college or university|university or college|university|college)|'
               r'undergraduate institution|university or school attended|(?:school|college|university)(?: name)?'
               r'|what institution\(s\) did you graduate from|where did you attend and graduate from your undergraduate studies'
               r'|if you did graduate from a 4.year university, which one did you earn your degree'
               r'|what school do you attend \(or most recently attended\)'
               r'|which (?:four|4)[ -]year (?:college|university) did you attend'),
    'degree': (r'which of the following best describes your highest level of completed education|'
               r'(?:highest )?(?:education level|degree(?: type)?)|what (?:college )?degree did you earn'
               r'|(?:(?:what is|what.s) (?:your|the) )?highest level of education'
               r'(?: (?:that )?(?:you(?: have|.ve) )?(?:achieved|completed))?(?:\? did you receive a degree)?'
               r'|what degree and major are you pursuing \(or did you complete\)'),
    'major': r'(?:undergraduate )?major|(?:please select your )?field of study|discipline|what was your undergraduate major',
    'minor': r'(?:academic )?minor',
    'major_minor': r'what was your major/minor',
    'graduation': (r'date of graduation|graduation date|graduation month and year'
                   r'|when do you graduate \(or when did you graduate\)\? month and year'),
    'year': r'graduation year|year of graduation|please provide the year in which your most recent university degree (?:\(referenced in the previous question\) )?was conferred',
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


def education_dates(value):
    return re.split(r'\s*(?:[–—]|\s-\s|\sto\s)\s*', value.strip(), maxsplit=1)


def graduation_date(value):
    dates = education_dates(value)
    if len(dates) == 2:
        start, end = map(education_month, dates)
        if not start or not end or start > end:
            return ''
    return dates[-1]


def estimated_enrollment(graduation, degree):
    end = education_month(graduation)
    if not end:
        return None
    if re.match(r"bachelor|b\.?[as]\b|bsc\b", degree, re.I):
        years = 4
    elif re.match(r"master|associate|mba\b|m\.?[as]\b", degree, re.I):
        years = 2
    else:
        return None
    return end.replace(year=end.year - years, month=9 if end.month < 9 else 1)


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


def school_name(raw):
    institution, separator, _ = raw.partition('|')
    if separator:
        institution = re.sub(r', [A-Z]{2,4}$', '', institution.strip())
    return institution.strip()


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
    dates = education_dates(data.get('dates', ''))
    start = education_month(dates[0]) if len(dates) == 2 else None
    estimated = len(dates) == 1 and part.startswith('startDate-')
    if estimated:
        start = estimated_enrollment(dates[0], degree)
    end = education_month(dates[-1])
    values = {
        'school': school_name(data['school']),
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
    return Answer(value=values[part], source='profile.education', needs_review=estimated,
                  reason='Estimated from degree and graduation date.' if estimated else 'Matched the imported education record.',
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


def doctoral_graduation(rows):
    degrees = []
    doctorates = []
    for record in education_records(rows).values():
        if len(record.get('degree', [])) != 1 or len(record.get('dates', [])) != 1:
            return None
        degree, dates = record['degree'][0], record['dates'][0]
        if not isinstance(degree['value'], str) or not isinstance(dates['value'], str):
            return None
        degrees.extend([degree, dates])
        end = graduation_date(dates['value'])
        if re.match(r'(?:ph\.?d|doctor of philosophy|doctorate)\b', degree['value'], re.I):
            if not education_month(end):
                return None
            doctorates.append((degree, dates, end))
        elif not (re.match(r'(?:bachelor|master|associate|b\.?[as]|m\.?[as]|mba|bsc)\b', degree['value'], re.I)
                  and completed_date(end)):
            return None
    if len(doctorates) == 1:
        degree, dates, end = doctorates[0]
        return Answer(value=end, source='profile.education', needs_review=True,
                      reason='Confirm your PhD graduation date.', evidence=evidence_rows([degree, dates]))
    if degrees and not doctorates:
        return Answer(value='N/A', source='profile.education', needs_review=True,
                      reason='Your education history only lists completed degrees below a doctorate. Are you pursuing a PhD now?',
                      evidence=evidence_rows(degrees))


def education_answer(field, question, rows):
    if field.type in ('text', 'textarea') and re.fullmatch(
            r'(?:when|what) is your (?:target|expected|anticipated) graduation date for (?:your )?(?:ph\.?d|doctorate)',
            question):
        return doctoral_graduation(rows)
    if re.match(r'which (?:university|college|school) are you currently attending or did you last attend\?', question):
        question = 'school'
    key = next((key for key, pattern in EDUCATION_PROMPTS.items() if re.fullmatch(pattern, question)), None)
    if not key:
        return None
    requires_completion = key in ('degree_held', 'degree', 'graduation', 'year', 'education') or 'graduate' in question
    bachelor_required = bool(re.search(r'\b(?:four|4)[ -]year\b|\bbachelor', question))
    records = []
    for record in education_records(rows).values():
        if any(len(items) != 1 or not isinstance(items[0]['value'], str) for items in record.values()):
            return None
        data = {key: items[0]['value'] for key, items in record.items()}
        data['dates'] = graduation_date(data.get('dates', ''))
        if requires_completion and not completed_date(data['dates']):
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
    graduated = data['dates']
    separate = completed_date(graduated)
    school = data.get('school', '').partition('|')[0].strip() if field.options else school_name(data.get('school', ''))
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
        if key == 'school':
            if school_label := education_match(value, [o.label for o in field.options if o.value]):
                aliases.append(school_label)
        if key == 'major' and re.fullmatch(r'(?:business )?(?:management(?: information systems)?|administration|finance|accounting|marketing)', normalize(major)):
            aliases += ['Business & Management', 'Business']
        if key == 'degree' and level == 2:
            if re.match(r'bachelor of science\b', normalize(degree)):
                aliases += ['Bachelor of Science', 'BS', 'B.S.']
            elif re.match(r'bachelor of arts\b', normalize(degree)):
                aliases += ['Bachelor of Arts', 'BA', 'B.A.']
            aliases += ["Bachelor's Degree", 'Bachelors', "Bachelor's", 'BS/BA', "Bachelor's degree, or equivalent"]
        matches = [o.value for o in field.options if o.value and words(o.label) in {words(alias) for alias in aliases}]
        if len(matches) == 1:
            picked = matches if field.type == 'multi_select' else matches[0]
    if picked is not None:
        return Answer(value=picked, source='profile.education', needs_review=False,
                      reason='Matched the imported education record.',
                      evidence=evidence_rows(row for items in record.values() for row in items))
    return None


def start_date_answer(field, question, profile):
    if outside_applicant_section(field):
        return None
    if 'available to start' in question and field.options and profile.get('notice_period'):
        if selected := _choice(field, profile['notice_period']):
            return Answer(value=selected, source='review draft',
                          reason='Proposed from your notice period. Check your availability for this start date.')
    if profile_label(question) != 'start_date' and not re.fullmatch(
            r'how quickly are you looking to start a new role|'
            r'(?:what is your timeline\s*/\s*)?when are you looking to start a new role|'
            r'when (?:is the earliest you can start|can you start working)|'
            r'(?:(?:what(?:.s| is)|when is) your )?(?:earliest )?(?:potential |available )?start date|'
            r'when (?:would you be|are you) available to start(?: work| in this (?:role|position))?|'
            r'(?:what is your |please outline your )?(?:current )?notice period or earliest '
            r'(?:possible |available )?start date', question):
        return None
    if not (value := profile.get('start_date')):
        return None
    picked = _choice(field, value)
    if picked is None and field.type == 'single_select':
        day = date.fromisoformat(value)
        if 'available to start' in question:
            months = [(start, option.value) for option in field.options if option.value
                      and (start := education_month(option.label)) and start >= day]
            if months:
                earliest = min(start for start, _ in months)
                matches = [code for start, code in months if start == earliest]
                if len(matches) == 1:
                    months_later = (earliest.year - day.year) * 12 + earliest.month - day.month
                    delayed = months_later > (0 if day.day == 1 else 1)
                    return Answer(value=matches[0], source='profile.start_date', needs_review=delayed,
                                  reason=f'First offered month starting on or after your available date, {value}.'
                                  + (' Confirm that a later start works for you.' if delayed else ''))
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


def experience_proposal(field, question, rows):
    pattern = next((evidence for prompt, evidence in EVIDENCED_YES if re.search(prompt, question)), None)
    proposal = next((evidence for prompt, evidence in EXPERIENCE_PROPOSALS if re.search(prompt, question)), None)
    if (pattern or proposal) and field.type in ('boolean', 'single_select'):
        matched = [row for row in rows if re.search(pattern or proposal, row['value'], re.I)]
        if matched and (value := _choice(field, 'Yes')) is not None:
            return Answer(value=value, source='experience draft' if proposal else 'profile.experience',
                          needs_review=bool(proposal),
                          reason='Supported by the documented implementation experience.',
                          evidence=evidence_rows(matched[:1]))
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
