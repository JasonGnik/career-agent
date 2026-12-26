"""Fill observed controls from candidate evidence and verify each step before advancing."""
import hashlib
import re
from collections import Counter
from datetime import date
from pathlib import Path

from playwright.sync_api import TimeoutError as PlaywrightTimeout

from .application_judgment import SOURCE_LABELS, eligibility_question, eligibility_text, normalize, workday_source
from .ats_consent import (acknowledgement_yes, accept_authorized_acknowledgement,
                         explicit_choice, hispanic_or_latino_question, human_only, personal_choice,
                         privacy_read_acknowledgement, restrictive_agreement_answer)
from .ats_drafting import Answer, DECLINE_OPTIONS, Draft, US, _choice, _country_answer
from .ats_filler import _attr
from .ats_schema import FormField, Option, coverage
from .deck_answers import (confirmed_criteria, draft_answers, eligibility_country, matching_rule, policy_answer,
                           selected_letter_answer, standard, us_work_without_sponsorship, writable_letter)
from .deck_age import age_answer
from .deck_browser import dry_run_attachments
from .deck_profile_answers import education_month, graduation_date, school_name
from .deck_writing import letter_pdf
from .employment_history import previous_employer_answer
from .answer_rules import disclosure
from .profile_facts import profile_facts
from .profile_projection import usable
from .submitted_voice import narrative_category
from .workday_dom import SCAN


PROFILE_IDS = {
    'legalNameSection_firstName': 'first_name', 'legalNameSection_lastName': 'last_name',
    'addressSection_addressLine1': 'street_address', 'addressSection_city': 'city',
    'addressSection_postalCode': 'postal_code', 'addressSection_countryRegion': 'state',
    'country': 'country', 'phone-number': 'phone', 'email': 'email',
    # Live Workday automation ids (formField-<key>).
    'addressLine1': 'street_address', 'city': 'city', 'postalCode': 'postal_code',
    'legalName--firstName': 'first_name', 'legalName--lastName': 'last_name',
}
COUNTY_IDS = {'regionSubdivision1', 'addressSection_regionSubdivision1', 'county'}
US_STATES = dict(item.split(' ', 1) for item in 'AL Alabama|AK Alaska|AZ Arizona|AR Arkansas|CA California|CO Colorado|CT Connecticut|DE Delaware|DC District of Columbia|FL Florida|GA Georgia|HI Hawaii|ID Idaho|IL Illinois|IN Indiana|IA Iowa|KS Kansas|KY Kentucky|LA Louisiana|ME Maine|MD Maryland|MA Massachusetts|MI Michigan|MN Minnesota|MS Mississippi|MO Missouri|MT Montana|NE Nebraska|NV Nevada|NH New Hampshire|NJ New Jersey|NM New Mexico|NY New York|NC North Carolina|ND North Dakota|OH Ohio|OK Oklahoma|OR Oregon|PA Pennsylvania|RI Rhode Island|SC South Carolina|SD South Dakota|TN Tennessee|TX Texas|UT Utah|VT Vermont|VA Virginia|WA Washington|WV West Virginia|WI Wisconsin|WY Wyoming'.split('|'))
OPTIONS = ('[role=option]:visible,[data-automation-id=promptOption]:visible,'
           '[data-automation-id=promptLeafNode]:visible,[data-automation-id=menuItem]:visible')
FIELD_BOX = '[data-automation-id^="formField-"]'


EXTRA_DECLINE = {'undeclared', 'decline to state', 'not declared', 'decline to answer', 'i decline to answer'}


def declines(label):
    """Decline option, ignoring Workday's trailing country qualifier ("... (United States of America)")."""
    text = normalize(re.sub(r'\s*\((?:united states(?: of america)?|usa?|u\.s\.a?\.?)\)\s*$', '', label, flags=re.I)).strip(' .')
    return text in DECLINE_OPTIONS or text in EXTRA_DECLINE


def required_private_eeo(field, profile):
    """Use a private EEO fact only when the question is required and has no decline option."""
    if not field.required or any(declines(o.label) for o in field.options):
        return None
    if not hispanic_or_latino_question(field.label):
        return None
    value = (profile.get('eeo') or {}).get('hispanic_or_latino')
    if not value:
        return None
    picked = _choice(field, value)
    if picked is None:
        return None
    return standard(picked, 'Private EEO answer used because this required question has no decline option.',
                    'profile.eeo.hispanic_or_latino')


def _self_identify_step(step):
    return normalize(step).startswith(('self identify', 'self-identif', 'self identif'))


DISCLOSURE_KEYS = {'formField-gender': 'gender', 'formField-ethnicity': 'ethnicity',
                   'formField-veteranStatus': 'veteran', 'formField-hispanicOrLatino': 'hispanic_or_latino'}


def interview_disclosure(field, rows):
    key = DISCLOSURE_KEYS.get(field.name)
    if not key or not field.required or not field.survey or not field.options:
        return None
    records = [r for r in rows if r['key'] == 'application.eeo.' + key and usable(r)]
    if len(records) != 1 or records[0]['source_kind'] != 'interview' or not isinstance(records[0]['value'], str):
        return None
    options = [o.model_copy(update={'label': re.sub(r'\s*\(United States of America\)$', '', o.label, flags=re.I)})
               for o in field.options]
    if value := disclosure(field.model_copy(update={'options': options}), key, records[0]['value']):
        return standard(value, 'Matched your interview answer.', 'profile.interview.eeo.' + key)
    return None


def disability_answer(field, rows):
    choices = [r for r in rows if r['key'] == 'application.eeo.disability' and usable(r)]
    if len(choices) == 1 and choices[0]['source_kind'] == 'interview' and isinstance(choices[0]['value'], str):
        if value := disclosure(field, 'disability', choices[0]['value']):
            return standard(value, 'Matched your interview answer.', 'profile.interview.eeo.disability')
    return Answer(reason='Choose a disability status or decline to answer.', needs_review=True)


def self_identify_metadata(field, profile, today=None):
    """Name and signature date on the voluntary disability form; never the disability status itself."""
    if field.type in ('text', 'textarea') and normalize(field.label).rstrip('?.: ') == 'name':
        full = ' '.join(filter(None, (profile.get('first_name'), profile.get('last_name'))))
        return standard(full, 'Legal name from profile for the self-identify form.', 'profile.name') if full else None
    today = today or date.today()
    label = normalize(field.label).rstrip('?.: ')
    parts = {'dateSectionMonth-input': str(today.month), 'dateSectionDay-input': str(today.day),
             'dateSectionYear-input': str(today.year)}
    value = parts.get(field.name) or parts.get(field.id) or {
        'month': str(today.month), 'day': str(today.day), 'year': str(today.year),
    }.get(label)
    if value and (field.name.startswith('dateSection') or label in ('month', 'day', 'year')):
        return standard(value, 'Signature date is today.', 'today')
    return None


def workday_profile(profile, form, job, store, scope):
    return dict(profile, _employer=job.get('company') or '', _posting_country=eligibility_country(form, job),
                _work_status=confirmed_criteria(store, scope).get('work_authorization.status'))


