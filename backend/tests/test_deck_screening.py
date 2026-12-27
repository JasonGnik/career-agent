import pytest

from career_agent.ats_consent import human_only
from career_agent.ats_drafting import Answer
from career_agent.ats_schema import ApplicationForm, FormField
from career_agent.deck_answers import ApplyProfile, draft_answers, refresh_profile_answers
from career_agent.store import Store


def prompt(label, options=(), kind=None, **kwargs):
    kind = kind or ('single_select' if options else 'boolean')
    return FormField(id='q', name='q', label=label, type=kind, required=True, raw_type=kind,
                     options=[dict(label=v, value=str(i)) for i, v in enumerate(options)], **kwargs)


def review(field, profile, evidence=None, *, sites=(), previous=None, ai=False):
    form = ApplicationForm(ats='ashby', board='fake', job_id='1', title='Test', apply_url='', source_url='',
                           fields=[field], locations=list(sites))
    answers = {'q': (previous or Answer()).model_dump()}
    job = {'company': 'Example', 'remote_status': 'remote'}
    refresh_profile_answers(form, job, answers, lambda: (profile, ApplyProfile(), evidence or {}), ai=ai)
    return answers['q']


HOME = dict(country='United States', state='WI', city='Madison')


@pytest.mark.parametrize('field,value', [
    (prompt('Which time zone are you in?', ['ET', 'CT', 'PT'], 'multi_select'), ['1']),
    (prompt('Do you live on the East Coast?'), 'No'),
    (prompt('Do you reside in the San Francisco Bay Area?'), 'No'),
    (prompt('Where are you located?', ['Wisconsin (excluding Madison)', 'Other-US']), '1'),
    (prompt('Where are you located?', ['Wisconsin (excluding Milwaukee)', 'Other-US']), '0'),
    (prompt('What city and state will you be working from?', kind='text'), 'Madison, WI'),
    (prompt('Are you comfortable working in a hybrid format based out of Madison, WI?'), 'Yes'),
    (prompt('If you are not currently based in the Phoenix area, are you open to relocating?'), 'Yes'),
    (prompt('Are you willing to travel 20–40% of the time?'), 'No'),
    (prompt('When would you be available to start in this position?', ['June 2028', 'April 2028']), '1'),
])
def test_saved_location_and_preferences(field, value):
    evidence = {'criteria': {'cities': ['Madison, WI', 'Phoenix, AZ'], 'workplace': ['Hybrid']},
                'interview': {'travel.cut_above': 't11_25'}}
    profile = dict(HOME, willing_to_relocate=True, start_date='2028-03-10')
    answer = review(field, profile, evidence)
    assert answer['value'] == value
    assert review(field, {}, previous=Answer.model_validate(answer))['value'] is None


@pytest.mark.parametrize('ai', [True, False])
def test_confirmed_interview_preferences_during_refresh(ai):
    evidence = {'interview': {'employment_types': ['part_time', 'contract'],
                              'work_authorization.status': 'us_permanent_resident'}}
    types = prompt('Which type of employment are you seeking?', ['Full-time', 'Part time'], description='Select...')
    citizen = prompt('Are you currently a US Citizen?', description='<p></p>')
    assert review(citizen, {}, evidence, ai=ai)['value'] == 'No'
    assert not review(citizen, {}, ai=ai)['value']
    assert review(types, {}, evidence, ai=ai)['value'] == '1'
    types = prompt(types.label, ['Full-time', 'Part time', 'Contract'])
    assert not review(types, {}, evidence, ai=ai)['value']
    types.type = 'multi_select'
    assert review(types, {}, evidence, ai=ai)['value'] == ['1', '2']


def test_residence_and_professional_link_sections_only_use_matching_facts():
    profile = dict(HOME, github_url='https://github.com/example-user')
    github = prompt('GitHub', kind='text', section='Links', description='<p>Please provide your GitHub username.</p>')
    country = prompt('What country are you based in?', kind='text', section='Location')
    assert review(country, profile)['value'] == 'United States'
    assert review(github, profile)['value'] == 'example-user'
    assert not review(github, dict(profile, github_url='https://github.com/example/project'))['value']
    assert not review(github.model_copy(update={'section': 'Reference'}), profile)['value']
    assert not review(country.model_copy(update={'section': 'Job location'}), profile)['value']


def test_current_time_zone_descriptions_and_american_time_zones():
    zone = prompt('Time Zone', ['CT', 'ET'], description='<p>What is your current time zone?</p>')
    based = prompt('Are you based in a US or equivalent timezone?', section='Location')
    assert review(zone, HOME)['value'] == '0'
    assert review(based, HOME)['value'] == 'Yes'
    assert not review(based, {'country': 'United Kingdom'})['value']
    zone.description = 'What is your preferred time zone?'
    assert not review(zone, HOME)['value']


