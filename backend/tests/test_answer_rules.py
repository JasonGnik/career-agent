from datetime import date

import pytest

from career_agent.answer_rules import category, rule_answer
from career_agent.ats_schema import FormField
from career_agent.deck_answers import ApplyProfile


def control(label, choices=(), kind='text', **kwargs):
    options = [dict(label=text, value=f'opt{i}') for i, text in enumerate(choices)]
    return FormField(id='field', name='field', required=True, label=label, raw_type=kind, options=options,
                     type='single_select' if choices and kind == 'text' else kind, **kwargs)


def answer(field, preferences=None, *, rows=(), applied=False, **profile):
    return rule_answer(field, dict(profile, answer_preferences=preferences or {}),
                       dict(company='Example', url='https://www.indeed.com/jobs/', salary='$52,000 - $58,000'),
                       rows, date(2026, 5, 6), applied, cfg=ApplyProfile(date_of_birth='2008-05-05'))


@pytest.mark.parametrize('label, expected', [
    ('Are you open to relocation?', 'Yes'),
    ('Are you willing to work in the office?', 'Yes'),
    ('Can you work weekends or be on-call?', 'Yes'),
    ('Able to travel up to 30%?', 'Yes'),
    ('Are you comfortable with this salary range?', 'Yes'),
    ('Do you consent to a background check?', 'Yes'),
    ('Are you willing to take a drug test?', 'Yes'),
    ('I certify that my answers are complete.', 'Yes'),
    ('Can we contact you via SMS?', 'Yes'),
    ('Were you referred?', 'No'),
    ('Do any of your relatives work here?', 'No'),
    ('Are you a former government employee?', 'No'),
    ('How did you hear about this job?', 'Indeed'),
    ('Address type', 'Home'),
    ('What is your desired salary?', '55000'),
])
def test_defaults(label, expected):
    result = answer(control(label))
    assert result.value == expected and result.source == 'standing rule' and not result.needs_review


@pytest.mark.parametrize('kind,placeholder,expected', [
    ('text', 'MM/DD/YYYY', '05/06/2026'),
    ('text', 'DD/MM/YYYY', '06/05/2026'),
    ('text', '', '2026-05-06'),
    ('date', 'MM/DD/YYYY', '2026-05-06'),
])
def test_disclosure_date_uses_the_requested_format(kind, placeholder, expected):
    field = control('Date', kind=kind, placeholder=placeholder, section='Self-identification', survey=True)
    draft = answer(field)
    assert draft.value == expected and draft.needs_review


@pytest.mark.parametrize('types, expected', [
    (['full_time'], 'opt0'), (['contract'], 'opt1'), (['full_time', 'contract'], 'opt2'),
])
def test_employment_arrangement_is_a_reviewable_preference(types, expected):
    field = control('Which type of employment arrangement are you open to for this role?',
                    ['W-2 Employee', '1099 Contractor', 'Open to either W2 or 1099'])
    result = rule_answer(field, {}, {}, [], date.today(), interview={'employment_types': types})
    assert result.value == expected and result.needs_review
    assert not answer(field)


def test_preferred_employment_type_does_not_require_posting_metadata():
    field = control('Preferred Employment Type', ['Full-time', 'Part-time', 'Contract'], 'multi_select',
                    section='Work Authorization & Preferences')
    result = rule_answer(field, {}, {}, [], date.today(), interview={'employment_types': ['part_time', 'full_time']})
    assert result.value == ['opt0', 'opt1']
    assert not answer(field)

def test_disclosure_requires_matching_explicit_choice():
    field = control('Gender identity', ['Man', 'Woman', "I don't wish to answer"], 'multi_select')
    assert not answer(field)
    assert answer(field, eeo={'gender': 'Decline to answer'}).value == ['opt2']
    result = answer(field, eeo={'gender': 'Female'})
    assert result.value == ['opt1'] and result.source == 'profile.interview' and not result.needs_review
    assert not answer(field, eeo={'gender': 'Non-binary'})
    assert not answer(field, eeo={'pronouns': 'She/her'})
    assert not answer(control('Race', ['Asian', 'White']), eeo={'race': 'Decline to answer'})
    assert not answer(control('Are you a spouse of a veteran?'), eeo={'veteran': 'Yes'})