def application_fact(field, profile, cfg):
    if field.survey or field.description or field.placeholder or field.alternative_group or human_only(field):
        return None
    label = normalize(field.label).rstrip('?.: ')
    if (field.type in ('text', 'textarea') and profile.get('country') == 'United States'
            and label == 'which us state do you live in? please answer "n/a" if not applicable'):
        state = profile.get('state') or ''
        name = US_STATES.get(state.upper(), state)
        if name in US_STATES.values():
            return standard(name, 'Residence from profile state.', 'profile.state')
    if (field.type != 'single_select' or field.raw_type != 'prompt'
            or sorted(normalize(o.label) for o in field.options) != ['no', 'yes']):
        return None
    if label == 'are you at least 18 years of age; or if under age 18, can you provide work permits':
        # An adult satisfies the first condition. A minor's permit is a separate fact.
        if not cfg.date_of_birth and (profile.get('answer_preferences') or {}).get('over_18') is True:
            return standard(_choice(field, 'Yes'), 'You confirmed you are over 18.', 'profile.age_eligibility')
        age = age_answer(field.model_copy(update={'label': 'Are you at least 18 years of age?'}),
                         cfg.date_of_birth)
        if age and age.value and age.value == _choice(field, 'Yes'):
            return age
    if (profile.get('_posting_country') == 'United States' and profile.get('_work_status') == 'us_citizen'
            and us_work_without_sponsorship(profile)
            and re.fullmatch(r'will you now or in the future require sponsorship to obtain a us work authorization '
                             r'for employment with [\w &.-]+\? this includes student visas and visa extensions', label)):
        return standard(_choice(field, 'No'), 'US citizen with confirmed work authorization and no need for sponsorship.',
                        'profile.visa_sponsorship')
    return None


def workday_eligibility(field, profile):
    if field.survey or field.type != 'single_select' or field.raw_type != 'prompt' or field.description or field.placeholder:
        return None
    label = normalize(field.label).rstrip('?')
    binary = sorted(normalize(o.label) for o in field.options) == ['no', 'yes']
    if binary:
        if re.fullmatch(rf'do you currently have a legal right to work in the {US}', label):
            if fact := _country_answer(profile, 'work_authorization', 'United States'):
                if selected := _choice(field, fact[1]):
                    return standard(selected, 'Matched your current US work authorization.', fact[0])
        if (profile.get('_posting_country') == 'United States' and profile.get('_work_status') == 'us_citizen'
                and us_work_without_sponsorship(profile)):
            prompt = label.rstrip('\u200b? ')
            if re.fullmatch(
                    r'are you (?:(?:legally )?authorized to work in the country (?:in which (?:you are applying|'
                    r'the position is located)|or location to which you are applying)|authorized to be lawfully '
                    r'employed in the u\.s\.|currently legally authorized to work for [\w &.-]+ on a full-time basis '
                    r'for an indefinite period of time in the country where this role is based)', prompt):
                return standard(_choice(field, 'Yes'), 'Confirmed US work authorization for this US posting.',
                                'profile.interview.work_authorization.status')
            if re.fullmatch(
                    r'(?:do|will) you now,? or in the future,? require (?:'
                    r'sponsorship to work where this job is located \(e\.g\. h-1b, etc\.\)|'
                    r'sponsorship to legally work in the country where this role is located|'
                    r'visa sponsorship to work in the country or location to which you are applying|'
                    r'employment sponsorship \(e\.g\. visa, work permit\) in the country in which the position is located)',
                    prompt):
                return standard(_choice(field, 'No'), 'Confirmed US citizenship and sponsorship facts for this US posting.',
                                'profile.interview.work_authorization.status')
        if (profile.get('has_restrictive_agreement') is False
                and label == 'are you subject to any employment agreements that contain a non-compete or other '
                             'restrictions with your current or most recent employer? if yes, you may be asked '
                             'to provide a copy of this agreement.' and (selected := _choice(field, 'No'))):
            return standard(selected, 'No restrictive agreement on your profile.', 'profile.has_restrictive_agreement')
    if (profile.get('_posting_country') != 'United States' or profile.get('_work_status') != 'us_citizen'
            or not us_work_without_sponsorship(profile)):
        return None
    if binary and label == ('are you legally permitted to work in the country where this job is located '
                            'without company sponsorship'):
        choice = 'Yes'
    elif binary and (re.fullmatch(
            r'will you now,? or in the future,? require (?:work|employer) visa sponsorship'
            r'(?: \(e\.g\.,? h-1b(?:, tn, o-1, etc)?\))?', label) or label == (
            'do you now, or will you in the future, need sponsorship from an employer in order to obtain, '
            'extend or renew your authorization to work in the united states? e.g., h-1b, f-1 opt stem extension, '
            'etc. disclaimer: any untruthful information with respect to your present or future need for visa '
            'sponsorship will be grounds for termination.')):
        choice = 'No'
    elif re.fullmatch(r'are you legally authorized to work in the country in which this position is located'
                    r'(?:\?\s*note: you may be required to provide evidence of your right to work prior to or upon '
                    r'starting employment\. this may include but is not limited to a passport, national identity '
                    r'document, visa, work permit, or residency document depending on the country\.)?', label):
        choice = 'Yes, I am authorized to work in this country without any restrictions'
    elif label == ('will you now or in the future require the company to sponsor or support a visa, '
                   'work permit, or other work authorization'):
        choice = 'No, I do not require sponsorship or work authorization support'
    elif sorted(normalize(o.label) for o in field.options) == ['no', 'yes']:
        if label == 'are you legally authorized to work in the country in which you are applying':
            choice = 'Yes'
        elif re.fullmatch(r'(?:do|will) you now,? or (?:will you )?in the future,? '
                          r'(?:require sponsorship for a work visa|need sponsorship to work in the country '
                          r'in which you are applying)', label):
            choice = 'No'
        else:
            return None
    else:
        return None
    if selected := _choice(field, choice):
        return standard(selected, 'Matched your US citizenship, authorization and sponsorship answers for a US job.',
                        'profile.interview.work_authorization.status')


