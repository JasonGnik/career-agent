from datetime import date

import pytest

from career_agent.answer_provider import Answer
from career_agent.answer_validation import validate_answers


def check(label, text, evidence, *, options=(), derived=False, country='', description='', ids=None):
    facts = [dict(id=k, key=k, value=v, source='interview') for k, v in evidence.items()]
    questions = [dict(id='q', label=label, description=description, options=list(options), country=country)]
    proposal = Answer(field_id='q', answer=text, fact_ids=list(evidence) if ids is None else ids, derived=derived)
    return validate_answers(facts, questions, [proposal], date(2026, 1, 1)).get('q')


def test_cited_value_must_support_requested_field_and_option():
    facts = {'identity.email': 'test@example.org'}
    assert check('Email', 'test@example.org', facts)
    assert not check('Email', 'other@example.org', facts)
    assert not check('Email', 'test@example.org', facts, ids=['unknown'])
    assert not check('Email', 'test@example.org', facts, ids=[])
    assert not check('Reference email', 'test@example.org', facts)
    assert not check('Email', 'test@example.org', facts, description='Previous manager')
    assert not check('Are you proficient in French?', 'Yes', facts)
    assert not check('First name', 'Lee', {'identity.last_name': 'Lee'})
    assert check('Full name', 'Jay Lee', {'identity.first_name': 'Jay', 'identity.last_name': 'Lee'})
    assert check('State', 'Oregon', {'identity.state': 'OR'}, options=['Washington', 'Oregon'])
    assert not check('State', 'Oregon', {'identity.state': 'OR'}, options=['OREGON'])
    assert not check('State', 'Oregon (excluding Portland)', {'identity.state': 'OR'},
                     options=['Oregon (excluding Portland)'])


def test_saved_response_is_specific_to_its_question_and_answer():
    saved = {'application.saved.123': {'question': 'How fluent are you?', 'answer': 'Intermediate'}}
    assert check('How fluent are you?', 'Intermediate', saved)
    assert not check('How fluent are you?', 'Advanced', saved)
    assert not check('How fluent is your coworker?', 'Intermediate', saved)


def test_duplicates_abstain_without_discarding_unambiguous_siblings():
    facts = [dict(id='name', key='identity.first_name', value='Jay')]
    questions = [dict(id=key, label='First Name', options=[]) for key in ('a', 'b')]
    a, b = [Answer(field_id=k, answer='Jay', fact_ids=['name'], derived=False) for k in ('a', 'b')]
    assert validate_answers(facts, questions, [a, b, a], date.today()) == {'b': b}


def test_age_requires_derived_marker_dob_and_correct_deadline():
    dob = {'identity.date_of_birth': '2005-01-31'}
    label = 'Are you or will you be at least 21 years of age within 30 days of this application?'
    assert check(label, 'Yes', dob, options=['Yes', 'No'], derived=True)
    assert not check(label, 'No', dob, derived=True)
    assert not check(label, 'Yes', dob)
    assert not check(label, 'Yes', {'identity.date_of_birth': 'not a date'}, derived=True)
    assert check('Are you at least 21?', 'No', dob, derived=True)
    assert not check('Are you at least 21 and licensed?', 'No', dob, derived=True)
    assert not check('Birth date', '2005-01-31', dob)


def test_experience_requires_complete_cited_intervals_and_counts_overlaps_once():
    roles = {'experience.a.start': '2020-01-01', 'experience.a.end': '2022-06-01',
             'experience.b.start': '2021-12-01', 'experience.b.end': 'Present'}
    q = 'How many years of work experience do you have?'
    assert check(q, '6', roles, derived=True)
    assert not check(q, '7', roles, derived=True)
    assert not check(q, '6', roles)
    assert not check(q, '2', roles, ids=['experience.a.start', 'experience.a.end'], derived=True)
    assert not check(q, '6', {**roles, 'experience.b.end': '2030-03-05'}, derived=True)
    assert not check(q, '6', {**roles, 'experience.a.start': '2020'}, derived=True)
    assert not check('Years of experience with SQL', '6', roles, derived=True)


