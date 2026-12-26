"""Editable fallbacks for questions the verified answer paths could not resolve."""
import re

from .application_judgment import eligibility_question, normalize
from .ats_drafting import Answer, _choice, _profile_choice, outside_applicant_section
from .ats_consent import human_only
from .deck_age import age_requirement
from .deck_profile_answers import education_month, education_records, evidence_rows, graduation_date
from .intake_claims import previous_interview
from .interview_resume import experience_years, history
from .posting_guard import clean_posting

DRAFT_CATEGORIES = {'experience', 'skill', 'proficiency', 'language', 'tenure'}
GENERIC = set("""
    a an at be by in on to as via if so then got can tell it any about and are best comfortable
    describe did do doe experience field for from full
    have how industry least level many more most of or please post professional proficient role fluent speak speaking
    specific than that the these this time tool total use used using what when which with work
    worked working year you your specify one them will all select following currently hold member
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


STARTUP = re.compile(r'\b(?:start[ -]?up|(?:co[ -]?)?founder|co[ -]?founded)\b', re.I)
TRAINING = re.compile(r'\b(?:intern(?:ship)?|summer|part.time)\b', re.I)


def tenure(field, rows, today):
    question = normalize(field.label)
    minimum = re.search(r'\b(\d{1,3}|one|two|three|four|five)(?:\+| or more)? years?\b', question)
    focus = terms(question) - {'graduate', 'postgraduate', 'one', 'two', 'three', 'four', 'five', 'relevant', 'minimum'}
    general = re.fullmatch(
        r'how many years (?:of )?(?:relevant,? )?(?:post[ -]college )?(?:work )?experience do you have'
        r'(?: in this (?:role|position) or similar (?:roles|positions))?\??', question)
    if general or re.search(r'\b(?:consulting or technical|technical or consulting) experience\b', question):
        focus = set()
        general = True
    startup = 'startup' in focus
    roles = {row['key'].split('.')[1] for row in rows if row['key'].startswith('experience.')
             and (not focus or focus <= terms(row['value']) or startup and STARTUP.search(row['value']))}
    leadership = re.fullmatch(
        r'do you have (?:at least )?(?:\d+|one|two|three|four|five)(?:\+| or more)? years? of '
        r'(?:experience (?:managing(?:, mentoring,? or developing)? (?:team members|people|teams)|'
        r'leading teams)|people management experience)(,? with a track record of creating clarity and accountability)?\??',
        question)
    duties = []
    if leadership:
        duties = [r for r in rows if r['key'].startswith('experience.') and '.bullet.' in r['key']
                  and re.search(r'\b(?:led|directed|managed|supervised|mentored)\b[^.]{0,54}\b'
                                r'(?:team|teams|staff|employees|direct reports)\b', r['value'], re.I)
                  and (not leadership[1] or re.search(r'\b(?:assigned|delegated|set priorities|accountability)\b',
                                                      r['value'], re.I))]
        roles = {r['key'].split('.')[1] for r in duties}
    if general or re.search(r'full.time|post.graduat', question):
        roles -= {row['key'].split('.')[1] for row in rows if row['key'].endswith('.title')
                  and TRAINING.search(row['value'])}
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
    if general:
        reason = (f'I counted {years} full years across dated roles, excluding internships and overlapping months. '
                  'Check which responsibilities match this role.')
    if leadership:
        reason = (f'Full years in roles documenting team leadership: {years}. '
                  'Check how long you managed people within those roles.')
    if minimum:
        number = minimum[1]
        threshold = int(number) if number.isdigit() else ('zero', 'one', 'two', 'three', 'four', 'five').index(number)
        label = 'Yes' if years >= threshold else 'No'
    else:
        label = next((o.label for o in field.options if includes_years(normalize(o.label), years)), str(years))
    if value := _choice(field, label):
        return draft(value, reason, duties + [r for r in related if r['key'].endswith(('.title', '.start', '.end'))])


def experience_choice(field, question, rows):
    bullets = [r for r in rows if '.bullet.' in r['key'] and isinstance(r['value'], str)]
    if not bullets:
        return None

    def examples(pattern):
        return [r for r in bullets if re.search(pattern, r['value'], re.I)]

    if question.startswith('how often do you write or review code'):
        code = examples(r'\b(?:built|developed|wrote|implemented)\b.*\b(?:code|python|javascript|typescript|sql)\b')
        if code and (value := _choice(field, 'Occasionally')):
            return draft(value, 'Your résumé shows coding projects. Check how often you code now.', code[:2])
    if re.match(r'(?:do you actively use|how often do you use) ai (?:coding )?tools\b|'
                r'do you have hands-on technical experience implementing ai,', question):
        ai = examples(r'\b(?:trained|built|used|implemented|developed)\b.*\b(?:ai|llm|chatgpt|copilot|claude)\b')
        if ai and (value := _choice(field, 'Sometimes' if question.startswith('how often') else 'Yes')):
            return draft(value, 'Your résumé describes working with AI. Check the tools and frequency.', ai[:2])
    if question.startswith(('which best describes your strongest experience', 'have you led enterprise-scale software implementations')):
        led = examples(r'\b(?:led|directed|managed)\b.*\bimplementations?\b.*\b(?:clients?|customers?|hospitals?)\b')
        label = 'New customer implementations' if question.startswith('which') else 'Yes'
        if led and (value := _choice(field, label)):
            return draft(value, 'Your résumé shows implementation leadership. Check the scale and responsibilities.', led[:2])
    if re.fullmatch(r'have you ever worked at (?:a )?(?:series [a-z]-[a-z] / )?early-stage company', question):
        founders = [r for r in rows if r['key'].endswith('.title') and STARTUP.search(r['value'])]
        if founders and (value := _choice(field, 'Yes')):
            return draft(value, 'Your founder role suggests early-stage experience. Check the stage.', founders[:2])


def missing_experience(field, question, rows):
    if not re.match(r'(?:do you have (?:[a-z -]*experience\b|(?:(?:at least|more than) )?(?:\d+\+?|three)(?: or more)? years?\b)'
                    r'|have you (?:managed|worked directly|served as a liaison)\b)', question):
        return None
    if re.search(r'\b(?:not|never|without|fired|terminated|convicted|under|minor|disability|medical)\b', question):
        return None
    history = [r for r in rows if r['key'].startswith('experience.') and '.bullet.' in r['key']]
    if field.type != 'multi_select' and history and (value := _choice(field, 'No')):
        return draft(value, 'I couldn’t verify the requested experience from your résumé. Check for omitted work.')


def review_draft(field, profile, rows, today, category, *, company='') -> Answer | None:
    preferences = profile.get('answer_preferences', {})
    if (not preferences.get('draft_unverified', True)
            or field.type not in ('text', 'textarea', 'number', 'boolean', 'single_select', 'multi_select')
            or field.survey or clean_posting(field.label + ' ' + field.description)[1]):
        return None
    question = normalize(field.label).rstrip('?.: ')
    if (preferences.get('draft_unverified') and field.type in ('single_select', 'multi_select')
            and re.match(r'(?:have you worked with exchange market data licensing concepts\b|'
                         r'what is your level of familiarity with fix market data messaging\b|'
                         r'which of the following data distribution models have you worked with\b)', question)):
        def data_topic(text):
            return (normalize(text).replace('market data licensing concepts', 'market data')
                    .replace('endpoints and licensing models', 'endpoints')
                    .replace('partner onboarding/certification', 'partner onboarding'))
        options = [o.model_copy(update={'label': data_topic(o.label)}) for o in field.options]
        if eligibility_question(field.model_copy(update={'label': data_topic(question), 'options': options})):
            return None
        work = [r for r in rows if r['key'].startswith('experience.') and '.bullet.' in r['key']]
        if work and not any(re.search(r'\b(?:exchange (?:market )?data|exchange feeds|data distribution|'
                                      r'market data (?:licensing|feeds)|fix (?:messaging|market data))\b',
                                      r['value'], re.I) for r in work):
            labels = {'no experience with market data licensing concepts', 'none of the above',
                      'limited or no exposure to fix market data or streaming data interfaces'}
            matched = [o.label for o in field.options if normalize(o.label) in labels]
            if len(matched) == 1 and (value := _choice(field, matched[0])):
                return draft(value, 'I found no exchange data work in your résumé. Check the proposed experience level.')
    if human_only(field) or eligibility_question(field):
        return None
    choices = field.type in ('boolean', 'single_select', 'multi_select') and preferences.get('draft_unverified')
    if choices and (proposal := experience_choice(field, question, rows)):
        return proposal
    recent = re.fullmatch(r"if you(?: are|['’]re) less than (\d{1,2}) years out of school,? what is your undergraduate gpa", question)
    if recent and preferences.get('gpa') and field.type in ('number', 'text'):
        schools = education_records([r for r in rows if r['key'].startswith('education.')])
        if len(schools) == 1:
            record = next(iter(schools.values()))
            degrees, dates = record.get('degree', []), record.get('dates', [])
            if len(degrees) == len(dates) == 1 and re.search(r'\bbachelor', degrees[0]['value'], re.I):
                end = education_month(graduation_date(dates[0]['value']))
                if end and 0 < (today.year - end.year) * 12 + today.month - end.month < 12 * int(recent[1]):
                    return draft(str(preferences['gpa']), 'Check the GPA against your recent undergraduate degree.',
                                 degrees + dates)
    if previous_interview(question, normalize(company) or 'us'):
        if value := _choice(field, 'No'):
            return draft(value, 'Check whether you’ve interviewed with this company before.')
    if question == 'preferred first and last name' and profile.get('last_name'):
        if first := preferences.get('preferred_name') or profile.get('first_name'):
            return draft(f"{first} {profile['last_name']}", 'Check that this is the name you prefer to use.')
    if question == 'do you have a linkedin profile' and profile.get('linkedin_url'):
        return Answer(value=_choice(field, 'Yes'), source='profile.linkedin_url', needs_review=False,
                      reason='Matched your saved LinkedIn profile.')
    if question.startswith('do you know anyone ') and preferences.get('no_referrals'):
        return draft(_choice(field, 'No'), 'Check whether you know someone here, even without a referral.')
    if profile.get('has_restrictive_agreement') is False and question.startswith(
            'does your current employer have any restrictions on your ability to work'):
        return draft(_choice(field, 'No'), 'Check for any restrictions beyond your saved agreement answer.')
    if question.startswith('are you based in any of the following locations') and profile.get('state'):
        if value := _profile_choice(field, profile['state'], 'profile.state', {}, profile):
            return draft(value, 'Matched your state of residence. Confirm the location for this application.')
    if preferences.get('willing_any_location') and 'able to relocate' in question and field.type == 'text':
        return draft('Yes, I’m open to relocating.', 'Confirm you would move for this role.')
    if question == 'confirm graduation date' and field.options:
        dates = [row for row in rows if row['key'].startswith('education.') and row['key'].endswith('.dates')]
        if len(dates) == 1 and (year := re.search(r'\b(?:19|20)\d{2}\b', dates[0]['value'])):
            if not any(year[0] in o.label for o in field.options) and (value := _choice(field, 'Other')):
                return draft(value, 'Your education date falls outside the listed options.', dates)
    if category not in DRAFT_CATEGORIES and not re.search(r'\b(?:tools|agentic|ai tools|experience with)\b', question):
        return missing_experience(field, question, rows) if choices and category == 'other' else None
    rows = [r for r in rows if r['key'].startswith(('experience.', 'skills.'))
            and isinstance(r['value'], str) and r['value'].strip()]
    if category == 'tenure' or re.search(r'\byears?\b', field.label, re.I):
        proposed = tenure(field, rows, today)
        if proposed or not rows:
            return proposed
        if (field.type in ('text', 'number') and question.startswith('how many years')
                and 'experience' in question and preferences.get('draft_unverified')
                and not any(terms(question) & terms(r['value']) for r in rows)):
            return draft('0', 'No matching experience in your work history. Add any experience missing from your profile.')
        return missing_experience(field, question, rows) if choices else None
    if re.fullmatch(r'(?:do you have (?:any )?(?:prior )?start[ -]?up experience|have you (?:ever )?worked (?:at|for|in) a start[ -]?up)', question):
        founding = [r for r in rows if r['key'].startswith('experience.') and STARTUP.search(r['value'])]
        if founding and (value := _choice(field, 'Yes')):
            return draft(value, 'Your work history mentions founding a company or working at a startup.', founding[:2])
    if field.type not in ('boolean', 'single_select', 'multi_select'):
        return None
    skills = {normalize(row['value']): row for row in rows if row['key'].startswith('skills.')}
    if field.type == 'multi_select' and 'tools' in question:
        matches = [(o, skills[skill]) for o in field.options if o.value
                   for skill in map(normalize, o.label.split('/')) if skill in skills]
        if matches:
            return draft(list(dict.fromkeys(o.value for o, _ in matches)),
                         'Matched tools from your profile. Check the context of use.', [r for _, r in matches])
    if 'ai tools' in question:
        work = [r for r in rows if '.bullet.' in r['key']
                and re.search(r'\b(?:built|trained|developed|deployed|designed)\b.*\b(?:ai|llm)\b', r['value'], re.I)]
        labels = [o.label for o in field.options if re.match(r'i (?:design|build|automate)\b', normalize(o.label))]
        if work and len(labels) == 1:
            return draft(_choice(field, labels[0]), 'Check how often your work involves building AI tools.', work[:1])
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
    if choices:
        return missing_experience(field, question, rows)


OWNER = re.compile(r'\b(?:founder|owner|director|partner)\b', re.I)


def unverified_qualification(field, profile, evidence) -> Answer | None:
    """Propose No for unmatched skills only with an explicit preference for unverified drafts."""
    if (not field.required or field.type != 'single_select' or field.survey or field.description
            or not evidence.get('interview') or (profile.get('answer_preferences') or {}).get('draft_unverified') is not True
            or sorted(normalize(o.label) for o in field.options) != ['no', 'yes']
            or human_only(field) or eligibility_question(field) or outside_applicant_section(field)):
        return None
    question = normalize(field.label)
    if (not re.match(r'(?:(?:do you have|do you possess) (?:experience|(?:at least |minimum |a minimum of )?'
                     r'(?:one|two|three|\d+) (?:\(\d+\) )?years? of experience|strong understanding)|'
                     r'are you (?:proficient in|familiar with))\b', question)
            or re.search(r'\b(?:not|never|without|no|lack|unable|or less|convicted|disability|medical|terminated|fired)\b',
                         question)
            or clean_posting(field.label)[1]):
        return None
    topics = terms(question) - {'familiar', 'understanding', 'strong', 'two', 'three', 'minimum', 'posses'}
    if not topics or any(topics & terms(str(row['value'])) for row in evidence.get('rule_rows', [])):
        return None
    if value := _choice(field, 'No'):
        return draft(value, 'I found no matching experience. Check for qualifications missing from your profile.')


def required_draft(field, profile, evidence) -> Answer | None:
    """Last resort for a required question nothing else answered. Only answers that claim nothing new, always flagged."""
    interview = evidence.get('interview')
    if not interview or field.survey or field.file_upload or human_only(field) and len(field.options) != 1:
        return None
    question = normalize(field.label).rstrip('?.: *')
    rows = evidence.get('rule_rows', [])
    graduate = interview.get('degree.held') in ('bachelor', 'master', 'doctorate')
    disability = normalize((evidence.get('disclosures') or {}).get('disability') or '')

    def pick(label, reason):
        if value := _choice(field, label):
            return draft(value, reason)

    def only(pattern, reason):
        found = [o.label for o in field.options if o.value and re.fullmatch(pattern, normalize(o.label).rstrip('.'))]
        if len(found) == 1:
            return pick(found[0], reason)

    if len(field.options) == 1:
        if (profile.get('answer_preferences', {}).get('agree_acknowledgements', True)
                and re.search(r'\b(?:acknowledge|agree|consent|certify|confirm)\b', normalize(field.options[0].label))):
            return pick(field.options[0].label, 'This is the only choice. Read the terms before you agree.')
        return None
    if (field.options and any('.bullet.' in r['key'] for r in rows)
            and re.search(r'\b(?:how often do you use .*tools|years of .*start[ -]?up|tools have you used|'
                          r'professional organizations .*member|(?:licenses|certifications) .*hold)\b', question)
            and not clean_posting(field.label + ' ' + field.description)[1]):
        if STARTUP.search(question) and any(STARTUP.search(str(r['value'])) for r in rows):
            return None
        topics = terms(question)
        credentials = re.search(r'\b(?:professional organizations|licenses|certifications)\b', question)
        if credentials:
            resume = ' '.join(normalize(str(r['value'])) for r in rows)
            if re.search(r'\b(?:licen[cs]e[ds]?|certified|certifications?|members?(?:hip)?)\b', resume):
                return None
        for option in field.options:
            code, delimiter, name = option.label.partition(' - ')
            if credentials and delimiter and code.isupper():
                if normalize(name) in resume or re.search(rf"(?<!\w){re.escape(normalize(code))}(?!\w)", resume):
                    return None
            else:
                topics.update(terms(option.label))
        if not any(topics & terms(str(r['value'])) for r in rows):
            return only(r'none(?: of the above)?|not yet',
                        'I found no match in your résumé. Check for experience or qualifications you haven’t listed.')
    if re.search(r'\b(?:act|sat|gre|gmat|lsat)\b.{0,20}\bscores?\b', question):
        return only(r'(?:i )?(?:did not take|have not taken|not taken|not applicable|n/a).*',
                    'No score is saved. Pick yours if you took this test.')
    if disability.startswith('no') and re.match(
            r'(?:can|are) you\b.{0,40}\b(?:perform|do) (?:all of )?the essential (?:functions|duties)\b', question):
        return pick('Yes', 'You said you have no disability. Check that you can do the duties listed.')
    if graduate and (age := age_requirement(field)) and age['years'] == '18' and age['comparison'] not in ('under', 'younger than'):
        return pick('Yes', 'You hold a degree but no date of birth is saved. Check that you are 18 or older.')
    if proposal := unverified_qualification(field, profile, evidence):
        return proposal
    if interview.get('degree.held') == 'bachelor' and re.match(r'is your (?:academic )?advisor supportive\b', question):
        return pick('No', 'Your profile shows a finished bachelor’s degree and no advisor. Change this if one has agreed.')
    if re.match(r'have you ever been (?:separated|terminated|dismissed|discharged|fired|asked to resign)\b', question):
        return pick('No', 'Nothing in your profile says so. Check this.')
    if re.match(r'do you (?:currently )?(?:hold|have)\b.{0,30}\b(?:directorships?|board (?:memberships?|seats?))\b', question):
        owns = any(r['key'].endswith('.title') and OWNER.search(r['value']) and any(
            end['key'] == r['key'].removesuffix('title') + 'end' and end['value'].casefold() == 'present'
            for end in rows) for r in rows)
        return None if owns else pick('No', 'No current board or owner role is on your résumé. Check this.')
    if field.type == 'text' and re.search(r'\b(?:aliases|other names?)\b', question) and 'n/a' in question:
        return draft('N/A', 'No other names are saved. Add any you have used.')
    if (interview.get('clearance.held') == 'none' and 'clearance' in question
            and not re.search(r'\b(?:obtain|willing|eligible)\b', question)):
        return only(r'never held (?:a )?(?:security )?clearance|none',
                    'You said you hold no clearance. Check that you never held one.')
    if re.match(r'can you speak [a-z]+ fluently\b', question):
        return pick('No', 'This language is not on your résumé or interview. Change this if you speak it.')
    if (interview.get('work_authorization.status') == 'us_citizen'
            and profile.get('visa_sponsorship', {}).get('United States') is False
            and re.match(r'(?:do|will) you\b.{0,60}\b(?:require|need) immigration sponsorship to work at [\w .&-]+', question)):
        return pick('No', 'You are a US citizen. If this role is outside the US, you may need sponsorship.')


def unanswered_prompt(field):
    question = normalize(field.label)
    if 'tax residenc' in normalize(field.description):
        return 'Which country and state should we use for tax residency?'
    if score := re.fullmatch(r'(act|gre|sat|gmat|lsat) score', question):
        return f'Which {score[1].upper()} score or non-score option applies to you?'
    if re.search(r'\b(?:visa|immigration) sponsorship\b', question):
        return 'For the country where you’d work, do you need sponsorship now or later?'
    if 'essential functions' in question:
        return 'Can you do the duties listed for this role, with or without reasonable accommodations?'
    if 'directorships' in question:
        return 'Do you have an active board position or significant outside ownership?'
    if 'aliases' in question:
        return 'Which other names have you used, if any?'
    if 'separated from a previous employer' in question:
        return 'Have you left a job under any of the circumstances listed here?'
    if 'advisor supportive' in question:
        return 'Has your advisor confirmed support for this residency?'
    if 'university you are currently attending' in question:
        return 'Are you currently enrolled at a university in the requested country?'
    if 'professional organizations' in question:
        return 'Which listed organizations do you belong to, if any?'
    if 'licenses and certifications' in question:
        return 'Which listed licenses or certifications do you hold, if any?'
    if 'language skill' in question:
        return 'Which of these languages do you speak?'
    if 'fluently' in question:
        return 'Can you speak the requested language fluently?'
    if 'sql' in question and 'proficiency' in question:
        return 'Which option describes the queries you can write independently?'
    if 'virology focus' in question:
        return 'Which specialty matches your work, if any?'
    if 'do not use ai' in question:
        return 'The employer asks for your own words. What drew you to this role?'
    if 'arbitration agreement' in question:
        return 'Have you read the arbitration agreement and do you accept it?'
    if 'knowingly withheld' in question or 'certification and consent' in question:
        return 'After reading the terms, can you certify the statements above?'
    if re.search(r'\bnda\b', question) and 'full name' in question:
        return 'Do you agree to the NDA? Type your full name only if you do.'