def field_answer(f, answer, step, profile, cfg, facts, *, authorized=True):
    key = f.name.removeprefix('formField-')
    disclosure = normalize(step) == 'voluntary disclosures'
    # An answer the candidate just gave on this card may fill an acknowledgement.
    if answer.source == 'job_answer' and answer.value:
        return answer
    if answer.source in ('answer memory', 'requirement proposal', 'saved_answer', 'profile.response') and answer.value:
        return answer
    if not answer.value and normalize(step).startswith('application question'):
        if eligibility := application_fact(f, profile, cfg) or workday_eligibility(f, profile):
            return eligibility
    # Some optional screening notices explicitly disclaim an effect on eligibility.
    screening = re.sub('will not impact your eligibility', '', f.label, flags=re.I)
    if eligibility_question(f) and not (
            'hiredscore' in normalize(f.label) and not eligibility_question(f.model_copy(update={'label': screening}))):
        return answer
    if not answer.value and f.raw_type == 'prompt' and f.required:
        label = normalize(f.label).rstrip('?.: ')
        preferences = profile.get('answer_preferences') or {}
        options = [normalize(o.label) for o in f.options]
        if (normalize(step) == 'my information' and label == 'phone device type' and profile.get('phone')
                and preferences.get('draft_unverified') and options.count('mobile') == 1):
            return Answer(value=f.options[options.index('mobile')].value, source='phone type proposal', needs_review=True,
                          reason='Assumed the contact number is a mobile phone. Check the device type.')
        if normalize(step).startswith('application question'):
            if (label == 'do you have prior work experience' and primary_experience(facts)
                    and sorted(options) == ['no', 'yes']):
                return standard(f.options[options.index('yes')].value, 'Work history includes a dated role.',
                                'profile.experience')
            consent = 'yes, i consent to the use of ai on this job application'
            decline = 'no, i do not consent to the use of ai on this job application'
            if ('your participation is entirely voluntary' in label and 'ai' in label
                    and preferences.get('agree_acknowledgements') and preferences.get('draft_unverified')
                    and sorted(options) == [decline, consent]):
                return Answer(value=f.options[options.index(consent)].value, source='screening preference proposal',
                              reason='Check whether to allow AI screening on this application.', needs_review=True)
            participate = 'i would like to participate'
            if ('hiredscore' in label and 'optional' in label and 'opt out' in label
                    and preferences.get('agree_acknowledgements') and preferences.get('draft_unverified')
                    and sorted(options) == ['i would like to opt out', participate]):
                return Answer(value=f.options[options.index(participate)].value, source='screening preference proposal',
                              needs_review=True, reason='Check this optional AI screening choice. '
                              'Participation is inferred from your consent preference.')
    if normalize(step).startswith('application question') and f.name.startswith('dateSection'):
        question, _, part = normalize(f.label).partition(' · ')
        if (question.rstrip('?.: ') in ('when are you available to start work', 'what is your desired start date')
                and part in ('month', 'day', 'year') and f.name == f'dateSection{part.title()}-input'):
            try:
                start = date.fromisoformat(profile.get('start_date') or '')
            except (ValueError, TypeError):
                return Answer()
            return standard(str(getattr(start, part)), 'Start date from profile.', 'profile.start_date')
    if policy := policy_answer(f, cfg):
        return policy
    if (key == 'candidateIsPreviousWorker' and normalize(step) == 'my information'
            and not answer.value and not f.description and (profile.get('answer_preferences') or {}).get('draft_unverified')):
        # The radio asks about prior work. Manager and property details are conditional follow-ups.
        question, _, details = f.label.partition('?')
        if re.fullmatch(r"if so, please provide your last manager['’]s name"
                        r"(?:, your former work email address,)? and if applicable what property(?:/project)? "
                        r"you worked at\.", normalize(details)):
            prior_field = f.model_copy(update={'label': question + '?'})
            if history := previous_employer_answer(prior_field, profile.get('_employer', ''), profile, cfg, facts):
                return history.model_copy(update={'needs_review': True})
    if prior := previous_employer_answer(f, profile.get('_employer', ''), profile, cfg, facts):
        if (prior.value is None and answer.source == 'standard answer' and not answer.needs_review
                and f.type == 'single_select' and answer.value):
            question = normalize(f.label).rstrip('?.: ')
            rule = matching_rule(question, cfg.standard_answers[:cfg._private_rule_count or 0])
            if rule and not rule.flag and any(re.fullmatch(p, question, re.I) for p in rule.match):
                reply = normalize(rule.answer or '')
                if reply in ('yes', 'no') and any(o.value == answer.value and normalize(o.label) == reply for o in f.options):
                    return answer
        return prior
    if f.type == 'boolean' and f.required and (
            (disclosure and any(normalize(f.label) == normalize(label)
                                for label in cfg.workday_disclosure_consents))
            or (privacy_read_acknowledgement(f)
                and any(normalize(label) == 'always' for label in cfg.workday_disclosure_consents))):
        return standard('Yes', 'Privacy policy / read acknowledgement (profile consent).', 'profile consent')
    # Accept on the apply card authorizes these acknowledgements for this job only.
    if authorized and (kind := accept_authorized_acknowledgement(f)):
        if value := acknowledgement_yes(f):
            reason = {
                'certification': 'Application certification authorized by Accepting this card.',
                'data_processing': 'Data-processing / terms consent authorized by Accepting this card.',
                'privacy': 'Privacy policy acknowledgement authorized by Accepting this card.',
            }[kind]
            return standard(value, reason, 'accept authorization')
    agreement = restrictive_agreement_answer(f.label, profile.get('has_restrictive_agreement'),
                                             profile.get('_employer') or '')
    if agreement is not None:
        return standard(agreement, 'Restrictive-agreement status from profile.',
                        'profile.has_restrictive_agreement')
    if human_only(f):
        return Answer(reason='Personal acknowledgement required.')
    if _self_identify_step(step) and (meta := self_identify_metadata(f, profile)):
        return meta
    if f.survey:
        choices = [o.value for o in f.options if declines(o.label)]
        if len(choices) == 1:
            return standard(choices[0], 'Decline self-identification.', 'profile.eeo_policy')
        if f.type == 'boolean' and normalize(f.label) in DECLINE_OPTIONS:
            return standard('Yes', 'Decline self-identification.', 'profile.eeo_policy')
        if answer := required_private_eeo(f, profile):
            return answer
        return Answer()
    label = normalize(f.label).rstrip('?.: ')
    yes_no = {normalize(o.label): o.value for o in f.options} if f.options else {'yes': 'Yes', 'no': 'No'}
    state = profile.get('state') or ''
    if (m := re.fullmatch(r'are you (?:currently )?(?:a )?resident of (?:the state of )?(.+)', label)) and state \
            and {'yes', 'no'} <= set(yes_no):
        places = {normalize(x).strip() for x in re.split(r',|\bor\b', m[1]) if x.strip()}
        home = {normalize(state), normalize(US_STATES.get(state.upper(), state))}
        if places and all(re.fullmatch(r'[a-z .]+', p) for p in places):
            return standard(yes_no['yes' if places & home else 'no'], 'Residence from profile state.', 'profile.state')
    if ('start_date_offset_days' in cfg.model_fields_set and f.type in ('text', 'textarea')
            and re.search(r'notice|transition time', label)):
        days = cfg.start_date_offset_days
        text = f'{days // 7} weeks' if days % 7 == 0 and days >= 7 else f'{days} days'
        return standard(text, 'Notice period from start-date offset.', 'profile.start_date_offset_days')
    if normalize(step) == 'my information':
        location = profile.get('location')
        state = profile.get('state') or (location.get('state') if isinstance(location, dict) else '') or ''
        if key in ('countryRegion', 'addressSection_countryRegion') and state:
            name = US_STATES.get(state.upper(), state)
            return standard(_choice(f, name) or name, 'State from profile location.', 'profile.location.state')
        if (key in COUNTY_IDS or normalize(f.label) == 'county') and cfg.county:
            return standard(_choice(f, cfg.county) or cfg.county, 'County from profile.', 'profile.county')
    if normalize(step) == 'my experience' and (
            not answer.value or key == 'location' and answer.source == 'profile.location'):
        value, evidence = experience_value(key, f, facts)
        if key == 'location' and not value and f.type in ('text', 'textarea'):
            if f.required and profile.get('country') and primary_experience(facts):
                return Answer(value=profile['country'], source='profile.country', needs_review=True,
                              reason='This role has no recorded location. Check the country inferred from your current address.')
            return Answer(reason='This role has no recorded location.')
        if value and ((picked := _choice(f, value)) or f.raw_type == 'prompt'):
            if key == 'roleDescription':
                return Answer(value=value, source='profile fact', evidence=evidence,
                              reason='Review this résumé excerpt for the selected role.', needs_review=True)
            if key in ('school', 'schoolName') and f.options and not picked:
                labels = [o.label for o in f.options]
                campus = closest_option(value, labels)
                if campus is None or not acceptable_prompt_prefill(value, labels[campus]):
                    return Answer(reason='No unique matching school or main campus.')
                return Answer(value=labels[campus], source='profile fact', evidence=evidence, needs_review=True,
                              reason='Check the main campus inferred from the school name.')
            if any(row['key'].endswith('.dates') for row in evidence):
                return Answer(value=picked, source='profile fact', evidence=evidence, needs_review=True,
                              reason='Check degree completion inferred from the graduation date.')
            return Answer(value=picked or value, source='profile fact', evidence=evidence,
                          reason='Matched the imported work or education record.', needs_review=False)
    if answer.value is not None or answer.source == 'standard answer':
        return answer
    if normalize(step) == 'my information' and key in PROFILE_IDS:
        value = profile.get(PROFILE_IDS[key])
        if value:
            return standard(_choice(f, value), 'Workday profile field.', 'profile.' + PROFILE_IDS[key])
    return answer


