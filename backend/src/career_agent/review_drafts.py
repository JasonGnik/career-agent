"""Editable fallbacks for questions the verified answer paths could not resolve."""
import re

from .answer_rules import unique_option
from .application_judgment import eligibility_question, normalize
from .ats_drafting import Answer, _choice, outside_applicant_section, profile_label
from .ats_consent import biometric, human_only
from .deck_age import age_requirement
from .deck_profile_answers import education_month, education_records, evidence_rows, graduation_date
from .deck_writing import AI_EVIDENCE
from .intake_claims import previous_interview
from .interview_resume import experience_years, history
from .posting_guard import clean_posting

DRAFT_CATEGORIES = {'experience', 'skill', 'proficiency', 'language', 'tenure'}
STARTUP = re.compile(r'\b(?:start[ -]?up|(?:co[ -]?)?founder|co[ -]?founded)\b', re.I)
AI_EXPERIENCE = re.compile(
    AI_EVIDENCE.pattern + r'|\b(?:artificial intelligence|(?:language|multimodal|generative) models?|'
    r'llms|genai|gpt\w*|deepseek|perplexity|midjourney|amazon q|llama|code completion)\b', re.I)
TRAINING = re.compile(r'\b(?:intern(?:ship)?|summer|part.time)\b', re.I)
PROMPTS = {
    'sponsorship': 'For the country where you’d work, do you need sponsorship now or later?',
    'essential functions': 'Can you do the duties listed for this role, with or without reasonable accommodations?',
    'aliases': 'Which other names have you used, if any?',
    'licenses and certifications': 'Which listed licenses or certifications do you hold, if any?',
    'language skill': 'Which of these languages do you speak?',
    'do not use ai': 'The employer asks for your own words. What drew you to this role?',
    'arbitration agreement': 'Have you read the arbitration agreement and do you accept it?',
}
GENERIC = set("""
    a an at be by in on to as via if so then got can tell it any about and are best comfortable
    describe did do doe experience field for from full
    have how industry least level many more most of or please post professional proficient role fluent speak speaking
    specific than that the these this time tool total use used using what when which with work
    worked working year you your specify one them will all select following currently hold member
""".split())


def terms(text):
    words = re.findall(r'[a-z][a-z0-9+#]*', text.casefold())
    return {word.removesuffix('s') if len(word) > 3 else word for word in words if word not in GENERIC} - GENERIC


def draft(value, reason, rows=()):
    return Answer(value=value, source='review draft', needs_review=True,
                  reason=reason, evidence=evidence_rows(rows))


def tenure(field, rows, today):
    question = normalize(field.label)
    minimum = re.search(r'\b(\d{1,3}|one|two|three|four|five)(?:\+| or more)? years?\b', question)
    rows = [r for r in rows if r['key'].startswith('experience.')]
    focus = terms(question) - {'graduate', 'postgraduate', 'two', 'three', 'four', 'five', 'relevant', 'minimum',
                               'similar', 'position', 'college'}
    leadership = re.fullmatch(
        r'do you have (?:at least )?\d+\+? years? of experience (?:managing(?:, mentoring,? or developing)?|leading) '
        r'(?:team members|people|teams)(,? with a track record of creating clarity and accountability)?\??', question)
    if leadership:
        matches = [r for r in rows if '.bullet.' in r['key']
                   and re.search(r'\b(?:led|directed|managed|supervised|mentored)\b[^.]{0,54}\b'
                                 r'(?:teams?|staff|employees|direct reports)\b', r['value'], re.I)
                   and (not leadership[1] or re.search(r'\b(?:assigned|delegated|set priorities|accountability)\b',
                                                       r['value'], re.I))]
    else:
        matches = [r for r in rows if focus <= terms(r['value']) or 'startup' in focus and STARTUP.search(r['value'])]
    roles = {r['key'].split('.')[1] for r in matches}
    if not focus or re.search(r'full.time|post.graduat', question):
        roles -= {r['key'].split('.')[1] for r in rows if r['key'].endswith('.title') and TRAINING.search(r['value'])}
    related = [r for r in rows if r['key'].split('.')[1] in roles and r['key'].endswith(('.title', '.start', '.end'))]
    jobs, _ = history(related)
    dated = [job for job in jobs if job.get('previous_start') and job.get('previous_end')]
    for job in dated:
        if normalize(job['previous_end']) in ('now', 'present', 'current', 'ongoing'):
            job['previous_end'] = today.strftime('%Y-%m')
    duration = experience_years(dated)
    if duration is None:
        return None
    years = int(duration)
    if minimum:
        number = minimum[1]
        threshold = int(number) if number.isdigit() else ('zero', 'one', 'two', 'three', 'four', 'five').index(number)
        value = _choice(field, 'Yes' if years >= threshold else 'No')
    elif field.options:
        def includes_years(option):
            bounds = re.fullmatch(r'(\d+)(?:\s*[-–—]\s*(\d+)|(\+))?(?: years?)?', normalize(option))
            return bounds and int(bounds[1]) <= years and (bounds[3] or years <= int(bounds[2] or bounds[1]))
        value = unique_option(field, includes_years)
    else:
        value = _choice(field, str(years))
    if value:
        return draft(value, f'Estimated {years} full years. Check which responsibilities qualify.',
                     matches + related if leadership else related)


