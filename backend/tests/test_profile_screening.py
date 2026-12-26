from datetime import date

import pytest

from career_agent.answer_rules import rule_answer
from career_agent.ats_schema import FormField
from career_agent.deck_answers import ApplyProfile

US = 'United States'
INTERVIEW = {'work_authorization.status': 'us_citizen'}


def propose(question, options=(), *, country=US, interview=None, rows=(), profile=None, **context):
    kind = 'single_select' if options else 'boolean'
    field = FormField(id='q', name='q', label=question, type=kind, required=True, raw_type=kind,
                      options=[dict(value=f'opt{i}', label=label) for i, label in enumerate(options)], **context)
    return rule_answer(field, profile or {}, dict(company='Example', title='Analyst', location=country),
                       rows, date(2026, 1, 1), cfg=ApplyProfile(), country=country, interview=interview)


@pytest.mark.parametrize('question', [
    'This job is on site. Are you able to meet this requirement?',
    'Our office has a hybrid policy. Please confirm you can commit to our hybrid policy.',
    'This is an in-person role. Are you able to meet these scheduling requirements?',
])
def test_workplace_requirements_do_not_approve_other_qualifications(question):
    profile = dict(answer_preferences={'willing_any_location': True})
    assert propose(question, profile=profile).value == 'Yes'
    assert not propose(question, profile=profile, description='Do you have a drivers license?')
    assert not propose(question + ' Do you also hold a clearance?', profile=profile)
    assert not propose(question, profile=dict(answer_preferences={'willing_any_location': False}))


def test_privacy_notice_is_distinct_from_a_claim_about_work_status():
    prefs = dict(answer_preferences={'agree_acknowledgements': True})
    field = dict(description='We collect personal information, including work authorization.')
    assert propose('GDPR', ['Acknowledge'], profile=prefs, **field).value == 'opt0'
    assert not propose('GDPR', ['I am authorized to work in the US'], profile=prefs, **field)
    assert not propose('GDPR', ['Acknowledge'], profile={}, **field)


def test_honesty_statement_is_not_a_prior_employment_question():
    question = ('I certify that the information I have entered on this application is true and complete. '
                'For your Employment History, the hiring managers will be reviewing your résumé.')
    assert propose(question).value == 'Yes'
    assert not propose(question, profile=dict(answer_preferences={'agree_acknowledgements': False}))


def test_round_gpa_only_for_a_single_matching_degree():
    profile = dict(answer_preferences={'gpa': '3.46'})
    interview = {'degree.held': 'bachelor'}
    rows = [dict(key='education.example.degree', value='Bachelor of Arts')]
    choices = ['Not applicable', '3.4 out of 4.0', '3.5 out of 4.0']
    result = propose('GPA (Undergraduate)', choices, profile=profile, interview=interview, rows=rows)
    assert result.value == 'opt2' and result.needs_review
    assert not propose('GPA (Undergraduate)', choices, profile=profile, interview=interview, rows=rows * 2)
    assert propose('GPA (Graduate)', choices, profile=profile, interview=interview).value == 'opt0'
    assert not propose('GPA (Graduate)', choices, profile=profile)


def test_start_window_requires_matching_notice():
    label = 'Earliest start date from offer?'
    choices = ['1 week', '2–4 weeks', 'Immediate']
    assert not propose(label, choices)
    assert propose(label, choices, profile={'notice_period': '2 weeks'}).value == 'opt1'
    assert not propose(label, [*choices, '2 weeks'], profile={'notice_period': '2 weeks'})


def test_salary_band_uses_estimate_for_review():
    profile = dict(answer_preferences={'accept_compensation': True})
    salary = propose('Salary Expectations', ['$30k-$50k', '$50k-$100k'], profile=profile)
    assert salary.value == 'opt1' and salary.needs_review
    assert not propose('Salary Expectations', ['$30k-$50k', 'Other'], profile=profile)