MONTHS = {m: i for i, m in enumerate(('jan','feb','mar','apr','may','jun','jul','aug','sep','oct','nov','dec'), 1)}


def _month_year(text):
    match = re.search(r'([A-Za-z]{3})[a-z]*\.?\s+(\d{4})', text or '')
    return (MONTHS.get(match[1].lower()), int(match[2])) if match and match[1].lower() in MONTHS else (None, None)


def _records(facts, kind):
    groups = {}
    for r in facts:
        parts = r['key'].split('.')
        if parts[0] == kind and len(parts) >= 3 and isinstance(r['value'], str):
            groups.setdefault(parts[1], {}).setdefault(parts[2], r)
    return groups


def primary_experience(facts):
    """Workday asks for at least one role; use the longest-held one with complete dates."""
    best = None
    for group, rec in _records(facts, 'experience').items():
        start, end = (_month_year(rec.get(k, {}).get('value')) for k in ('start', 'end'))
        if not (rec.get('title') and rec.get('company') and start[0] and end[0]):
            continue
        months = (end[1] - start[1]) * 12 + end[0] - start[0]
        if best is None or months > best[0]:
            best = (months, rec, start, end)
    return best


def experience_value(key, f, facts):
    label = normalize(f.label)
    best = primary_experience(facts)
    if best:
        _, rec, start, end = best
        work = {'jobTitle': 'title', 'companyName': 'company', 'location': 'location', 'roleDescription': 'bullet'}
        if key in work and (fact := rec.get(work[key])):
            return fact['value'], [fact]
        if key == 'currentlyWorkHere':
            return 'No', [rec['end']]
        dates = {'dateSectionMonth-input': (start[0], rec['start']), 'dateSectionYear-input': (start[1], rec['start']),
                 'dateSectionMonth-input-2': (end[0], rec['end']), 'dateSectionYear-input-2': (end[1], rec['end'])}
        if f.id in dates:
            number, fact = dates[f.id]
            return str(number), [fact]
    schools = list(_records(facts, 'education').values())
    if schools:
        school = schools[0]
        degree = (school.get('degree') or {}).get('value', '')
        if (key in ('school', 'schoolName') or label in ('school or university', 'school')) and school.get('school'):
            return re.sub(r',\s*[A-Z]{1,4}$', '', school_name(school['school']['value'])), [school['school']]
        if key == 'degree' or label == 'degree':
            kind = re.match(r'\s*(bachelor|master|doctor|associate)', degree, re.I)
            name = {'bachelor': "Bachelor's", 'master': "Master's", 'doctor': 'PhD', 'associate': 'Associate'}
            if not kind:
                return None, []
            level = kind[1].lower()
            if not f.options or _choice(f, name[level]):
                return name[level], [school['degree']]
            matches = [o.label for o in f.options if re.fullmatch(
                rf"{level}(?:['’]?s)?(?: degree)?", normalize(o.label))]
            if len(matches) == 1:
                return matches[0], [school['degree']]
            # A degree level alone cannot distinguish a BA from a BS.
            programs = {'bachelor of arts': ('ba',), 'bachelor of science': ('bs', 'bsc'),
                        'bachelor of business administration': ('bba',), 'master of arts': ('ma',),
                        'master of science': ('ms', 'msc'), 'master of business administration': ('mba',)}
            program = normalize(degree).split(' in ', 1)[0]
            if codes := programs.get(program):
                matches = []
                for option in f.options:
                    text = normalize(option.label).replace('.', '')
                    group = re.fullmatch(rf"{level}(?:['’]?s)? (?:degree )?\(([a-z]+(?:, [a-z]+)*)\)", text)
                    if text in codes or group and set(group[1].split(', ')).intersection(codes):
                        matches.append(option.label)
                if len(matches) == 1:
                    return matches[0], [school['degree']]
            dates = school.get('dates')
            graduation = education_month(graduation_date(dates['value'])) if dates else None
            if graduation:
                status = 'completed' if graduation < date.today().replace(day=1) else 'in progress(?: or not completed)?'
                matches = [o.label for o in f.options if re.fullmatch(
                    rf"{level}(?:['’]?s)?(?: degree)?\s*[-–—]\s*{status}", normalize(o.label))]
                if len(matches) == 1:
                    return matches[0], [school['degree'], dates]
            return None, []
        if key == 'fieldOfStudy' or label == 'field of study':
            major = re.search(r'\bin\s+([^,;(]+)', degree)
            return (major[1].strip(), [school['degree']]) if major else (None, [])
    return None, []


POPUP = '[data-behavior-click-outside-close]:visible'


def close_popups(page):
    """Close Workday prompt popovers left open; they intercept clicks on the next control."""
    # Select dropdown menus (State, Phone Device Type) stay open the same way.
    popups = page.locator(POPUP + ',[data-automation-id=menuItem]:visible')
    for _ in range(3):
        if not popups.count():
            return
        page.keyboard.press('Escape')
        page.wait_for_timeout(200)
    if popups.count():
        # Click outside closes "click-outside" popovers; the step heading is inert.
        heading = page.locator('h2:visible,h3:visible').first
        if heading.count():
            heading.click(position={'x': 2, 'y': 2})
            page.wait_for_timeout(200)


def acceptable_prompt_prefill(hint, current):
    """Keep a prefilled prompt only when it is the requested value or its unique
    main-campus form. A longer branch-campus label is not an acceptable match."""
    if not current or current == 'Select One':
        return False
    if not hint:
        return True
    want, have = normalize(hint), normalize(current)
    if want == have or have in want:
        return True
    return want in have and 'main campus' in have