def test_profile_details_and_edits():
    choices = ['Under 3.0', '3.0–3.49', '3.5 - 4.0']
    assert answer(control('GPA', choices), {'gpa': '3.27'}).value == 'opt1'
    assert not answer(control('GPA', choices))
    assert not answer(control('GPA', ['2.5-3.5', '3.0-4.0']), {'gpa': '3.2'})
    assert answer(control('Are you over 18?', kind='boolean')).value == 'No'
    assert answer(control('Preferred name'), {'preferred_name': 'Val'}).value == 'Val'
    assert answer(control('Languages spoken'), {'languages': 'Spanish'}).value == 'Spanish'
    assert answer(control('Do you have a criminal history?'), {'criminal_history': False}).value == 'No'
    assert not answer(control('Do you have a criminal history?'))
    url = 'https://www.linkedin.com/in/example'
    assert answer(control('LinkedIn URL'), linkedin_url=url).value == url
    assert not answer(control('LinkedIn URL'), linkedin_url='invalid')
    assert not answer(control('LinkedIn URL', section='References'), linkedin_url=url)


def test_literal_directions_and_consent():
    assert answer(control('Please select “Purple” for this attention check.', ['Red', 'Purple'])).value == 'opt1'
    assert not answer(control('Please select "Blue"', ['Red', 'Purple']))
    assert answer(control('Privacy notice', ['I agree', 'No, I do not agree'])).value == 'opt0'
    assert answer(control('I certify the above. Enter your full name.', kind='text'),
                  first_name='Val', last_name='East').value == 'Val East'


def test_history_and_review_defaults():
    field = control('Have you ever worked for Example?', ['No', 'Yes'])
    result = answer(field)
    assert result.value == 'opt0' and result.needs_review and result.source == 'review draft'
    assert answer(field, rows=[dict(key='experience.0.company', value='Example Inc.')]).value == 'opt0'
    assert not answer(control('Are you subject to a non-compete?'))
    assert answer(control('Have you previously applied here?'), applied=True).value == 'No'
    assert answer(control('Which city and state will you be working from?'), city='Example', state='AZ').needs_review


@pytest.mark.parametrize('label, setting', [
    ('Would you commute?', 'willing_any_location'),
    ('Data consent', 'agree_acknowledgements'),
    ('Are you comfortable with this salary range?', 'accept_compensation'),
    ('Employee referral', 'no_referrals'),
    ('Government employee?', 'no_conflicts'),
    ('Have you worked here before?', 'draft_unverified'),
])
def test_disabled_preferences(label, setting):
    assert answer(control(label))
    assert not answer(control(label), {setting: False})


@pytest.mark.parametrize('label, topic', [
    ('Do you need visa sponsorship?', 'sponsorship'),
    ('Are you authorized to work in Canada?', 'authorization'),
    ('Are you currently located in Oregon?', 'residence'),
    ('Current employer', 'employer'),
    ('Current title', 'title'),
    ('Earliest start date', 'start_date'),
    ('Notice period', 'notice_period'),
    ('School', 'school'),
    ('Degree', 'degree'),
    ('Major', 'major'),
    ('Graduation year', 'graduation'),
    ('What is your phone number?', 'phone'),
    ('Email', 'email'),
    ('Country', 'country'),
    ('City', 'city'),
    ('State', 'state'),
    ('ZIP code', 'postal_code'),
    ('Street address', 'street_address'),
    ('GitHub URL', 'github_url'),
    ('Portfolio link', 'portfolio_url'),
    ('Website', 'website'),
    ('How many years have you worked in operations?', 'tenure'),
    ('Describe your experience building support teams', 'narrative'),
    ('Why this company?', 'narrative'),
    ('Cover letter', 'narrative'),
    ('Have you worked with spreadsheets?', 'experience'),
    ('Which tools have you used?', 'skill'),
    ('Are you proficient in statistics?', 'proficiency'),
    ('Can you speak French?', 'language'),
])
def test_catalog_routes_existing_matchers_and_drafts(label, topic):
    field = control(label)
    assert category(field) == topic
    assert not answer(field)