@pytest.mark.parametrize('prompt, options, expected', [
    ('Do you have professional experience working in the steel industry?', [], 'No'),
    ('How often do you write or review code?', ['Weekly', 'Daily', 'Occasionally'], 'opt2'),
    ('Which best describes your strongest experience?', ['Operations', 'New customer implementations'], 'opt1'),
    ('Do you have experience working with Python?', [], 'Yes'),
])
def test_resume_estimates_need_review(prompt, options, expected):
    from career_agent.review_drafts import review_draft
    kind = 'single_select' if options else 'boolean'
    field = FormField(id='q', name='q', label=prompt, type=kind, required=True, raw_type=kind,
                      options=[dict(value=f'opt{i}', label=label) for i, label in enumerate(options)])
    profile = dict(answer_preferences={'draft_unverified': True})
    rows = [dict(key='experience.a.bullet.one', value='Built dashboards in Python.'),
            dict(key='experience.a.bullet.two', value='Led an implementation for several customers.')]
    answer = review_draft(field, profile, rows, date.today(), 'experience')
    assert answer.value == expected and answer.needs_review
    assert not review_draft(field, profile, [], date.today(), 'experience')
    assert not review_draft(field.model_copy(update={'description': 'Do you hold a CDL?'}),
                            profile, rows, date.today(), 'experience')


def test_negative_disability_disclosure_accepts_contractions():
    field = ['Yes, I have a disability', 'I prefer not to answer', 'No, I don’t have a disability']
    answer = propose('Disability status', field, profile={'eeo': {'disability': 'No'}})
    assert answer.value == 'opt2'


def test_government_employment_history_is_distinct_from_current_status():
    rows = [dict(key='experience.a.company', value='California Water Authority')]
    answer = propose('Have you ever been directly employed by any government or military entity?', rows=rows)
    assert answer.value == 'Yes' and answer.needs_review
    assert propose('Are you currently a government employee?', rows=rows).value == 'No'


def test_market_data_experience_is_distinct_from_a_license():
    from career_agent.review_drafts import review_draft
    field = FormField(id='q', name='q', type='single_select', raw_type='choice', required=True,
                      label='Have you worked with exchange market data licensing concepts?',
                      options=[dict(value='yes', label='Yes'),
                               dict(value='no', label='No experience with market data licensing concepts')])
    profile = dict(answer_preferences={'draft_unverified': True})
    rows = [dict(key='experience.0.bullet.1', value='Reported on housing market data.')]
    answer = review_draft(field, profile, rows, date.today(), 'experience')
    assert answer.value == 'no' and answer.needs_review
    field.description = 'Do you also hold a securities license?'
    assert not review_draft(field, profile, rows, date.today(), 'experience')


@pytest.mark.parametrize('prompt, degree, choice', [
    ('What is the highest level of education that you have completed?', 'bachelor', "Bachelor's degree"),
    ('Which of the following best describes your highest level of completed education?', 'master', 'Masters degree'),
    ('Highest level of education achieved?', 'associate', 'Associate’s'),
    ('What is your highest degree?', 'doctorate', 'Doctoral degree'),
    ('What is your highest degree?', 'none', 'No degree'),
])
def test_highest_education_matches_only_the_interview_level(prompt, degree, choice):
    result = propose(prompt, ['Some college', choice], interview={'degree.held': degree},
                     description=f'<p>{prompt[:-1]}.&nbsp;</p>')
    assert result.value == 'opt1' and not result.needs_review
    assert result.source == 'profile.interview.degree.held'


def test_highest_education_requires_an_unambiguous_choice_and_scope():
    interview = {'degree.held': 'bachelor'}
    prompt = 'Highest level of education'
    choices = ["Bachelor's degree", 'No degree']
    assert not propose(prompt, choices)
    assert not propose(prompt, [*choices, 'Bachelors'], interview=interview)
    assert not propose(prompt, ['Bachelor of Arts', 'Master of Arts'], interview=interview)
    assert not propose(prompt, choices, interview=interview, description='Include degrees in progress.')
    assert not propose(prompt + ' in engineering?', choices, interview=interview)
    assert not propose(prompt, choices, interview=interview, survey=True)