def closest_option(value, labels):
    """Index of the single option equal to, or else uniquely containing, the wanted value
    ("Job Board" -> "Online Job Board"). None when absent or ambiguous."""
    if not value:
        return None
    if labels.count(value) == 1:
        return labels.index(value)
    want = normalize(value)
    exact = [i for i, l in enumerate(labels) if normalize(l) == want]
    if len(exact) == 1:
        return exact[0]
    words = set(re.findall(r'[a-z0-9]+', want))
    contains = [i for i, l in enumerate(labels) if want in normalize(l)
                or words and words <= set(re.findall(r'[a-z0-9]+', normalize(l)))]
    if len(contains) > 1:
        # Several campuses of one school: only auto-pick the unique main campus.
        # Do not fall back to the shortest branch-campus label.
        main = [i for i in contains if 'main campus' in normalize(labels[i])]
        return main[0] if len(main) == 1 else None
    return contains[0] if contains else None


def open_prompt(page, target):
    """Click a prompt open; a menu left open by another field can cover it, so close it and retry,
    then fall back to focusing the input (typing a search works without the click)."""
    for attempt in range(2):
        close_popups(page)
        try:
            target.click(timeout=4000)
            return
        except PlaywrightTimeout:
            page.wait_for_timeout(300)
    target.focus()


BOARD_NAMES = ('linkedin', 'indeed', 'glassdoor', 'career builder', 'careerbuilder', 'monster', 'simply hired',
               'built in', 'careerbuilder.com', 'dice.com', 'other job board')
BOARD_GROUPS = ('job board', 'job boards', 'job sites', 'internet', 'website', 'websites',
                'online advertisement/ job posting')


def choose_prompt(page, control, field, answer_for, fallbacks=(), *, draft_board=False):
    box = control.locator('input:visible').first
    target = box if box.count() else control.first
    # Some prompts only load matches after typing. Obtain the candidate's search term
    # using the same policies, then resolve it again against the actually offered choices.
    hint = answer_for(field.model_copy(update={'type':'text'})).value
    # An empty skill search has no choices to inspect. Opening it can cover the upload control.
    if not field.required and field.name == 'formField-skills' and not hint:
        return Answer(reason='No skill search term was provided.')
    # Keep a prefilled choice (e.g. Country, phone code) unless policy asks for a different value.
    current = observed(control.first, field)
    strict = (normalize(field.section).startswith('application question') or eligibility_question(field)
              or eligibility_text(current or ''))
    if field.survey and field.required and field.name in DISCLOSURE_KEYS:
        strict = True
    if not strict and (acceptable_prompt_prefill(hint, current) or current and any(
            normalize(current) == normalize(fallback) for fallback in fallbacks)):
        return Answer(value=current, source='prefilled', reason='Workday prefilled this choice.', needs_review=False)
    open_prompt(page, target)
    draft_board = draft_board and not strict and not fallbacks and workday_source(field)
    searchable = not strict and not draft_board and bool(hint) and not fallbacks and target.evaluate("e=>e.tagName === 'INPUT' && !e.readOnly")
    if searchable:
        target.fill(hint)
        target.press('Enter')  # Workday prompt searches run on Enter
    # Options can live under this field or in a page-level popover. Other
    # fields also use option roles for their already-selected values.
    field_marker = _attr('data-career-field', field.id)
    owner = f'{FIELD_BOX}:is({field_marker}, :has({field_marker}))'
    option = f':is({OPTIONS}):not([data-automation-id=selectedItem] *)'
    options = page.locator(f'{option}:not({FIELD_BOX} *), {owner} {option}')

    def offered_now(timeout=5000):
        try:
            options.first.wait_for(timeout=timeout)
        except PlaywrightTimeout:
            pass
        # Count nested wrappers only once. Equal labels on sibling controls are ambiguous.
        found = options.evaluate_all("""els=>els.map((e,i)=>[i,e.innerText.trim(),
            !!e.closest('[data-automation-id=selectedItem]') || els.some(p=>p!==e && p.contains(e))])
            .filter(x=>!x[2] && x[1])""")
        return [x for x in found if not re.fullmatch(r'select one|no items\.?|no results(?: found)?\.?', x[1], re.I)]

    offered = offered_now()
    words = (hint or '').split() if searchable else []
    if len(words) < 3:
        words = []  # short hints (e.g. 'Job Board') are category names, never shortened
    def can_pick(rows):
        labels = [label for _, label, _ in rows]
        if not rows:
            return False
        if not hint:
            return True
        pick = closest_option(hint, labels)
        return pick is not None and acceptable_prompt_prefill(hint, labels[pick])
    if words and not can_pick(offered):
        # Directory searches (schools) can miss a full name ("X University" vs "X University-Main Campus");
        # retry with the first two words when the first list is empty or has no acceptable campus.
        # A single word is too broad (a paged list of unrelated schools).
        target.fill(' '.join(words[:2]))
        target.press('Enter')
        offered = offered_now(10000)
    if words and not can_pick(offered):
        target.fill(' '.join(words[:2]) + ' Main Campus')
        target.press('Enter')
        offered = offered_now(10000)
    if searchable and not offered:
        # The search matched nothing (e.g. "Job Board" in a categorised list); browse the full list instead.
        target.fill('')
        page.wait_for_timeout(500)
        offered = offered_now()
    if not offered:
        # A slow list may render just after the wait; read it again before reopening.
        page.wait_for_timeout(1500)
        offered = offered_now(2000)
    if not offered:
        # Lazily loaded lists sometimes miss the first open; reopen once.
        open_prompt(page, target)
        offered = offered_now()
    labels = [label for _, label, _ in offered]
    field.options = [Option(value=s, label=s) for s in labels]
    answer = answer_for(field)
    def eligibility_option(name):
        # Source menus include sponsored ads and professional associations.
        if (fallbacks or draft_board) and normalize(name) in SOURCE_LABELS:
            return False
        return eligibility_text(name)

    category = answer.source == 'standard answer' and normalize(answer.value or '') in (
        'other job board', 'job board', 'job sites', 'internet')
    if (category or answer.source == 'source proposal') and fallbacks and not (strict or any(map(eligibility_option, labels))):
        for preferred in fallbacks:
            matches = [i for i, label in enumerate(labels) if normalize(label) == normalize(preferred)]
            if len(matches) == 1:
                index = matches[0]
                options.nth(offered[index][0]).click()
                return standard(labels[index], 'Matched a configured job board.', 'profile.source_fallbacks')
    # Discover a real board before presenting the choice. Replay a saved leaf via the same parent.
    parent = None
    if draft_board and not any(map(eligibility_option, labels)):
        groups = [i for i, label in enumerate(labels) if normalize(label) in BOARD_GROUPS]
        boards = [i for i in groups if normalize(labels[i]) in ('job board', 'job boards')]
        groups = boards or groups
        wanted = normalize(answer.value or '')
        if not wanted or wanted in BOARD_GROUPS:
            names = [normalize(label) for label in labels]
            for board in BOARD_NAMES:
                if names.count(board) == 1:
                    close_popups(page)
                    return Answer(value=labels[names.index(board)], source='source proposal', needs_review=True,
                                  reason='Suggested a listed job board. Check how you found this posting.')
        if len(groups) == 1 and (not wanted or wanted in BOARD_GROUPS or
                                 (wanted in BOARD_NAMES and wanted not in map(normalize, labels))):
            parent = groups[0]
    if parent is None and answer.value and answer.needs_review:
        close_popups(page)
        if searchable:
            target.fill('')
        return answer
    strict = strict or eligibility_question(field)
    if strict and labels.count(answer.value) != 1:
        close_popups(page)
        if eligibility_question(field):
            return Answer(reason='No saved eligibility fact matches these options. Choose the answer that applies.',
                          needs_review=True)
        return Answer(reason='Choose an exact match from the employer’s options.')
    pick = closest_option(answer.value, labels) if isinstance(answer.value, str) else None
    if pick is not None and answer.value and not acceptable_prompt_prefill(answer.value, labels[pick]):
        pick = None
    if parent is not None:
        pick = parent
    if pick is not None:
        chosen = labels[pick]
        options.nth(offered[pick][0]).click()
        page.wait_for_timeout(600)
        # Categorised prompts open a second level after a category click; take the matching child if unique.
        def nested_now(timeout=2500):
            if not (page.locator(POPUP).count() or page.locator(OPTIONS).count()):
                return []
            return [x for x in offered_now(timeout) if x[1] not in labels]
        nested = nested_now()
        if not nested and (fallbacks or parent is not None):
            page.wait_for_timeout(1500)
            nested = nested_now(5000)
        if nested:
            for _ in range(20):
                names = [x[1] for x in nested]
                child = None
                if strict or any(map(eligibility_option, names)):
                    break
                if parent is not None:
                    break
                for preferred in (answer.value, *fallbacks):
                    child = closest_option(preferred, names)
                    if child is not None:
                        break
                if child is not None or not fallbacks or not nested:
                    break
                # Workday renders long source lists one viewport at a time.
                moved = options.nth(nested[0][0]).evaluate("""el => {
                    for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
                        if (!/^(auto|scroll)$/.test(getComputedStyle(p).overflowY) ||
                            p.scrollHeight <= p.clientHeight) continue;
                        const before = p.scrollTop;
                        p.scrollTop += Math.ceil(p.clientHeight * 0.85);
                        return p.scrollTop > before;
                    }
                    return false;
                }""")
                if not moved:
                    break
                page.wait_for_timeout(250)
                nested = nested_now()
            if parent is not None and not strict and not any(map(eligibility_option, names)):
                field.options = [Option(value=name, label=name) for name in names]
                if wanted in BOARD_NAMES and not answer.needs_review and names.count(answer.value) == 1:
                    child = names.index(answer.value)
                elif not wanted or wanted in BOARD_GROUPS:
                    boards = [normalize(name) for name in names]
                    for board in BOARD_NAMES:
                        if boards.count(board) == 1:
                            close_popups(page)
                            return Answer(value=names[boards.index(board)], source='source proposal', needs_review=True,
                                          reason='Suggested a listed job board. Check how you found this posting.')
            if child is None:
                close_popups(page)
                field.options = [Option(value=x[1], label=x[1]) for x in nested]
                return Answer(reason=f'Pick a "{chosen}" sub-option.', needs_review=True)
            options.nth(nested[child][0]).click()
            chosen = nested[child][1]
        elif fallbacks or parent is not None:
            # A category such as "Job Board" is not a valid leaf; don't report it as filled.
            close_popups(page)
            return Answer(reason=f'Pick a "{chosen}" sub-option.', needs_review=True)
        if chosen != answer.value:
            answer = answer.model_copy(update={'value': chosen})
    else:
        close_popups(page)
        if searchable:
            target.fill('')
    return answer


