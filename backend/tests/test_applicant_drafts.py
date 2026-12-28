import pytest

from career_agent.ats_drafting import draft_form
from career_agent.ats_schema import ApplicationForm, FormField
from career_agent.deck_profile_answers import start_date_answer


def question(label, kind='text', **kwargs):
    return FormField(id='a', name='a', label=label, type=kind, raw_type=kind, required=True, **kwargs)


def proposed(field, **facts):
    form = ApplicationForm(ats='ashby', board='example', job_id='a', title='Role',
                           apply_url='', source_url='', fields=[field])
    return draft_form(form, facts, {}).answers[field.id]


@pytest.mark.parametrize('section', [
    'Example Application Form', 'General Application Questions', 'Standard Application Questions',
    'Please answer thoroughly for consideration',
])
def test_applicant_sections_accept_contact_facts(section):
    assert proposed(question('Phone / WhatsApp', 'phone', section=section), phone='5550100').value == '5550100'
    assert proposed(question('Current Company', section=section), current_company='Acme').value == 'Acme'


@pytest.mark.parametrize('section', ['Example Application Questions', 'Thank you for your interest in joining us at Example'])
def test_applicant_location_and_profile_in_branded_sections(section):
    url = 'https://www.linkedin.com/in/example'
    assert proposed(question('Where are you located?', section=section), location='Salem, OR').value == 'Salem, OR'
    assert proposed(question('What city do you live in?', section=section), city='Salem').value == 'Salem'
    assert proposed(question('Please share your LinkedIn profile URL:', section=section), linkedin_url=url).value == url


@pytest.mark.parametrize('section', ['Supervisor Application Questions', 'Employee Referral Application Questions',
                                     'Previous Employment Application Questions', 'Conflict of Interest Application Questions'])
def test_other_sections_do_not_receive_applicant_contact_details(section):
    assert proposed(question('What city do you live in?', section=section), city='Salem').value is None
    assert proposed(question('Name', section=section), first_name='Example', last_name='Applicant').value is None


@pytest.mark.parametrize('section', ['Application Questions', 'Example Application Questions'])
def test_applicant_heading_with_reference_in_description(section):
    field = question('Share your LinkedIn URL', section=section, description='Enter this for your reference.')
    assert proposed(field, linkedin_url='https://www.linkedin.com/in/example').value is None


def test_profile_answer_aliases_and_context():
    assert proposed(question('Most Recent Employer'), recent_company='Acme').value == 'Acme'
    assert proposed(question('Zipcode'), postal_code='01234').value == '01234'
    assert proposed(question('What is the zip code of your primary residence?'), postal_code='01234').value == '01234'
    assert proposed(question('Which state, province, or region do you currently live in?', 'location'),
                    state='OR').value == 'OR'
    label = 'Please provide your city and state of residence'
    assert proposed(question(label, description=f'<p>{label}</p>'), city='Salem', state='OR').value == 'Salem, OR'
    url = 'https://www.linkedin.com/in/example'
    assert proposed(question('LinkedIn profile or website link', 'url'), linkedin_url=url).value == url
    timeline = question('When are you looking to start a new role?', 'textarea')
    assert start_date_answer(timeline, timeline.label.lower().rstrip('?'), {'start_date': '2028-01-01'}).value == '2028-01-01'


def test_contact_facts_exclude_conflicting_or_other_person_prompts():
    assert proposed(question('Phone / WhatsApp', 'phone', section='Reference Application Form'),
                    phone='5550100').value is None
    assert proposed(question('Most Recent Employer', section='Spouse'), recent_company='Acme').value is None
    assert proposed(question('Zipcode'), postal_code='01234', answers={'Postal code': '12345'}).value is None
    assert proposed(question('Location', 'location', description='Provide your tax residency.'),
                    location='Salem, OR').value is None