@pytest.mark.parametrize('label', [
    'Have you worked in our office before?',
    'Are you comfortable using Microsoft Office?',
    'Are you willing to work in the travel industry?',
    'Are you located nearby and able to commute?',
    'Do you have experience managing travel?',
    'What is your current salary?',
    'Are you unwilling to travel?',
    'Do you currently work in EST?',
    'What are your preferred office hours?',
    'Is travel to your office feasible without a US work permit?',
    'I do not consent to data processing',
    'Are you over 18 and legally authorized to work?',
    'If you select "Other," please provide details.',
    "Supervisor's date of birth",
    'Is your GPA at least 3.0?',
])
def test_no_standing_answer_to_unrelated_or_negative_questions(label):
    assert not answer(control(label), {'gpa': '3.2'})


def test_saved_pronouns_and_profile_link_sections():
    pronouns = control('Pronouns', ['she/her/hers', 'he/him/his', 'they/them/theirs'])
    assert answer(pronouns, eeo={'pronouns': 'She/her'}).value == 'opt0'
    assert not answer(pronouns, eeo={'pronouns': 'Decline to answer'})
    link = 'https://www.linkedin.com/in/example'
    assert answer(control('LinkedIn URL', section='Links', kind='url'), linkedin_url=link).value == link
    assert not answer(control('LinkedIn URL', section='References', kind='url'), linkedin_url=link)


@pytest.mark.parametrize('question, key, saved, label', [
    ('VeteranStatus', 'veteran', 'Not a protected veteran', 'I am not a protected Veteran.'),
    ('Protected veteran status', 'veteran', 'Yes', 'I am one or more of the classifications of protected veterans'),
    ('Disability status', 'disability', 'No, I have never had a disability', 'No'),
    ('Review Form CC-305', 'disability', 'No', 'No, I do not have a disability and have not had one in the past.'),
    ('Indicate ethnic group:', 'ethnicity', 'Hispanic or Latino', 'Hispanic or Latino'),
])
def test_disclosure_aliases_preserve_option_ids(question, key, saved, label):
    field = control(question, ['Decline', label], kind='multi_select', survey=True)
    assert answer(field, eeo={key: saved}).value == ['opt1']


def test_protected_status_is_not_veteran_history():
    assert not answer(control('Are you a veteran?', ['Yes', 'No']), eeo={'veteran': 'Not a protected veteran'})


@pytest.mark.parametrize('label, name, section', [
    ('Veteran Status', 'veteran_status', 'demographic_questions'),
    ('Veteran Status', 'eeo[veteran]', 'Equal Employment Opportunity'),
])
def test_survey_veteran_questions_use_the_no_service_answer(label, name, section):
    field = control(label, ['I am a veteran', 'I am not a veteran', "I don't wish to answer"],
                    survey=True, section=section).model_copy(update={'name': name})
    drafted = answer(field, eeo={'veteran': 'Not a protected veteran'})
    assert drafted.value == 'opt1' and drafted.needs_review


def test_professional_site_is_a_valid_linkedin_profile_only():
    url = 'https://www.linkedin.com/in/example'
    for label in ('LinkedIn', 'Please insert your LinkedIn URL:'):
        field = control(label, section='General')
        assert answer(field, website=url).value == url
        assert not answer(field, website='https://linkedin.com.example.org/in/other')
    assert answer(control('Website'), linkedin_url=url).value == url
    assert not answer(control('Company website'), linkedin_url=url)


@pytest.mark.parametrize('label', [
    'Can you work in person on weekdays?',
    'Are you able to work in-person at the location for this role?',
    'Are you available for overtime?',
    'Are you available to work in PST?',
    'Can you work Eastern Time?',
    'Are you excited to work on site?',
    'Is it feasible to work hybrid?',
    'The role is in person, is that do-able?',
    'Are you okay with the listed salary range?',
    'Our core hours are 8am - 4pm. Are you available to work these hours?',
    'Our team is hybrid. Is this something you can accommodate?',
    'Would you like SMS about this application? Reply STOP to opt out.',
])
def test_standing_yes_variants(label):
    result = answer(control(label, ['No', 'Yes']))
    assert result.value == 'opt1' and result.source == 'standing rule'