@pytest.mark.parametrize('country', ['Canada', 'United States'])
def test_work_scope_and_polarity(country):
    auth = {'application.work_authorization.' + country: True}
    visa = {'application.visa_sponsorship.' + country: False}
    q = 'Are you legally authorized to work in ' + country
    assert check(q, 'Yes', auth)
    assert not check(q, 'No', auth)
    assert not check(q, 'No', visa)
    assert not check(q + ' and willing to relocate?', 'Yes', auth)
    assert not check(q + ' without sponsorship?', 'Yes', auth)
    assert check(q + ' without sponsorship?', 'Yes', {**auth, **visa})
    assert check('Do you require visa sponsorship?', 'No', visa, country=country)
    assert not check('Do you require visa sponsorship?', 'No', visa)
    assert not check('Do you require visa sponsorship in Australia?', 'No', visa, country=country)
    assert not check('Do you require visa sponsorship?', 'No', visa, country='Australia')
    assert not check('Do you require visa sponsorship?', 'No', auth, country=country)


def test_rounded_experience_does_not_prove_an_exact_year_count():
    role = {'experience.test.start': '2020', 'experience.test.end': 'Present'}
    assert check('Years of experience', '5-6 years', role, options=['4 years', '5-6 years'], derived=True)
    assert check('Do you have at least 5 years of work experience?', 'Yes', role, derived=True)
    assert not check('Do you have at least 6 years of work experience?', 'Yes', role, derived=True)
    assert not check('Years of experience', '6', {'application.saved.x': {'question': 'Years of experience',
                                                                         'answer': '6'}})


def test_address_cannot_be_reused_for_someone_else_or_unknown_country():
    address = {'identity.street_address': '123 Main', 'identity.city': 'Salem',
               'identity.state': 'OR', 'identity.postal_code': '97301'}
    text = '123 Main, Salem, OR 97301'
    assert check('Full home address', text, address)
    assert not check('Emergency contact home address', text, address)
    assert not check('Full home address', text + ', Canada', address)


def test_completed_degree_needs_past_graduation_from_the_same_school():
    q = 'Do you have a four year degree?'
    degree = {'education.a.degree': 'Bachelor of Arts'}
    assert check(q, 'Yes', {**degree, 'education.a.dates': 'May 2023'})
    assert not check(q, 'Yes', {**degree, 'education.b.dates': 'May 2023'})
    assert not check(q, 'Yes', {**degree, 'education.a.dates': 'May 2030'})


def test_current_employer_requires_matching_current_role():
    employer = {'experience.a.company': 'Example'}
    assert check('Current company', 'Example', {**employer, 'experience.a.end': 'Present'})
    assert not check('Current company', 'Example', {**employer, 'experience.a.end': '2024'})
    assert not check('Current company', 'Example', {**employer, 'experience.b.end': 'Present'})


def test_stale_start_date_and_residence_do_not_establish_future_plans():
    assert not check('Start date', '2024-10-02', {'criteria.start_date': '2024-10-02'})
    assert check('Start date', '2026-08-02', {'criteria.start_date': '2026-08-02'})
    assert not check('Which city and state will you be working from?', 'Salem, OR',
                     {'identity.city': 'Salem', 'identity.state': 'OR'})


def test_address_does_not_disclose_unrequested_city():
    facts = {'identity.state': 'OR', 'identity.country': 'US'}
    assert check('Current State & Country', 'OR, US', facts)
    assert not check('Current State & Country', 'Portland, OR, US', {**facts, 'identity.city': 'Portland'})


