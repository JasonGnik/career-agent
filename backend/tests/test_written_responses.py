from types import SimpleNamespace

from career_agent.review_examples import interest
from career_agent.deck_written import written_drafts
from test_deck_written import field, profile


def answer(prompt, candidate, **posting):
    form = SimpleNamespace(fields=[field('q', prompt)])
    job = {'company': 'Example', **posting}
    result = written_drafts(form, job, {'q': {}}, candidate)
    if result:
        assert result['q']['needs_review']
        return result['q']['value']


def test_only_propose_locations_and_dates_that_are_on_file():
    candidate = profile('Managed operations at a local store.', 'Analyst')
    work = 'Your current location (city, state, and country) where you will be working from in this role'
    dates = 'When are you available to start and end this internship?'
    assert answer(work, candidate) is None
    assert answer(dates, candidate) is None
    candidate[0].update(start_date='2028-02-01', city='Salem', state='OR', country='United States')
    assert answer(work, candidate) == 'Salem, OR, United States'
    assert '2028-02-01' in answer(dates, candidate)
    assert answer('What is your seniority level for this role?', candidate, title='Junior Analyst') == 'Junior'


def test_technical_examples_distinguish_training_from_production():
    candidate = profile('Trained a support agent to identify duplicate invoices.', 'Engineer')
    prompt = 'Describe the last agent you shipped to production.'
    assert 'can’t claim a production rollout' in answer(prompt, candidate)
    assert 'duplicate invoices' in answer('What decision about an agent would you reverse?', candidate)
    assert 'production framework' in answer('Which agent frameworks have you used in production?', candidate)
    assert answer('Describe the agent you built. Do not use AI.', candidate) is None
    assert answer('Describe your agent certification.', candidate) == (
        'Could we discuss the certification requirements for this role?')


def test_sector_questions_use_relevant_experience_or_explain_the_gap():
    candidate = profile('Led project planning across three hospitals.', 'Coordinator')
    assert 'outside the defense sector' in answer('Describe your work in the defense sector.', candidate)
    assert 'hospitals' in answer('What experience makes this mission matter to you?', candidate)
    buyer = profile('Managed contracts for a regional utility.', 'Buyer')
    assert 'regional utility' in answer('Have you reviewed drawings and contractor submittals?', buyer)
    prompt = 'Which assay data have you analyzed?'
    assert 'don’t have' in answer(prompt, candidate)
    specialist = profile('Analyzed patient assay data for a longitudinal study.', 'Scientist')
    assert 'longitudinal study' in answer(prompt, specialist)


def test_product_improvement_is_a_proposal_based_on_the_posting():
    candidate = profile('Designed dashboards for the service team.', 'Engineer')
    prompt = 'Pick one product to improve. What would you change?'
    assert 'research platform' in answer(prompt, candidate, description='We build a research platform.')
    assert 'Bright Studio' in answer(prompt, candidate, description='We build Bright Studio, a graphics editor.')
    assert answer(prompt, candidate, description='No product named.') is None


def test_research_finding_is_not_a_job_duty():
    assert interest('Research shows that some groups hesitate.', 'Example', 'I organized groups.') is None


def test_source_details_respect_conditional_instructions():
    from career_agent.deck_written import follow_up
    prompt = 'if you selected referral or other, please specify here otherwise type "n/a"'
    parent = SimpleNamespace(label='How did you hear about us?', options=[])
    assert follow_up(prompt, parent, 'LinkedIn', True, {}).value == 'N/A'
    assert follow_up('Please specify', parent, 'LinkedIn', True, {}).value == 'LinkedIn job posting'


def test_unrequested_work_excludes_assigned_examples():
    from career_agent.deck_writing import narrative_issue
    question = 'What is a project you did that nobody asked for?'
    assert narrative_issue(question, 'I fixed a report.', ['Brought in to fix a report.'])
    assert not narrative_issue(question, 'I started a project.', ['Started a project.'])


def test_match_a_product_to_results_from_the_same_founder_role():
    candidate = profile('Built an app that tracks reading time.', 'Founder')
    rows = candidate[2]['experience']
    rows.append(dict(rows[0], id='2', key='experience.a.bullet.2', quote='Grew it to 200 users.', value='Grew it to 200 users.'))
    candidate[2]['rule_rows'] = [*rows, dict(key='experience.a.title', value='Founder')]
    prompt = 'Describe a product you took from idea to launch.'
    assert '200 users' in answer(prompt, candidate)
    rows[-1]['key'] = 'experience.b.bullet.2'
    assert '200 users' not in (answer(prompt, candidate) or '')


def test_explicit_no_experience_instruction_precedes_related_work():
    from career_agent.review_examples import review_examples
    question = field('q', 'Describe your experience using Salesforce. If none, please type "N/A".')
    job = dict(company='Studio', description='Build a CRM.')
    candidate = profile('Built a dashboard for customer records.', 'Analyst')
    draft = review_examples(job, [question], candidate[2]['experience'])['q']
    assert draft.value == 'N/A' and draft.needs_review
    candidate = profile('Built a dashboard in Salesforce for customer records.', 'Analyst')
    assert 'Salesforce' in review_examples(job, [question], candidate[2]['experience'])['q'].value


def test_accomplishment_draft_cites_an_outcome_without_inventing_initiative():
    prompt = 'What is the most exceptional thing you have done that nobody asked you to do?'
    quote = 'Built a scheduler and reduced delays for dispatchers.'
    candidate = profile(quote, 'Engineer')
    form = SimpleNamespace(fields=[field('q', prompt)])
    answers = written_drafts(form, {'company': 'Example'}, {'q': {}}, candidate)
    result = answers['q']
    assert result['value'] == 'I built a scheduler and reduced delays for dispatchers.'
    assert result['needs_review'] and 'initiative' in result['reason']
    assert result['evidence'][0]['quote'] == quote
    assert not answer(prompt, profile('I was assigned to a team that reduced delays.', 'Engineer'))
    assert not answer(prompt + ' Do not use AI.', candidate)
    assert not answer(prompt, profile('Managed a team of six dispatchers.', 'Manager'))
    assert not answer('What exceptional work have you done in fundraising?', candidate)
    assert 'scheduler' in answer('What exceptional work have you done for dispatchers?', candidate)