def test_location_menu_distinguishes_moving_from_current_residency():
    field = control('We work in a hybrid office. Which describes you?', [
        'I live nearby', 'I am willing to relocate and come in on Tuesdays', 'I am not willing to relocate'])
    assert answer(field).value == 'opt1'
    assert not answer(control('Do you live within commuting distance?', ['Yes', 'No']))
    assert not answer(control('Are you willing to work on-site and provide proof of citizenship?'))
    assert not answer(control('Would you like to opt out of SMS?', ['Yes', 'No']))


def test_acknowledgement_and_employer_option_labels():
    agreement = control('Review the NDA and indicate your agreement by typing your full name.')
    assert answer(agreement, first_name='Val', last_name='East').value == 'Val East'
    field = control('Have you worked at Example?', ['I work here', 'I have not worked at Example'])
    assert answer(field).value == 'opt1'
    assert not answer(control('Have you worked at a distributor?', ['Yes', 'No']))
    assert answer(control('How did you hear about this job?', ['Employee', 'LinkedIn'])).value == 'opt1'


def test_compound_contact_and_source_prompts():
    name = control('Preferred Name | What would you like us to call you?')
    assert answer(name, {'preferred_name': 'Sam'}, first_name='Samuel').value == 'Sam'
    assert answer(name, first_name='Samuel').needs_review
    source = control('Please tell us how you heard about this opportunity.', ['Event', 'Agency', 'LinkedIn'])
    assert answer(source).value == 'opt2'
    assert not answer(control('Are you eligible to obtain a security clearance?', ['Yes', 'No']))


def test_compensation_formats_are_proposals():
    band = answer(control('Please provide a range of your compensation expectations.'))
    assert band.value == 'USD 52,000–58,000' and band.needs_review
    combined = answer(control('Desired compensation including base salary and on-target earnings?'))
    assert combined.needs_review and 'base of USD 55,000' in combined.value
    assert 'whether the role includes an incentive plan' in combined.value
    assert 'OTE' in combined.value and combined.value.count('USD') == 1
    ote = rule_answer(control('Desired base salary and OTE?'), {},
                      dict(company='Example', salary='USD 80,000 - 90,000 OTE'), [], date(2026, 5, 6),
                      False, cfg=ApplyProfile())
    assert ote.needs_review and 'USD 85,000 in on-target earnings' in ote.value
    assert 'base' in ote.value and ote.value.count('USD') == 1
    assert answer(control('Desired salary range', kind='number')).value == '55000'


@pytest.mark.parametrize(('city', 'expected'), [
    ('New York', 'opt0'), ('San Francisco', 'opt0'), ('Chicago', 'opt1'), ('York', 'opt1')])
def test_local_option_takes_precedence_over_relocation(city, expected):
    field = control('Are you currently based in SF or NYC? If not, are you open to relocating?', [
        'Yes, I am based in SF or NYC', 'Yes, I am open to relocating', 'No, I am not based in SF or NYC'])
    result = answer(field, city=city)
    assert result.value == expected and result.needs_review


def test_local_option_does_not_imply_extra_commitments():
    field = control('Are you open to relocating?', [
        'I am based in Denver and own a car', 'I am willing to relocate', 'I live in Denver'])
    assert answer(field, city='Denver').value == 'opt2'


def test_negative_hometown_option_does_not_match_its_last_city():
    field = control('Are you open to relocating?', [
        'No, I live outside Seattle or Boston', 'I am open to relocating'])
    assert answer(field, city='Boston').value == 'opt1'


def test_gpa_scale_requires_review_separate_from_score():
    options = ['4.0', '5.0', '0 - 100']
    field = control('What is your GPA scale?', options)
    proposal = answer(field, {'gpa': '3.45'})
    assert proposal.value == 'opt0' and proposal.needs_review
    assert answer(field, {'gpa': '4.8'}) is None
    assert answer(field) is None


def test_past_ties_default_applies_even_to_a_potential_public_employer():
    rows = [dict(key='experience.0.company', value='Regional Transit Authority')]
    field = control('Have you ever worked for a government or public sector entity?', kind='boolean')
    result = answer(field, {'no_conflicts': True}, rows=rows)
    assert result.value == 'No'
    assert result.needs_review and 'Regional Transit Authority' in result.reason
    assert answer(control('Are you a government employee?', kind='boolean'), rows=rows).value == 'No'