def observed(control, f):
    if not control.count():
        return None
    if f.raw_type == 'radio':
        selected = [str(index) for index, item in enumerate(control.all()) if item.is_checked()]
        return selected[0] if len(selected) == 1 else None
    if f.raw_type == 'checkbox':
        return 'Yes' if control.is_checked() else 'No'
    if f.raw_type == 'file':
        return control.evaluate("""e => e.matches('[data-automation-id=file-upload-item-name]')
            && e.getClientRects().length ? e.textContent.trim() : null""")
    if f.raw_type == 'prompt':
        value = control.evaluate("""e=>{
            const box=e.closest('[data-automation-id^="formField-"]') || e;
            const labels=box.querySelectorAll('[data-automation-id=selectedItem]');
            return [...labels].map(n=>(n.querySelector('[data-automation-id=promptOption]')||n).textContent.trim()).join(', ')
              || box.querySelector('[data-automation-id=promptSelectionLabel]')?.textContent.trim()
              || (e.tagName==='BUTTON'?e.innerText.trim():'');
        }""")
        return None if value == 'Select One' else value
    if f.type == 'multi_select':
        return control.evaluate('e=>Array.from(e.selectedOptions,o=>o.value)')
    if f.type != 'unsupported' or f.name.startswith('dateSection'):
        value = control.first.input_value()
        return (value.lstrip('0') if f.name.startswith('dateSection') else value) or None
    return None


def verify_attachment_names(page, approved):
    visible = page.locator('[data-automation-id=file-upload-item-name]:visible').all_text_contents()
    if Counter(name.strip() for name in visible) - Counter(approved):
        raise ValueError('Workday shows an additional saved attachment. Review its file on the employer form.')


def upload_filename(path, digest):
    # Workday can retain an earlier attachment with the same basename after a failed replacement.
    return f'{path.stem[:100]}-{digest[:16]}{path.suffix}'


def complete_date_text(fields, answers):
    """Build MM/DD/YYYY when month, day, and year parts all have values.
    Month+year only (Workday experience dates) is left to the per-spin writer."""
    values = {}
    parts = [f for f in fields if f.name.startswith('dateSection') or (f.id or '').startswith('dateSection')]
    for f in parts:
        answer = answers.get(f.id)
        if not answer or not answer.value:
            continue
        key = f.name or f.id
        if 'Month' in key:
            values['month'] = int(answer.value)
        elif 'Day' in key:
            values['day'] = int(answer.value)
        elif 'Year' in key:
            values['year'] = int(answer.value)
    if {'month', 'day', 'year'} <= values.keys():
        return f"{values['month']:02d}/{values['day']:02d}/{values['year']:04d}", parts
    return None, parts


def write_complete_date(page, text):
    """Type a full date into the visible MM/DD/YYYY box so spin parts cannot shift digits."""
    box = page.locator(
        '[data-automation-id=formField-dateSignedOn] input:visible, input[placeholder="MM/DD/YYYY"]:visible'
    ).first
    if not box.count():
        return False
    # The disability form is long; a normal click can time out "outside of the viewport".
    box.evaluate("e=>e.scrollIntoView({block:'center',inline:'nearest'})")
    box.focus()
    box.press('Control+A')
    box.press('Backspace')
    box.press_sequentially(text)
    box.press('Tab')
    return True