def test_multiple_cited_bullets_can_support_one_choice():
    facts = [dict(id=str(i), key='experience.example.bullet', value=value, source='resume')
             for i, value in enumerate(['Managed hospital systems.', 'Improved clinical workflows.'])]
    question = dict(id='q', label='Do you have experience in health tech?', options=['Yes', 'No'], type='single_select')
    proposal = Answer(field_id='q', answer='Yes', fact_ids=['0', '1'], derived=False)
    assert validate_answers(facts, [question], [proposal], date.today())
    question['label'] = 'Do you have experience in aerospace?'
    assert not validate_answers(facts, [question], [proposal], date.today())


def menu(label, options, evidence, *, text='', ids=(), description='', kind='single_select'):
    facts = [dict(id=k, key=k, value=v, source='interview') for k, v in evidence.items()]
    q = dict(id='q', label=label, options=options, type=kind, description=description)
    proposal = Answer(field_id='q', answer=text, fact_ids=list(ids), derived=False)
    return validate_answers(facts, [q], [proposal], date(2026, 1, 1)).get('q')


def test_blank_menu_needs_one_provable_option():
    facts = {'identity.state': 'IA', 'identity.country': 'US'}
    label = 'What timezone are you in?'
    answer = menu(label, ['CT', 'MT'], facts, kind='multi_select')
    assert answer.answer == 'CT'
    assert set(answer.fact_ids) == facts.keys()
    assert not menu(label, ['CT', 'Central'], facts)
    assert not menu(label, ['CT', 'CT'], facts)
    assert not menu(label, ['CT'], {'identity.state': 'IA'})
    assert not menu(label, ['CT'], {**facts, 'identity.state': 'TX'})
    assert not menu(label, ['CT'], facts, description='Where will you move?')
    assert not menu(label, ['CT'], facts, text='CT', ids=['unknown'])
    assert not menu('Have you worked here before?', ['Yes', 'No'], facts)


def test_menu_proof_uses_the_requested_fact_only():
    facts = {'criteria.travel_limit': 10, 'education.a.degree': 'Bachelor of Arts in Finance'}
    travel = 'Are you willing to travel 10-30% of the time?'
    assert menu(travel, ['Yes', 'No'], facts).answer == 'No'
    assert not menu(travel, ['Yes'], facts)
    assert not menu(travel, ['Yes', 'No'], {'criteria.travel_limit': False})
    assert not menu(travel, ['Yes', 'No'], {'criteria.travel_limit': -1})
    assert menu('Field of study', ['Business', 'Arts'], facts).answer == 'Business'
    assert not menu('Field of study', ['Business', 'Arts'], {**facts, 'education.b.degree': 'History'})
    assert not menu('Field of study', ['Business', 'Business & Management'], facts)


def test_residence_requires_the_actual_country_and_respects_exclusions():
    facts = {'identity.state': 'OR', 'identity.country': 'US', 'identity.city': 'Salem'}
    label = 'Please confirm where you are located?.'
    options = ['Oregon (excluding Salem)', 'Other-US']
    assert menu(label, options, facts).answer == 'Other-US'
    assert not menu(label, [options[0], 'Other-us', 'Salem, OR'], facts)
    assert not menu(label, options, {'identity.state': 'OR', 'identity.country': 'US'})
    assert menu('Are you located in the United States?', ['Yes', 'No'], facts, text='Yes', ids=facts)
    assert not menu('Are you located in Canada?', ['Yes', 'No'], facts, text='Yes', ids=facts)


def test_available_month_must_be_the_first_full_month_after_a_current_start_date():
    label = 'When would you be available to start in this role?'
    options = ['January 2026', 'March 2026', 'February 2026']
    facts = {'criteria.start_date': '2026-01-15'}
    assert menu(label, options, facts).answer == 'February 2026'
    assert not menu(label, options, {'criteria.start_date': '2025-12-15'})
    assert not menu(label, options, {'criteria.start_date': '2026-03-15'})
    assert not menu(label, options, {'criteria.start_date': 'soon'})
    assert not menu(label, options, facts, description='You must also relocate')


