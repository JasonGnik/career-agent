"""Required questions nothing else answers get a flagged draft that claims nothing new."""
import pytest

from career_agent.apply_deck import complete_review, missing
from career_agent.ats_drafting import Answer
from career_agent.ats_schema import ApplicationForm, FormField
from career_agent.deck_answers import ApplyProfile

INTERVIEWED = {'degree.held': 'bachelor', 'clearance.held': 'none', 'work_authorization.status': 'us_citizen'}


def question(label, *labels, kind='single_select', survey=False, section='Application'):
    options = [dict(label=text, value=str(n)) for n, text in enumerate(labels)]
    return FormField(id='q', name='q', type=kind, raw_type=kind, label=label, options=options,
                     required=True, survey=survey, section=section)


def review(field, *, interview=INTERVIEWED, eeo=None, rows=(), preferences=None):
    form = ApplicationForm(ats='greenhouse', board='sample', job_id='1', title='Analyst',
                           apply_url='', source_url='', fields=[field])
    answers = {field.id: Answer().model_dump()}
    profile = dict(answer_preferences=preferences or {}, visa_sponsorship={'United States': False})
    evidence = dict(disclosures=eeo or {}, rule_rows=list(rows), interview=interview)
    complete_review(form, dict(answers=answers), dict(company='Example', title='Analyst'),
                    (profile, ApplyProfile(), evidence), applied=False)
    answer = answers[field.id]
    labels = {o.value: o.label for o in field.options}
    value = answer['value']
    if isinstance(value, list):
        value = [labels[v] for v in value]
    return labels.get(value, value) if not isinstance(value, list) else value, answer, missing(form, answers)


def test_unmatched_skill_requires_opt_in_and_never_overrides_related_evidence():
    field = question('Are you familiar with textile processing?', 'No', 'Yes', section='Qualifications')
    preferences = {'draft_unverified': True}
    assert not review(field)[0]
    assert not review(field, preferences=preferences, interview={})[0]
    value, answer, blanks = review(field, preferences=preferences)
    assert value == 'No' and answer['needs_review'] and not blanks
    rows = [dict(key='skills.line', value='Textile production')]
    assert review(field, preferences=preferences, rows=rows)[0] != 'No'
    for prompt in ['Do you have experience without supervision?', 'Do you have a license?']:
        assert review(question(prompt, 'Yes', 'No'), preferences=preferences)[0] != 'No'


@pytest.mark.parametrize('field, expected', [
    (question('ACT Score', 'Did not take/Do not recall', '36 out of 36'), 'Did not take/Do not recall'),
    (question('Active Security Clearance(s)', 'Secret', 'Never held a clearance', kind='multi_select'),
     ['Never held a clearance']),
    (question('Can you perform all of the essential functions of this role with or without reasonable '
              'accommodations?', 'Yes', 'No'), 'Yes'),
    (question('Are you over the age of 18?', 'Yes', 'No'), 'Yes'),
    (question('Is your advisor supportive of you taking on a residency?', 'Yes', 'No'), 'No'),
    (question('Do you currently hold any active directorships or board memberships?', 'Yes', 'No'), 'No'),
    (question('Have you ever been separated from a previous employer under disciplinary action?', 'Yes', 'No'), 'No'),
    (question('List any aliases you have used or indicate N/A.', kind='text'), 'N/A'),
    (question('Certification and Consent:', 'Yes, I acknowledge and consent to the statements below.'),
     'Yes, I acknowledge and consent to the statements below.'),
    (question('Agreement', 'I have read and acknowledge the terms.', kind='multi_select'),
     ['I have read and acknowledge the terms.']),
    (question('Do you now or will you in the future require immigration sponsorship to work at Example?', 'Yes', 'No'),
     'No'),
])
def test_required_question_gets_a_flagged_draft(field, expected):
    value, answer, blanks = review(field, eeo={'disability': 'No, I have never had a disability'})
    assert value == expected
    assert answer['needs_review'] and answer['reason']
    assert not blanks


@pytest.mark.parametrize('field', [
    question('Which best describes your virology focus?', 'Arbovirology', 'Viral immunology'),
    question('Which security clearance do you hold?', 'Secret', 'Top Secret'),
    question('Do you require sponsorship to work in this location?', 'Yes', 'No'),
])
def test_no_honest_choice_stays_blank(field):
    value, answer, blanks = review(field)
    assert value is None and answer['needs_review'] and blanks