def write_control(control, field, answer, paths, hashes, *, originals):
    value = answer.value
    if not value or control.first.is_disabled() or control.first.get_attribute('readonly') is not None:
        return
    if field.file_upload and value in paths:
        path = paths[value]
        content = path.read_bytes()
        if hashlib.sha256(content).hexdigest() != hashes.get(value):
            raise ValueError('Workday attachment changed since preparation.')
        filename = upload_filename(path, hashes[value]) if originals else path.name
        slot = control.page.locator(_attr('data-career-upload-slot', field.id))
        receipt = slot.locator('[data-automation-id=file-upload-item-name]').filter(
            has_text=re.compile(r'^\s*' + re.escape(filename) + r'\s*$'))
        if receipt.count():
            raise ValueError('Workday cannot confirm a new upload over an existing attachment.')
        control.set_input_files({'name': filename, 'mimeType': 'application/pdf', 'buffer': content})
        try:
            receipt.wait_for(state='visible', timeout=20000)
        except PlaywrightTimeout as exc:
            raise ValueError('Workday did not confirm the attachment.') from exc
    elif field.raw_type == 'radio':
        control.nth(int(value)).check()
        if _self_identify_step(field.section) and field.name == 'formField-disabilityStatus':
            # Workday can restore the previous checkbox state after the first render.
            control.page.wait_for_timeout(900)
    elif field.type == 'boolean':
        control.set_checked(value == 'Yes')
    elif field.raw_type == 'select':
        values = value if isinstance(value, list) else [value]
        if any(sum(o.value == v for o in field.options) != 1 for v in values):
            raise ValueError('Workday selection does not identify exactly one option.')
        control.select_option(value=value)
    elif field.name.startswith('dateSection'):
        # Workday date parts are spin inputs that only accept typed digits.
        # Clear first so leftover digits do not shift a later day or year (e.g. 2026 -> 2006).
        box = control.first
        box.focus()  # spin inputs sit under a display overlay, so clicking them fails
        box.press('Control+A')
        box.press('Backspace')
        year = 'Year' in field.name or 'year' in field.id or 'Year' in field.id
        box.press_sequentially(value.zfill(4 if year else 2))
        box.press('Tab')
    elif field.type not in ('unsupported','file'):
        if _self_identify_step(field.section) and field.name == 'formField-name' and field.type == 'text':
            control.focus()
            control.press('Control+A')
            control.press_sequentially(value)
            control.press('Tab')
            # The signature blur autosaves the entire CC-305. Let that save settle
            # before checking an option or the older response can undo the choice.
            control.page.wait_for_timeout(1800)
            return
        control.fill(value)
        control.blur()


def workday_contract_draft(field, job, profile, cfg):
    """When a form offers several pay periods, give the unit with the figure."""
    from .deck_answers import salary_answer

    if (field.type != 'textarea' or not field.required or field.description or field.placeholder
            or not (profile.get('answer_preferences') or {}).get('draft_unverified')):
        return None
    label = normalize(field.label).rstrip('?')
    if label == ('are you open to a short-term contract role? if yes, '
                 'what duration of contract are you comfortable with'):
        durations = set(re.findall(r'\b([1-9]\d?)[ -]month[ -]contract\b', normalize(job.get('title') or '')))
        if len(durations) == 1:
            return Answer(value=f"Yes, I'm open to the {durations.pop()}-month term in the posting.",
                          source='review draft', needs_review=True,
                          reason='Check your availability for the advertised contract length.')
    if label == 'what are your salary expectations' and profile['answer_preferences'].get('accept_compensation'):
        annual = salary_answer(field, 'desired annual salary', job, cfg)
        if not annual.value:
            return Answer(value='I’d like to discuss the pay range for this role and how the total package is structured.',
                          source='salary proposal', needs_review=True,
                          reason='Check this draft before sharing your salary expectations. ' + annual.reason)
    if (label == 'what is your desired gross (before tax) annual salary or hourly/monthly rate, '
                 'as applicable in your country' and profile.get('answer_preferences', {}).get('accept_compensation')):
        annual = salary_answer(field, 'desired annual salary', job, cfg)
        if annual.value and annual.value.isdigit() and (unit := re.search(r'\((USD|EUR|GBP|CAD|AUD|NZD)\)$', annual.reason)):
            return Answer(value=f'{unit[1]} {int(annual.value):,} gross per year', source='salary proposal',
                          needs_review=True, reason='Check the annual amount and payment period. ' + annual.reason)
    return None