@pytest.mark.parametrize(('posting', 'display', 'expected'), [
    ('Base salary: $115-145k', '$115,000–$145,000', '130000'),
    ('Pay range\n$68,000 — $74,000 USD', '$68,000–$74,000', '71000'),
    ('Compensation\n$72K - $88K (based on experience)', '$72,000–$88,000', '80000'),
    ('The base salary for this role is $86,000. A senior role pays $110,000.', '$86,000', '86000'),
])
def test_salary_proposal_uses_displayed_pay(posting, display, expected):
    from career_agent.finder.snapshot import display_pay
    field = control('Expected salary')
    job = dict(company='Example', title='Designer', description=posting)
    assert display in display_pay(None, posting)[0]
    assert rule_answer(field, {}, job, [], date(2026, 5, 6)).value == expected


def test_minimum_salary_and_estimated_range_are_distinct():
    job = dict(company='Example', title='Designer', location='Boston, MA')
    cfg = ApplyProfile(salary_floor=89000)

    def proposal(question):
        return rule_answer(control(question), {}, job, [], date(2026, 5, 6), cfg=cfg)

    minimum = proposal('What is your minimum annual salary expectation?')
    assert minimum.value == '89000' and minimum.needs_review
    estimated = proposal('What salary range do you expect?')
    assert estimated.value.startswith('USD 89,000–') and estimated.needs_review
    job['salary'] = '$110,000 to $130,000'
    assert proposal('Minimum salary requirement?').value == '110000'
    job.pop('salary')
    job['description'] = 'Base salary: $90,000–$120,000. Base pay: $90k-$120k.'
    assert proposal('Preferred base salary maximum?').value == '120000'
    assert proposal('Preferred base salary minimum?').value == '90000'


def test_applicant_details_use_the_right_identity_and_link():
    profile = dict(first_name='Mira', last_name='Lee', linkedin_url='https://www.linkedin.com/in/example',
                   github_url='https://github.com/example')
    assert answer(control('What is your legal first and last name?'), **profile).value == 'Mira Lee'
    assert answer(control('Name Pronunciation'), **profile).needs_review
    assert answer(control('Portfolio URL', kind='url'), **profile).value == profile['github_url']
    assert answer(control('LinkedIn/X/Website', kind='url'), **profile).value == profile['linkedin_url']
    assert not answer(control('Twitter', section='Links', kind='url'), **profile)
    section = 'Self-identification of veteran status'
    for label, expected in [('Date', '2026-05-06'), ('Name', 'Mira Lee')]:
        proposal = answer(control(label, survey=True, section=section), **profile)
        assert proposal.needs_review and proposal.value == expected


@pytest.mark.parametrize('label', [
    'Do you require any form of authorization to work legally in the United States?',
    'Do you need authorization to work in the US?',

])
def test_needing_authorization_is_the_inverse_of_having_it(label):
    field = control(label, kind='boolean')
    assert answer(field, work_authorization={'United States': True}).value == 'No'
    assert answer(field, work_authorization={'United States': False}).value == 'Yes'


@pytest.mark.parametrize('label', [
    'Will you require work authorization?',
    'Are you authorized to work in Canada?',
    'Will you need a visa sponsorship to work in the UK?',
    'Are you eligible to work in the US and Canada?',
    'Do you hold a security clearance?',
    'Are you willing to obtain a security clearance?',
    'Do you meet the citizenship requirements to obtain a U.S. security clearance?',
    'Can you confirm you hold the required licenses?',
    'Are you able to work onsite with a valid driving licence?',
])
def test_no_eligibility_answer_without_matching_facts(label):
    assert not answer(control(label, ['Yes', 'No']), work_authorization={'United States': True},
                      visa_sponsorship={'United States': False})


def test_planned_work_location_uses_the_requested_city_and_state_as_a_draft():
    field = control('From where do you intend to work?', description='<p>Please list city and state. (e.g. Denver, CO)</p>')
    result = answer(field, city='Chicago', state='IL')
    assert result.needs_review and result.value == 'Chicago, IL'
    field.description = 'List the address of your worksite.'
    assert not answer(field, city='Chicago', state='IL')