def test_do_not_guess_from_ambiguous_or_missing_preferences():
    assert not review(prompt('Current time zone', ['ET', 'CT']), dict(HOME, state='IN'))['value']
    assert not review(prompt('Are you open to relocating to Boston?'), dict(HOME, willing_to_relocate=True))['value']
    assert not review(prompt('Are you willing to travel 10-20% overnight?'), HOME,
                      {'interview': {'travel.cut_above': 't11_25'}})['value']
    assert not review(prompt('When are you available to start?', ['May 2028']), {'start_date': '2028-06-01'})['value']
    assert not review(prompt('What time zone are you in?', ['CT'], section='Reference'), HOME)['value']


def test_single_intended_work_country_must_be_an_advertised_site(tmp_path):
    profile = dict(work_countries=['United States'], work_authorization={'United States': True},
                   visa_sponsorship={'United States': False})
    sites = ['Boston', 'Toronto']
    for question, expected in [('Are you authorized to work in the country where you are applying for this role?', 'Yes'),
                               ('Will you now or in the future need sponsorship in this location?', 'No')]:
        field = prompt(question)
        form = ApplicationForm(ats='ashby', board='fake', job_id='1', title='Test', apply_url='', source_url='',
                               fields=[field], locations=sites)
        new, _ = draft_answers(Store(tmp_path), 'example', form, {'company': 'Example'}, profile, {}, ApplyProfile())
        assert new['q'].value == expected
        assert review(field, profile, sites=sites)['value'] == expected
        for countries in ([], ['United States', 'Canada'], ['Japan']):
            assert not review(field, dict(profile, work_countries=countries), sites=sites)['value']


def fact(key, value):
    return dict(id=key, key=key, value=value, quote=value, confidence=1, status='active')


def test_school_and_major_use_unique_matching_option():
    evidence = {'education': [fact('education.example.school', 'Example University, XY | College of Business'),
                              fact('education.example.degree', 'BS in Management Information Systems, Minor in French')]}
    school = prompt('Please select your university or college:', ['Example University', 'Example University - East'])
    assert review(school, {}, evidence)['value'] == '0'
    major = prompt('Field of study', ['Life Sciences', 'Business & Management'])
    assert review(major, {}, evidence)['value'] == '1'


def test_existing_restrictions_do_not_authorize_signing_or_decide_an_agreements_effect():
    label = ('Are you subject to any agreement with a former employer (such as a non-compete agreement) '
             'that may limit your ability to perform the duties of this position?')
    assert review(prompt(label), {'has_restrictive_agreement': False})['value'] == 'No'
    assert not review(prompt(label), {'has_restrictive_agreement': True})['value']
    assert human_only(prompt(label, description='I consent to data collection.'))


@pytest.mark.parametrize('field,value', [
    (prompt('Have you led implementation projects for clients?'), 'Yes'),
    (prompt('Do you have experience in health tech or healthcare operations?'), 'Yes'),
    (prompt('What kind of implementations have you managed?', ['Hardware', 'Software / SaaS implementations']), '1'),
    (prompt('Do you have startup or agency experience?', ['Agency', 'Start up'], 'multi_select'), ['1']),
])
def test_documented_experience_is_cited_and_does_not_imply_duration(field, value):
    evidence = {'experience': [fact('experience.role.bullet.1', 'Led a software implementation across ten hospitals.')],
                'work_history': [fact('experience.company.title', 'Co-Founder')]}
    answer = review(field, {}, evidence)
    assert answer['value'] == value and answer['evidence']
    assert not review(field, {})['value']
    assert not review(prompt('Do you have 3 years of experience in health tech?'), {}, evidence)['value']


def test_section_country_is_stable_after_refresh():
    field = prompt('Will you now or in the future require sponsorship for work authorization?',
                   section='Work Authorization - USA')
    profile = {'visa_sponsorship': {'United States': False}}
    first = review(field, profile)
    assert first['value'] == 'No'
    assert review(field, profile, previous=Answer.model_validate(first)) == first
    assert not review(field, {}, previous=Answer.model_validate(first))['value']


def test_later_start_cohort_requires_review_even_with_a_verified_start_date():
    field = prompt('When would you be available to start in this role?', ['April 2029'])
    form = ApplicationForm(ats='lever', board='fixture', job_id='1', title='Test', apply_url='', source_url='',
                           fields=[field])
    for ai in (False, True):
        answers = {'q': Answer().model_dump()}
        refresh_profile_answers(form, {'company': 'Example'}, answers,
                                lambda: ({'start_date': '2028-12-29'}, ApplyProfile(), {}), ai=ai)
        assert answers['q']['value'] == '0'
        assert answers['q']['needs_review']
        assert '2028-12-29' in answers['q']['reason']


@pytest.mark.parametrize('label, expected', [
    ('Do you require any form of authorization to work legally in the United States?', 'No'),
    ('Do you require authorization to work in the United States?', 'No'),
    ('Will you need any work authorisation to work in the US?', 'No'),
    ('Do you now, or will you in the future, require work authorization to work in the U.S.?', 'No'),
    ('Are you authorized to work in the United States?', 'Yes'),
])
@pytest.mark.parametrize('options', [(), ('No', 'Yes')])
def test_us_citizen_authorization_drafts(label, expected, options):
    field = prompt(label, options, description='Select...' if options else '')
    profile = {'work_authorization': {'United States': True}}
    evidence = {'interview': {'work_authorization.status': 'us_citizen'}}
    value = str(options.index(expected)) if options else expected
    previous = Answer(value='1' if options else 'Yes', source='review draft')
    for stored in (None, previous):
        assert review(field, profile, evidence, sites=['United States'], previous=stored)['value'] == value
    previous.source = 'job_answer'
    assert review(field, profile, evidence, sites=['United States'], previous=previous)['value'] == previous.value