@pytest.mark.parametrize('label', ['Are you over the age of 18?', 'ACT Score', 'Active Security Clearance(s)'])
def test_nothing_is_assumed_before_the_interview(label):
    value, _, blanks = review(question(label, 'Yes', 'No', 'None', 'Did not take'), interview={})
    assert value is None and blanks


@pytest.mark.parametrize('rows, expected', [
    ((), 'I am not a veteran'),
    ([dict(key='experience.one.title', value='Sergeant, US Army')], "I don't wish to answer"),
])
def test_veteran_answer_follows_the_interview_and_resume(rows, expected):
    field = question('Are you a veteran or active member of the United States Armed Forces?',
                     'I am a veteran', 'I am not a veteran', "I don't wish to answer")
    value, answer, _ = review(field, eeo={'veteran': 'Not a protected veteran'}, rows=rows)
    assert value == expected and answer['needs_review']


def test_self_identification_survey_uses_the_no_service_veteran_answer():
    field = question('Veteran status', 'I am a veteran', 'I am not a veteran', "I don't wish to answer", survey=True)
    value, answer, _ = review(field, eeo={'veteran': 'Not a protected veteran'})
    assert value == 'I am not a veteran' and answer['needs_review']


def test_hispanic_interview_answer_matches_latinx():
    field = question('I identify my ethnicity as (mark all that apply):', 'East Asian', 'Latinx',
                     'I prefer not to say', kind='multi_select', survey=True)
    value, _, _ = review(field, eeo={'ethnicity': 'Hispanic or Latino'})
    assert value == ['Latinx']


@pytest.mark.parametrize('field, expected', [
    (question('How often do you use coding tools (Cursor, Copilot)?', 'Often', 'Not yet'), 'Not yet'),
    (question('How many years of startup experience do you have?', 'None', '1–2'), 'None'),
    (question('Select all professional organizations in which you are a member.',
              'NONE', 'ABC - Association of Builders', kind='multi_select'), ['NONE']),
    (question('Which tools have you used?', 'RStudio', 'Tableau', 'None of the above',
              kind='multi_select'), ['None of the above']),
])
def test_unmatched_experience_menu_drafts_explicit_none_for_review(field, expected):
    rows = [dict(key='experience.a.bullet.1', value='Managed hotel bookings.')]
    value, answer, blanks = review(field, rows=rows)
    assert value == expected and not blanks
    assert answer['needs_review'] and answer['reason']


def test_no_absence_inferred_over_related_evidence_or_outside_experience():
    rows = [dict(key='experience.a.bullet.1', value='Created Tableau reports for sales.')]
    for field in (question('How many years of experience do you have with reporting?', 'None', '1–2'),
                  question('Which tools have you used?', 'Tableau / Looker', 'None', kind='multi_select'),
                  question('Which tools have you used?', 'Excel', 'None', 'None of the above', kind='multi_select'),
                  question('Which licenses will you need?', 'None', 'Driver')):
        assert review(field, rows=rows)[0] is None


@pytest.mark.parametrize('fact', ['Software Engineer', 'ASCE', 'American Society of Civil Engineers', 'Consultant CTA+',
                                  'Licensed Professional Engineer', 'PE', 'Civil engineering license'])
def test_credential_menus_distinguish_job_titles_from_designations(fact):
    field = question('Which licenses and certifications do you currently hold?',
                     'None', 'PE - Professional Engineer', 'ASCE - American Society of Civil Engineers',
                     'CTA+ - CompTIA A+ Certification',
                     kind='multi_select')
    rows = [dict(key='experience.a.bullet.1', value='Built services.'), dict(key='experience.a.title', value=fact)]
    value, answer, _ = review(field, rows=rows)
    if fact == 'Software Engineer':
        assert value == ['None'] and answer['needs_review']
    else:
        assert value != ['None']