def test_location_links_only_the_requested_work_arrangement():
    facts = {'identity.city': 'Portland', 'identity.state': 'OR', 'identity.country': 'US',
             'criteria.remote': ['hybrid'], 'criteria.locations': ['Portland, OR', 'San Francisco Bay Area'],
             'application.willing_to_relocate': True}
    hybrid = 'Are you comfortable working in a hybrid format in Portland, OR?'
    move = "If you're not based in the San Francisco area, are you open to relocating?"
    metro = 'Do you live in the San Francisco Bay Area?'

    def propose(label, ids, text='Yes', **changes):
        return menu(label, [], {**facts, **changes}, kind='boolean', text=text, ids=ids)

    preferences = ['criteria.remote', 'criteria.locations']
    relocation = ['application.willing_to_relocate']
    assert 'identity.state' in propose(hybrid, preferences).fact_ids
    assert not propose(hybrid, preferences, **{'criteria.remote': ['remote']})
    assert not propose(hybrid.replace('OR', 'ME'), preferences)
    assert not propose(hybrid + ' Four days a week?', preferences)
    assert 'criteria.locations' in propose(move, relocation).fact_ids
    assert not propose(move, relocation, **{'criteria.locations': ['Portland, OR']})
    assert not propose(move, relocation, **{'application.willing_to_relocate': False})
    assert not propose('Can you commute to the office?', relocation)
    assert not propose('Do you live in or plan to move to the San Francisco Bay Area?', relocation)
    assert 'identity.country' in propose(metro, ['identity.state'], 'No').fact_ids
    assert not propose(metro, ['identity.state'], 'Yes')
    assert not propose(metro, ['identity.state'], 'No', **{'identity.country': 'Canada'})
    assert not propose(metro, ['criteria.remote'], 'No')


def test_completed_education_projects_only_the_verified_degree():
    facts = {'education.a.degree': 'Bachelor of Arts', 'education.a.school': 'Example College',
             'education.a.dates': 'May 2024'}
    label = 'What is your highest level of education completed? Did you receive a degree?'
    assert check(label, 'Bachelor of Arts, Example College, May 2024', facts).answer == 'Bachelor of Arts'
    assert check('Do you have a four year degree?', 'Yes', facts)
    assert not check(label, 'Master of Arts', facts)
    assert not check(label, 'Bachelor of Arts', {**facts, 'education.a.dates': 'May 2029'})
    assert not check(label, 'Bachelor of Arts', {**facts, 'education.b.degree': 'Master of Arts'},
                     ids=list(facts))


def test_availability_keeps_only_the_cited_notice_period():
    facts = {'application.notice_period': '3 weeks', 'criteria.start_date': '2026-02-01'}
    answer = check('Availability', '3 weeks notice, available February 1', facts)
    assert answer.answer == '3 weeks'
    assert answer.fact_ids == ['application.notice_period']
    assert not check('Availability', 'Immediately', facts)
    assert not check('Weekend availability', '3 weeks', facts)


def test_conditional_relocation_requires_evidence_of_living_outside_the_area():
    facts = {'identity.city': 'Oakland', 'identity.state': 'CA', 'identity.country': 'US',
             'criteria.locations': ['San Francisco Bay Area'], 'application.willing_to_relocate': True}
    label = "If you're not based in the San Francisco area, are you open to relocating?"
    assert not menu(label, [], facts, kind='boolean', text='Yes', ids=['application.willing_to_relocate'])


def test_incomplete_or_lower_degree_cannot_establish_highest_completed_degree():
    facts = {'education.a.degree': 'Bachelor of Arts', 'education.a.dates': 'May 2024'}
    assert not check('Do you have a four year degree?', 'Yes',
                     {**facts, 'education.a.degree': 'Bachelor of Arts (incomplete)'})
    label = 'What is your highest level of education completed? Did you receive a degree?'
    assert not check(label, 'Bachelor of Arts', {**facts, 'education.b.degree': 'Master of Arts'},
                     options=['Bachelor of Arts', 'Master of Arts'], ids=list(facts))