def fill_step(page, form, step, store, scope, card, profile, cfg, facts, folder, placeholders, *,
              originals, written, letter_path=None, letter_policy=None):
    job = card['job']
    profile = workday_profile(profile, form, job, store, scope)
    seen = {key:row[0] for key,row in written.items()}
    reviewed = {f['id']: f for f in card.get('form', {}).get('fields', [])}
    documents = {k: Path(v).name for k, v in card.get('files', {}).items()}
    if placeholders and card.get('offline'):
        documents.setdefault('resume', 'Dry-run placeholder PDF')
    survey = normalize(step).startswith(('voluntary disclosure', 'self identify', 'self-identif', 'self identif'))
    if (normalize(step).startswith(('application question', 'voluntary disclosure', 'self identify',
                                    'self-identif', 'self identif')) and not page.evaluate(SCAN)):
        # Those steps can show Save and Continue while skeletons still paint.
        try:
            page.wait_for_function("""() => {
                return document.querySelectorAll('[data-automation-id^="formField-"]').length > 0;
            }""", timeout=15000)
        except PlaywrightTimeout:
            pass
    def scan():
        return [FormField(**data, section=step, survey=survey) for data in page.evaluate(SCAN)]

    for attempt in range(6):
        batch = scan()
        if any(f.type == 'unsupported' and not f.name.startswith('dateSection') for f in batch):
            raise ValueError('Workday contains a control whose saved value cannot be verified.')
        current_ids = {f.id for f in batch}
        if attempt and seen == {f.id: f for f in batch}:
            break
        for key in set(written) - current_ids:
            written.pop(key)
            seen.pop(key, None)
        dynamic = form.model_copy(update={'fields':batch})
        answers, _ = draft_answers(store, scope, dynamic, job, profile, documents, cfg, facts, authorized=True)
        paths = {k: Path(v) for k, v in card.get('files', {}).items()} if originals else {}
        hashes = dict(card.get('hashes', {})) if originals else {}
        for field in batch:
            key = step + '/' + field.id
            prior = reviewed.get(key)
            if prior:
                if any(prior[k] != getattr(field, k) for k in ('label', 'type', 'raw_type')) or (
                        field.raw_type != 'prompt' and prior['options'] != [o.model_dump() for o in field.options]):
                    raise ValueError('Workday questions changed since review.')
            saved = card.get('answers', {}).get(key)
            if letter_policy and writable_letter(field) and not saved:
                answers[field.id] = selected_letter_answer(letter_policy, field, card['letter'])
                continue
            if not saved and (retained := card.get('workday_saved', {}).get(key)):
                previous = FormField.model_validate(retained['field'])
                current = field.model_copy(update={'id': key, 'required': previous.required})
                excluded = {'options'} if field.raw_type == 'prompt' else set()
                if previous.model_dump(exclude=excluded) == current.model_dump(exclude=excluded):
                    saved = retained['answer']
                    prior = retained['field']
                    if originals and retained.get('path'):
                        path, digest = Path(retained['path']), retained['sha256']
                        if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == digest:
                            paths[saved['value']], hashes[saved['value']] = path, digest
                        else:
                            saved = None
            if prior and saved and saved['source'] == 'job_answer':
                answers[field.id] = Answer.model_validate(saved)
            elif field.file_upload and 'resume' in documents and not human_only(field) and re.search(
                    r'resume|résumé|\bcv\b', field.label + ' ' + field.name, re.I):
                answers[field.id] = standard('resume', 'Selected resume.', 'document')
            elif writable_letter(field) and card.get('letter'):
                answers[field.id] = standard('cover_letter' if field.file_upload else card['letter'],
                                             'Candidate cover letter template.', 'letter template')
        draft = Draft(answers=answers, **coverage(batch, set()))
        if not originals:
            directory = folder / str(attempt)
            directory.mkdir()
            draft, paths, hashes = dry_run_attachments(dynamic, draft, directory, placeholders)
        if (letter_path and (originals or letter_policy and card.get('offline') and placeholders)
                and any(f.file_upload and draft.answers[f.id].value == 'cover_letter' for f in batch)):
            if not letter_path.exists():
                content = (letter_policy.pdf(store) if letter_policy and letter_policy.mode in ('pdf', 'blank')
                           else letter_pdf(card['letter']))
                letter_path.write_bytes(content)
            paths['cover_letter'] = letter_path
            hashes['cover_letter'] = hashlib.sha256(letter_path.read_bytes()).hexdigest()
        def resolve_field(field):
            answer = draft.answers[field.id]
            if (_self_identify_step(step) and field.name == 'formField-disabilityStatus'
                    and field.raw_type == 'radio' and (
                        answer.source != 'job_answer' or answer.reason == 'Required survey decline option.')):
                return disability_answer(field, profile_facts(store, scope))
            if answer.source in ('job_answer', 'letter preference'):
                return answer
            return field_answer(field, answer, step, profile, cfg, facts, authorized=True)
        resolved = {f.id: resolve_field(f) for f in batch}
        if normalize(step).startswith('application question'):
            for field in batch:
                if not resolved[field.id].value and (proposal := workday_contract_draft(field, job, profile, cfg)):
                    resolved[field.id] = proposal
        date_text, date_parts = complete_date_text(batch, resolved) if _self_identify_step(step) else (None, [])
        date_ids = set()
        if date_text and write_complete_date(page, date_text):
            date_ids = {f.id for f in date_parts}
            # Typing into the date widget can remount later checkboxes; rewrite them this pass.
            for f in batch:
                if f.id not in date_ids:
                    seen.pop(f.id, None)
        for f in batch:
            control = page.locator(_attr('data-career-field', f.id))
            if seen.get(f.id) == f and f.id in written:
                _, _, expected, _ = written[f.id]
                current = observed(control, f) if control.count() else None
                matches = current == expected
                if (expected and matches) or not expected:
                    continue
            seen[f.id] = f.model_copy(deep=True)
            answer = resolved[f.id]
            if personal_choice(f) and not explicit_choice(answer.model_dump()):
                answer = Answer(reason='Choose whether to consent on this application.')
            if f.file_upload and control.count() == 1 and control.get_attribute('data-automation-id') == 'file-upload-item-name':
                previous = written.get(f.id)
                filename = observed(control, f)
                if previous and previous[3] and filename == previous[2]:
                    continue
                role = answer.value or ('resume' if step == 'My Experience' else None)
                if originals and role in paths and (digest := hashes.get(role)):
                    path = paths[role]
                    if filename == upload_filename(path, digest) and hashlib.sha256(path.read_bytes()).hexdigest() == digest:
                        if not answer.value:
                            answer = standard(role, 'Approved résumé already attached.', 'document')
                            f = f.model_copy(update={'label': 'Resume/CV'})
                        written[f.id] = (f, answer, filename, digest)
                        continue
                raise ValueError(f'Workday could not verify the attachment in {f.label}.')
            if f.id in date_ids:
                written[f.id] = (f, answer, answer.value, None)
                continue
            if f.raw_type == 'prompt' and control.count() and not control.first.is_disabled():
                def resolve(field):
                    prior = draft.answers[field.id]
                    if personal_choice(field) and not explicit_choice(prior.model_dump()):
                        return Answer(reason='Choose whether to consent on this application.')
                    if prior.source == 'job_answer' and prior.reason != 'Required survey decline option.':
                        return prior
                    if field.survey and field.name in DISCLOSURE_KEYS and field.options:
                        if matched := interview_disclosure(field, profile_facts(store, scope)):
                            return matched
                    current = dynamic.model_copy(update={'fields':[field]})
                    supplied, _ = draft_answers(store, scope, current, job, profile, documents, cfg, facts, authorized=True)
                    return field_answer(field, supplied[field.id], step, profile, cfg, facts, authorized=True)
                source = bool(re.search(r'how did you hear|source of (this )?application|referral source',
                                        normalize(f.label)))
                answer = choose_prompt(page, control, f, resolve, cfg.source_fallbacks if source else (),
                                       draft_board=bool((profile.get('answer_preferences') or {}).get('draft_unverified')))
            elif control.count() and not (answer.value and answer.needs_review):
                close_popups(page)
                if f.file_upload and answer.value and answer.value not in paths:
                    raise ValueError('Approved Workday attachment is unavailable.')
                write_control(control, f, answer, paths, hashes, originals=originals)
            expected = answer.value
            if f.file_upload and answer.value in paths:
                path = paths[answer.value]
                expected = upload_filename(path, hashes[answer.value]) if originals else path.name
            written[f.id] = (f, answer, expected, hashes.get(answer.value) if f.file_upload else None)
        page.evaluate('new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))')
        page.locator('[aria-busy=true]:visible,[data-automation-id=applyFlowLoadingPage]:visible').first.wait_for(state='hidden')
    else:
        if seen != {f.id: f for f in scan()}:
            raise ValueError('Workday fields kept changing on this step.')
    rows, gaps, fields, answers = [], [], [], {}
    for f, answer, expected, digest in written.values():
        control = page.locator(_attr('data-career-field', f.id))
        value = observed(control, f)
        matches = value == expected
        prefilled = not expected and bool(value) and value != 'Select One'
        if f.raw_type == 'checkbox' and value == 'No':
            prefilled = False
        unverified = prefilled and (normalize(step).startswith('application question') or eligibility_question(f)
                                    or personal_choice(f))
        if (prefilled and not unverified and not human_only(f) and not f.file_upload
                and answer.source != 'profile.previous_employers' and isinstance(value, str) and value.strip()):
            expected, matches = value, True
            answer = standard(value, 'Workday prefilled this control.', 'prefilled')
        status = 'filled' if expected and matches else 'blank'
        if unverified or expected and (not matches or answer.needs_review) or f.required and (not expected or not answer.value):
            status = 'proposed' if answer.value and answer.needs_review else 'mismatch' if expected or unverified else 'blank-required'
            gaps.append(f)
            answer.needs_review = True
        key = step + '/' + f.id
        if f.raw_type == 'prompt' and answer.value and not any(o.value == answer.value for o in f.options):
            f.options.append(Option(label=answer.value, value=answer.value))
        fields.append(f.model_copy(update={'id': key}))
        answers[key] = answer.model_dump()
        labels = {o.value:o.label for o in f.options}
        display = [labels.get(v,v) for v in value] if isinstance(value,list) else labels.get(value,value)
        row = dict(id=f.id, label=f.label, value=display, status=status, step=step, source=answer.source,
                   evidence=answer.evidence, approved_value=answer.value, needs_review=answer.needs_review)
        if topic := narrative_category(f, job):
            row['narrative_category'] = topic
        if digest:
            row['approved_sha256'] = digest
            if matches:
                row['sha256'] = digest
        rows.append(row)
    for field in gaps:
        written.pop(field.id, None)
    verify_attachment_names(page, [r['value'] for r in rows if r.get('sha256')])
    return rows, gaps, fields, answers