def test_batch_only_receives_questions_unresolved_by_the_review_rules():
    from career_agent.apply_deck import draft_questions

    tools = question('Which tools have you used?', 'Snowflake', 'Tableau', 'None of the above', kind='multi_select')
    story = question('Why this team?', kind='textarea').model_copy(update={'id': 'story'})
    form = ApplicationForm(ats='greenhouse', board='sample', job_id='1', title='Analyst',
                           apply_url='', source_url='', fields=[tools, story])
    card = dict(job=dict(company='Example', title='Analyst'),
                answers={field.id: Answer().model_dump() for field in form.fields})
    facts = dict(draft_required=True, interview=INTERVIEWED, disclosures={},
                 rule_rows=[dict(key='experience.a.bullet.1', value='Wrote SQL queries.')])
    candidate = dict(answer_preferences={}), ApplyProfile(), facts
    assert draft_questions(form, card, candidate) == [story]
    complete_review(form, card, card['job'], candidate, False)
    assert card['answers'][tools.id]['value'] == [tools.options[-1].value]
    assert card['answers'][tools.id]['needs_review']


def test_broad_experience_choice_uses_a_unique_job_title_match():
    field = question('What type of implementations have you primarily managed?',
                     'Software / SaaS implementations', 'Hardware / device implementations', 'Internal projects only')
    rows = [dict(key='experience.a.title', value='Software Engineer', quote='Software Engineer')]
    value, answer, _ = review(field, rows=rows, preferences={'draft_unverified': True})
    assert value == 'Software / SaaS implementations'
    assert answer['needs_review'] and answer['evidence'][0]['quote'] == 'Software Engineer'
    rows.append(dict(key='experience.b.title', value='Hardware Engineer'))
    assert review(field, rows=rows, preferences={'draft_unverified': True})[0] is None


def test_mixed_batch_keeps_cited_work_and_asks_for_confirmation():
    from career_agent.apply_deck import draft_questions

    work = question('What is the most exceptional thing you have done that nobody asked you to do?', kind='textarea')
    other = question('What would you like to learn here?', kind='textarea').model_copy(update={'id': 'other'})
    reflection = question('What has been your favorite project or proudest accomplishment? Why?',
                          kind='textarea').model_copy(update={'id': 'reflection'})
    form = ApplicationForm(ats='greenhouse', board='sample', job_id='1', title='Analyst',
                           apply_url='', source_url='', fields=[work, other, reflection])
    quote = 'Built a scheduler and reduced delays for dispatchers.'
    row = dict(id='a', key='experience.a.bullet.1', status='active', confidence=1, value=quote, quote=quote)
    candidate = (dict(answer_preferences={}), ApplyProfile(),
                 dict(draft_required=True, experience=[row], rule_rows=[row], interview=INTERVIEWED, disclosures={}))
    job = dict(company='Example', title=form.title)
    card = dict(job=job, answers={f.id: Answer().model_dump() for f in form.fields})
    assert draft_questions(form, card, candidate) == [other, reflection]
    complete_review(form, card, job, candidate, False)
    answer = card['answers'][work.id]
    assert answer['value'] == 'I built a scheduler and reduced delays for dispatchers.'
    assert answer['needs_review'] and 'initiative' in answer['reason']


@pytest.mark.parametrize('label,key', [('GitHub profile', 'github_url'), ('LinkedIn profile', 'linkedin_url'),
                                       ('portfolio', 'portfolio_url'), ('personal website', 'website')])
def test_link_presence_requires_the_matching_saved_link(label, key):
    from datetime import date
    from career_agent.review_drafts import review_draft

    field = question(f'Do you have a {label}?', 'No', 'Yes')
    profile = dict(answer_preferences=dict(draft_unverified=True))
    assert not review_draft(field, profile, [], date.today(), 'other')
    profile[key] = 'https://example.invalid/profile'
    answer = review_draft(field, profile, [], date.today(), 'other')
    assert answer.value == '1' and answer.needs_review


def test_required_text_experience_draft_checks_for_related_work_before_suggesting_no():
    field = question('Do you have experience using Trello tools in a project management capacity? If so, describe.',
                     kind='text')
    rows = [dict(key='experience.a.bullet.1', value='Built Python services and updated databases.')]
    value, answer, _ = review(field, rows=rows, preferences={'draft_unverified': True})
    assert value == 'No' and answer['needs_review']
    essay = question('Do you have experience using Trello, and how would you manage a backlog?', kind='textarea')
    assert review(essay, rows=rows, preferences={'draft_unverified': True})[0] != 'No'
    rows.append(dict(key='skills.1', value='Trello'))
    assert review(field, rows=rows, preferences={'draft_unverified': True})[0] != 'No'