@pytest.mark.parametrize('prefix', ['(a)', '1)'])
def test_citizenship_menus_require_citizenship_not_permission_to_work(prefix):
    field = prompt('Citizenship Status', [
        'Other', f'{prefix} U.S. citizen or national of the United States', 'U.S. lawful permanent resident'])
    profile = {'work_authorization': {'United States': True}, 'visa_sponsorship': {'United States': False}}
    assert review(field, profile)['value'] is None
    for value, expected in [('us_citizen', '1'), ('us_permanent_resident', '2')]:
        assert review(field, profile, {'interview': {'work_authorization.status': value}})['value'] == expected


@pytest.mark.parametrize('kind', ['single_select', 'multi_select'])
def test_active_clearance_and_history_are_distinct(kind):
    level = prompt('Active Security Clearance(s)', ['Secret', 'Expired Clearance', 'Never held a clearance'], kind)
    inactive = {'interview': {'clearance.held': 'none'}}
    assert review(level, {}, inactive)['value'] is None
    never = {'answer_preferences': {'ever_held_clearance': False}}
    assert review(level, never, inactive)['value'] == ('2' if kind == 'single_select' else ['2'])
    assert review(level, never, {'interview': {'clearance.held': 'secret'}})['value'] is None
    assert review(level, {}, {'interview': {'clearance.held': 'secret'}})['value'] == (
        '0' if kind == 'single_select' else ['0'])
    specific = prompt('Do you currently hold an active Top Secret/SCI clearance?', ['Yes', 'No'])
    assert review(specific, {}, inactive)['value'] == '1'
    assert review(specific, {}, {'interview': {'clearance.held': 'secret'}})['value'] is None


@pytest.mark.parametrize('description,expected', [
    ('An active security clearance is required.', True),
    ('Must hold active Top Secret clearance.', True),
    ('Must be willing to obtain an active security clearance.', False),
    ('No active security clearance required.', False),
    ('Active security clearance preferred.', False),
])
def test_active_clearance_warning_distinguishes_required_and_optional(description, expected):
    from career_agent.apply_deck import complete_review

    form = ApplicationForm(ats='ashby', board='fake', job_id='1', title='Test', apply_url='', source_url='',
                           fields=[prompt('Do you meet all requirements?')])
    card = dict(answers={'q': Answer().model_dump()}, flags=[])
    job = dict(company='Example', description=description)
    complete_review(form, card, job, None, False)
    complete_review(form, card, job, None, False)
    assert card['answers']['q']['value'] is None
    assert len(card['flags']) == int(expected)
    if expected:
        assert 'dealbreaker' in card['flags'][0] and 'active security clearance' in card['flags'][0]


def test_status_dates_are_requested_separately_and_only_confirmed_status_is_drafted():
    field = prompt('List each country where you hold citizenship or permanent residence '
                   'and the date you acquired that status.', kind='textarea')
    citizen = {'interview': {'work_authorization.status': 'us_citizen'}}
    resident = {'interview': {'work_authorization.status': 'us_permanent_resident'}}
    previous = Answer(value='Citizen since birth', source='required draft')
    draft = review(field, {}, citizen, previous=previous)
    assert draft['value'] == 'United States (citizen)'
    assert draft['needs_review'] and 'date' in draft['reason'] and 'other' in draft['reason']
    cached = Answer.model_validate(draft)
    assert review(field, {}, resident, previous=cached)['value'] == 'United States (permanent resident)'
    assert not review(field, {}, previous=cached)['value']
    edit = Answer(value='Applicant edit', source='job_answer')
    assert review(field, {}, citizen, previous=edit)['value'] == edit.value


def test_status_dates_with_conflicting_facts_stay_out_of_model_drafts():
    from career_agent.apply_deck import complete_review, draft_questions

    field = prompt('List your countries of citizenship or permanent residence and the date you obtained each status.',
                   kind='text')
    form = ApplicationForm(ats='lever', board='fake', job_id='1', title='Test', apply_url='', source_url='',
                           fields=[field])
    evidence = dict(interview={'work_authorization.status': 'us_citizen'}, draft_required=True,
                    disclosures={}, rule_rows=[])
    for conflict in (dict(work_authorization={'US': False, 'United States': True}),
                     dict(answers={'Are you currently a citizen of the United States?': 'No'})):
        profile = dict(conflict, answer_preferences={})
        candidate = profile, ApplyProfile(), evidence
        card = dict(job={'company': 'Example'}, answers={'q': review(field, profile, evidence)})
        assert not draft_questions(form, card, candidate)
        complete_review(form, card, card['job'], candidate, False)
        assert not card['answers']['q']['value'] and 'date' in card['answers']['q']['reason']