def test_country_and_phone_code_are_bound_to_different_profile_facts():
    profile = dict(country='Canada', phone_country='United States', phone_country_code='+1')
    country = control('Country', ['Canada', 'United States of America'])
    phone = control('Country Phone Code', ['Canada (+1)', 'United States of America (+1)'])
    assert answer(country, **profile).value == 'opt0'
    result = answer(phone, **profile)
    assert result.value == 'opt1' and result.needs_review
    assert not answer(phone, country='Canada', phone_country_code='+1')
    assert not answer(control('Phone Country Code', ['United States (+1)', 'USA (+1)']), **profile)


def test_contact_aliases_never_reuse_a_phone_for_a_reference():
    profile = dict(phone='3125550142')
    assert answer(control('Mobile Phone'), **profile).value == profile['phone']
    assert not answer(control('Primary Phone', section='Reference'), **profile)


def test_office_schedule_with_accommodation_notice_is_still_a_schedule():
    notice = 'If you need an accommodation, we will work with you. '
    field = control('We work in the office twice a week. ' + notice + 'Can you work in our office on Tuesdays?', kind='boolean')
    prefs = dict(willing_any_location=True)
    assert answer(field, prefs).value == 'Yes'
    assert not answer(field, dict(willing_any_location=False))
    assert not answer(control(notice + 'Can you work in our office without an accommodation?', kind='boolean'), prefs)
    assert not answer(control(notice + 'Can you work in our office without visa sponsorship?', kind='boolean'), prefs)


def test_current_city_is_independent_of_willingness_to_commute():
    field = control('This is an in-office role. Are you currently based in Austin or Seattle?',
                    ['Austin, TX', 'Seattle, WA', 'No'])
    result = answer(field, dict(willing_any_location=True), city='Boston', state='MA')
    assert result.value == 'opt2' and result.needs_review
    assert answer(field, city='Seattle', state='WA').value == 'opt1'
    assert not answer(field)


def test_hybrid_schedule_cannot_establish_residence():
    field = control('Are you in the Denver area and able to work in our office twice a week?', ['No', 'Yes'])
    profile = dict(city='Seattle', state='WA', country='United States', willing_to_relocate=True)
    prefs = dict(willing_any_location=True)
    proposal = answer(field, prefs, **profile)
    assert proposal.value == 'opt0' and proposal.needs_review
    assert not answer(field, prefs)
    assert not answer(field, prefs, city='Pueblo', state='CO', country='United States')
    field.label = 'Are you in the Denver area and able to work in our office without visa sponsorship?'
    assert not answer(field, prefs, **profile)
    field.label = 'Are you in Seattle and able to work in our office as an unpaid intern?'
    assert not answer(field, prefs, **profile)
    field.label = 'Are you willing to commute and able to work in our office as an unpaid intern?'
    assert not answer(field, prefs, **profile)
    field.label = 'Are you willing to move to an unpaid role?'
    assert not answer(field, prefs, **profile)
    field.label = 'Are you in the Denver area or willing to relocate to our office?'
    assert answer(field, **profile).value == 'opt1'


def test_commute_and_preferences_use_the_applicants_location():
    profile = dict(city='Denver', state='CO', country='United States', willing_to_relocate=True,
                   answer_preferences={'willing_any_location': True},
                   answers={'Preferred work arrangement': 'Remote', 'Preferred work location': 'Austin, TX'})
    choices = ['Seattle, WA', 'Austin, TX', 'Denver, CO', 'Remote', 'I would be willing to relocate']

    def propose(label, options=choices):
        result = rule_answer(control(label, options), profile, dict(location='Seattle, WA'), [], date.today())
        return result and result.value

    assert propose('Which office location are you applying for?') == 'opt0'
    assert propose('Which office would you prefer to work from?') == 'opt1'
    assert propose('Which office can you commute to from your current home?') == 'opt2'
    assert propose('Which best describes your ideal work location?') == 'opt3'
    assert propose('Which office can you commute to from your current home?', choices[:2] + choices[4:]) == 'opt2'
    profile['willing_to_relocate'] = False
    assert not propose('Which office can you commute to from your current home?', choices[:2] + choices[4:])