def test_selected_job_board_resolves_required_detail_before_batch():
    from career_agent.apply_deck import draft_questions

    source = question('How did you hear about Example?', 'Online job board (specify below)', 'Referral', kind='multi_select')
    detail = question('Please share additional detail for each option you selected above', kind='text').model_copy(
        update={'id': 'detail'})
    essay = question('What would you like to learn here?', kind='textarea').model_copy(update={'id': 'essay'})
    form = ApplicationForm(ats='greenhouse', board='sample', job_id='1', title='Analyst',
                           apply_url='', source_url='', fields=[source, detail, essay])
    candidate = (dict(answer_preferences={}), ApplyProfile(),
                 dict(draft_required=True, interview=INTERVIEWED, rule_rows=[], disclosures={}))
    card = dict(job=dict(company='Example', title=form.title), answers={f.id: Answer().model_dump() for f in form.fields})
    assert draft_questions(form, card, candidate) == [essay]
    complete_review(form, card, card['job'], candidate, False)
    assert card['answers']['detail']['value'] == 'Indeed'
    assert card['answers']['detail']['needs_review']


def test_ai_use_proposal_needs_a_neutral_option_and_no_matching_experience():
    unused = 'I do not use AI tools for my work, but I am not against it.'
    question_text = 'Which statement describes how you use AI tools today?'
    field = question(question_text, 'I am opposed to using AI tools.', unused, 'I have experimented with AI tools.')
    work = dict(key='experience.1.bullet.1', value='Built services in Python.')
    value, proposal, blanks = review(field, rows=[work])
    assert value == unused and proposal['needs_review'] and not blanks
    assert not review(question(question_text, 'I am opposed to using AI tools.', 'I use them daily.'), rows=[work])[0]
    coding = question('How often do you use AI coding tools?', 'Daily', 'Sometimes', 'Not yet')
    assert review(coding, rows=[work])[0] == 'Not yet'
    db = dict(work, value='Designed cursor pagination for database queries.')
    assert review(coding, rows=[db])[0] == 'Not yet'
    for tool in ('GitHub Copilot', 'Cursor', 'Claude', 'an LLM', 'DeepSeek', 'a multimodal model'):
        evidence = dict(work, value=f'Used {tool} to write tests.')
        assert not review(coding, rows=[evidence])[0]
        assert not review(field, rows=[evidence])[0]


def test_ai_experience_default_only_answers_past_or_current_use():
    work = dict(key='experience.1.bullet.1', value='Built services in Python.')
    for prompt in ('How would you use AI tools in this job?', 'Which teams use AI tools at work?'):
        assert not review(question(prompt, 'Not yet', 'Sometimes'), rows=[work])[0]


@pytest.mark.parametrize('label, hint, source, prior, expected', [
    ('What is your monthly salary expectation? (USD Dollars)', '', '', None, '6666.67'),
    ('Monthly salary expectations', 'USD', 'required draft', '80000', '6666.67'),
    ('Expected salary per month in USD', 'Digits only', '', None, '6667'),
    ('Expected monthly salary in CAD', '', '', None, None),
    ('Current monthly salary in USD', '', '', None, None),
    ('Desired monthly salary in USD', 'Enter in EUR', '', None, None),
    ('Monthly salary expectation (USD)', '', 'job_answer', '7000', '7000'),
    ('Monthly salary expectation (USD)', '', 'standard answer', '7200', '7200'),
])
def test_monthly_quote_uses_annual_expectation_and_preserves_edits(label, hint, source, prior, expected):
    from career_agent.apply_deck import draft_questions

    field = question(label, kind='text').model_copy(update={'description': hint})
    form = ApplicationForm(ats='lever', board='sample', job_id='1', title='Analyst',
                           apply_url='', source_url='', fields=[field])
    profile = dict(answer_preferences={}, salary_expectation=dict(amount=80000, currency='USD'))
    candidate = profile, ApplyProfile(), dict(draft_required=True, disclosures={}, rule_rows=[])
    card = dict(job=dict(company='Example'), answers={'q': Answer(value=prior, source=source).model_dump()})
    if expected:
        assert not draft_questions(form, card, candidate)
    complete_review(form, card, card['job'], candidate, False)
    answer = card['answers']['q']
    assert answer['value'] == expected
    if expected != prior:
        assert answer['needs_review']