def review_draft(field, profile, rows, today, category, *, company='') -> Answer | None:
    preferences = profile.get('answer_preferences', {})
    if (not preferences.get('draft_unverified', True)
            or field.type not in ('text', 'textarea', 'number', 'boolean', 'single_select', 'multi_select')
            or field.survey or human_only(field) or clean_posting(field.label + ' ' + field.description)[1]):
        return None
    question = normalize(field.label).rstrip('?.: ')
    choices = field.type in ('boolean', 'single_select', 'multi_select') and preferences.get('draft_unverified')
    if choices and question.startswith('do you have a '):
        key = profile_label(question.removeprefix('do you have a '))
        if key in ('linkedin_url', 'github_url', 'portfolio_url', 'website') and profile.get(key):
            return draft(value, 'Matched a saved profile link.') if (value := _choice(field, 'Yes')) else None
    if choices and re.search(r'\b(?:market data|data distribution models)\b', question):
        # Licensing concepts describe the market, not an applicant credential.
        def topic(text):
            return re.sub(r'licensing (?:concepts|models)|onboarding/certification', '', text, flags=re.I)
        options = [o.model_copy(update={'label': topic(o.label)}) for o in field.options]
        if eligibility_question(field.model_copy(update={'label': topic(question), 'options': options})):
            return None
        value = unique_option(field, lambda label: re.match(r'no experience\b|none of the above$|limited or no exposure\b', label))
        if value and any('.bullet.' in r['key'] for r in rows):
            return draft(value, 'Check the proposed level of market data experience.')
    if eligibility_question(field):
        return None
    recent = re.fullmatch(r"if you(?: are|['’]re) less than (\d{1,2}) years out of school,? what is your undergraduate gpa", question)
    if recent and preferences.get('gpa') and field.type in ('number', 'text'):
        match list(education_records(rows).values()):
            case [{'degree': [degree], 'dates': [dates]}] if re.search(r'\bbachelor', degree['value'], re.I):
                end = education_month(graduation_date(dates['value']))
                if end and 0 < (today.year - end.year) * 12 + today.month - end.month < 12 * int(recent[1]):
                    return draft(str(preferences['gpa']), 'Check the GPA against your degree.', [degree, dates])
    if previous_interview(question, normalize(company) or 'us') and (value := _choice(field, 'No')):
        return draft(value, 'Check whether you’ve interviewed with this company before.')
    rows = [r for r in rows if r['key'].startswith(('experience.', 'skills.'))
            and isinstance(r['value'], str) and r['value'].strip()]
    if choices and question.startswith('how often do you write or review code') and (value := _choice(field, 'Occasionally')):
        pattern = r'\b(?:built|developed|wrote|implemented)\b.*\b(?:code|python|javascript|typescript|sql)\b'
        related = [r for r in rows if '.bullet.' in r['key'] and re.search(pattern, r['value'], re.I)]
        if related:
            return draft(value, 'Check this estimate against your current responsibilities.', related[:2])
    if category not in DRAFT_CATEGORIES:
        return None
    years = category == 'tenure' or re.search(r'\byears?\b', question)
    if years and (proposal := tenure(field, rows, today)):
        return proposal
    focus = terms(field.label)
    if field.type in ('text', 'textarea', 'number') and not (
            field.required and field.type == 'text' and not years and category in ('skill', 'experience')
            and not any(focus & terms(row['value']) for row in rows)):
        return None
    skills = {normalize(row['value']): row for row in rows if row['key'].startswith('skills.')}
    matches = [(o.value, skills[skill]) for o in field.options if o.value
               for skill in map(normalize, o.label.split('/')) if skill in skills]
    if choices and category == 'experience' and field.type == 'single_select':
        for option in field.options:
            name, _, rest = normalize(option.label).partition(' / ')
            topic = terms(name.removeprefix('new '))
            matches.extend((option.value, row) for row in rows if option.value and topic and topic <= terms(row['value'])
                           and ('.bullet.' in row['key'] and len(topic) > 1
                                or row['key'].endswith('.title') and terms(rest) & terms(question)))
    values = list(dict.fromkeys(value for value, _ in matches))
    if values and (len(values) == 1 or field.type == 'multi_select'):
        return draft(values if field.type == 'multi_select' else values[0],
                     'Check this match against your experience.', [row for _, row in matches])
    if category == 'language' and focus:
        if focus <= terms(preferences.get('languages') or '') and (value := _choice(field, 'Yes')):
            return draft(value, 'Matched your saved languages. Check the requested proficiency.')
        return None
    if focus and not years:
        related = [r for r in rows if not r['key'].endswith(('.company', '.start', '.end'))
                   and (focus <= terms(r['value']) or focus in ({'startup'}, {'start', 'up'}) and STARTUP.search(r['value']))]
        if related and (value := _choice(field, 'Yes')):
            return draft(value, 'Related experience suggests this answer. Check the scope and proficiency.', related[:2])
    if (focus and preferences.get('draft_unverified') and field.type != 'multi_select' and re.match(r'do you have\b.*\b(?:experience|years?)\b', question)
            and not re.search(r'\b(?:not|never|without|fired|terminated|convicted|under|minor|disability|medical)\b', question)
            and any('.bullet.' in r['key'] for r in rows) and (value := _choice(field, 'No'))):
        return draft(value, 'I couldn’t verify the requested experience from your résumé. Check for omitted work.')


def unverified_qualification(field, profile, evidence) -> Answer | None:
    question = normalize(field.label)
    if (field.required and evidence.get('interview') and field.type == 'single_select' and not field.description
            and not field.survey and not human_only(field) and (profile.get('answer_preferences') or {}).get('draft_unverified') is True
            and re.match(r'are you (?:proficient in|familiar with)\b', question)
            and sorted(normalize(o.label) for o in field.options) == ['no', 'yes']
            and not (eligibility_question(field) or outside_applicant_section(field) or clean_posting(field.label)[1])
            and not re.search(r'\b(?:not|never|without|no|lack|unable|or less|convicted|disability|medical|terminated|fired)\b', question)
            and (topics := terms(question) - {'familiar'}) and not any(topics & terms(str(r['value'])) for r in evidence.get('rule_rows', []))):
        return draft(_choice(field, 'No'), 'Check for qualifications missing from your profile.')


def required_draft(field, profile, evidence) -> Answer | None:
    """Last resort for a required question nothing else answered. Only answers that claim nothing new, always flagged."""
    interview = evidence.get('interview')
    if (not interview or field.survey or field.file_upload or biometric(field)
            or human_only(field) and len(field.options) != 1):
        return None
    question = normalize(field.label).rstrip('?.: *')
    if field.type == 'location' and not field.options and profile_label(question) == 'location' and profile.get('location'):
        return draft(profile['location'], 'Check that your current residence is the location requested.')
    rows = evidence.get('rule_rows', [])
    graduate = interview.get('degree.held') in ('bachelor', 'master', 'doctorate')

    def pick(label, reason):
        value = unique_option(field, re.compile(label, re.I).fullmatch) if field.options else _choice(field, label)
        if value:
            return draft(value, reason)

    if len(field.options) == 1:
        if (profile.get('answer_preferences', {}).get('agree_acknowledgements', True)
                and re.search(r'\b(?:acknowledge|agree|consent|certify|confirm)\b', normalize(field.options[0].label))):
            return draft(field.options[0].value, 'This is the only choice. Read the terms before you agree.')
        return None
    ai_use = re.search(r'\b(?:(?:how (?:(?:often|frequently|extensively) )?(?:(?:do|have) )?|the way )'
                       r'you (?:currently )?(?:used?|rely on)|experience (?:using|with)) ai\b', question)
    if (field.options and any('.bullet.' in r['key'] for r in rows)
            and (ai_use or re.search(r'\b(?:how often do you use .*tools|years of .*start[ -]?up|tools have you used|'
                                     r'professional organizations .*member|(?:licenses|certifications) .*hold)\b', question))
            and not clean_posting(field.label + ' ' + field.description)[1]):
        resume = ' '.join(normalize(str(r['value'])) for r in rows)
        if ai_use:
            history = re.sub(r'\bcursor[ -](?:based[ -])?pagination\b', '', resume)
            if (field.type != 'single_select' or AI_EXPERIENCE.search(history)
                    or AI_EXPERIENCE.search(str(profile.get('answers', {})))):
                return None
            return pick(r"not yet|i (?:haven['’]t|have not) used ai tools (?:at|in my) work(?: yet)?|"
                        r'i do not use ai tools for my work, but i am not against it',
                        'I found no AI tool use in your work history. Check this against your experience.')
        if STARTUP.search(question) and STARTUP.search(resume):
            return None
        topics = terms(question)
        credentials = re.search(r'\b(?:professional organizations|licenses|certifications)\b', question)
        if credentials and re.search(r'\b(?:licen[cs]e[ds]?|certified|certifications?|members?(?:hip)?)\b', resume):
            return None
        for option in field.options:
            code, delimiter, name = option.label.partition(' - ')
            if credentials and delimiter and code.isupper():
                if normalize(name) in resume or re.search(rf"(?<!\w){re.escape(normalize(code))}(?!\w)", resume):
                    return None
            else:
                topics.update(terms(option.label))
        if not topics & terms(resume):
            return pick(r'none(?: of the above)?|not yet',
                        'I found no match in your résumé. Check for experience or qualifications you haven’t listed.')
    if field.options and re.search(r'\b(?:act|sat|gre|gmat|lsat)\b.{0,20}\bscores?\b', question):
        return pick(r'(?:i )?(?:did not take|have not taken|not taken|not applicable|n/a).*',
                    'No score is saved. Pick yours if you took this test.')
    if re.match(r'(?:can|are) you (?:able to )?(?:perform|do) (?:all (?:of )?)?(?:the )?essential (?:functions|duties)\b', question):
        return pick('Yes', 'Check that you can perform the duties with or without reasonable accommodation.')
    if graduate and (age := age_requirement(field)) and age['years'] == '18' and age['comparison'] not in ('under', 'younger than'):
        return pick('Yes', 'You hold a degree but no date of birth is saved. Check that you are 18 or older.')
    if interview.get('degree.held') == 'bachelor' and re.match(r'is your (?:academic )?advisor supportive\b', question):
        return pick('No', 'Your profile shows a finished bachelor’s degree and no advisor. Change this if one has agreed.')
    if re.match(r'have you ever been (?:separated|terminated|dismissed|discharged|fired|asked to resign)\b', question):
        return pick('No', 'Nothing in your profile says so. Check this.')
    if re.match(r'do you (?:currently )?(?:hold|have)\b.{0,30}\b(?:directorships?|board (?:memberships?|seats?))\b', question):
        if not any(r['key'].endswith('.title') and re.search(r'\b(?:founder|owner|director|partner)\b', r['value'], re.I)
                   for r in rows):
            return pick('No', 'No board or owner role is on your résumé. Check this.')
    if field.type == 'text' and re.search(r'\b(?:aliases|other names?)\b', question) and 'n/a' in question:
        return draft('N/A', 'No other names are saved. Add any you have used.')
    if (field.options and interview.get('clearance.held') == 'none' and 'clearance' in question
            and not re.search(r'\b(?:obtain|willing|eligible)\b', question)):
        return pick(r'never held (?:a )?(?:security )?clearance|none',
                    'You said you hold no clearance. Check that you never held one.')
    if (interview.get('work_authorization.status') == 'us_citizen'
            and profile.get('visa_sponsorship', {}).get('United States') is False
            and re.match(r'(?:do|will) you\b.{0,60}\b(?:require|need) immigration sponsorship to work at [\w .&-]+', question)):
        return pick('No', 'You are a US citizen. If this role is outside the US, you may need sponsorship.')
    return unverified_qualification(field, profile, evidence)


def unanswered_prompt(field):
    question = normalize(field.label)
    if 'tax residenc' in normalize(field.description):
        return 'Which country and state should we use for tax residency?'
    if score := re.fullmatch(r'(act|gre|sat|gmat|lsat) score', question):
        return f'Which {score[1].upper()} score or non-score option applies to you?'
    return next((prompt for key, prompt in PROMPTS.items() if key in question), None)
