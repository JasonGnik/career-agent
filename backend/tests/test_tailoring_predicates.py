"""An instrument, actor, cause or outcome must survive a change in sentence shape."""
import pytest

from career_agent.tailoring_claims import first_person_action
from career_agent.tailoring_grounding import ground_qualification


def check(source, proposed):
    fact = dict(id='work', key='experience.work.bullet.1', value=source, confidence=1, status='active')
    return ground_qualification(proposed, [fact])


@pytest.mark.parametrize('proposed', [
    'Used SQL to cut handling time by 20%.',
    'Leveraged SQL to lower handling time 20%.',
    'By leveraging SQL, decreased handling time by 20%.',
    'Lowered handling time through SQL by 20%.',
    'Reduced handling time 20% with SQL.',
    'Handling time was reduced by 20 pct using SQL.',
])
def test_instrument_and_measure_survive_changes_in_voice_and_order(proposed):
    source = 'Reduced handling time by 20% using SQL.'
    assert check(source, proposed)['grounded']


def test_explicit_tool_conjunction_keeps_all_instruments():
    source = 'Used SQL and Python to monitor errors.'
    assert check(source, 'Tracked errors using Python and SQL.')['grounded']
    assert check(source, 'Tracked errors using Python.')['grounded']
    assert not check(source.replace('and Python', 'or Python'), 'Tracked errors using SQL.')['grounded']


@pytest.mark.parametrize('source,proposed', [
    ('Used three contractors to build kiosks.', 'Built kiosks using three contractors.'),
    ('Partnered with Salesforce.', 'Partnered using Salesforce.'),
    ('Reports were reviewed by contractors.', 'Reviewed reports.'),
    ('Reduced handling time by 20 percentage points.', 'Reduced handling time by 20 percent.'),
    ('Reduced handling time by up to 20%.', 'Used SQL to cut handling time by 20%.'),
    ('Saved 500 dollars.', 'Saved USD 500.'),
    ('Designed stock reviews for wholesale customers.', 'Designed stock reviews in wholesale customers.'),
])
def test_instrument_forms_preserve_attribution_and_units(source, proposed):
    assert not check(source, proposed)['grounded']


def test_known_personal_passive_retains_actor_but_allows_active_sentence():
    assert check('A forecast was revised by me.', 'Revised a forecast.')['grounded']
    assert check('Revised a forecast.', 'The forecast was revised by me.')['grounded']


@pytest.mark.parametrize('proposed', [
    'Saved 4 hours per week by automating payroll with Excel.',
    'By automating payroll with Excel, saved four hours weekly.',
    'Saved four hours a week by automating payroll in Excel.',
])
def test_causal_result_fronting_preserves_both_cited_predicates(proposed):
    source = 'Automated payroll using Excel, saving 4 hours each week.'
    result = check(source, proposed)
    assert result['grounded'], result['flags']
    assert all(c['fact_ids'] == ['work'] for c in result['claims'])
    assert {'automated', 'saved'} <= {c['text'].casefold() for c in result['claims']}


@pytest.mark.parametrize('source,proposed', [
    ('Automated payroll, saving 4 hours each week.', 'Saved 4 hours each day by automating payroll.'),
    ('Automated payroll, saving 4 hours each week.', 'Saved 4 hours by automating payroll.'),
    ('Tracked costs. Saved 4 hours by automating payroll.', 'Saved 4 hours by tracking costs.'),
    ('Automated payroll, avoiding manual review.', 'Saved 4 hours by automating payroll.'),
    ('Approved a plan to automate payroll, saving 4 hours.', 'Saved 4 hours by automating payroll.'),
    ('The team automated payroll, saving 4 hours.', 'Saved 4 hours by automating payroll.'),
    ('If deployed, the team could automate payroll, saving 4 hours.', 'Saved 4 hours by automating payroll.'),
    ('Automated payroll, saving 4 hours. Trained analysts, saving 12 hours.',
     'Saved 12 hours by automating payroll.'),
])
def test_causal_pairs_cannot_reassign_or_invent_a_result(source, proposed):
    assert not check(source, proposed)['grounded']


@pytest.mark.parametrize('text,underlying', [
    ('As Analyst at Example, I wrote forms.', 'As Analyst at Example, wrote forms.'),
    ('By simplifying handoffs, I cut delays.', 'By simplifying handoffs, cut delays.'),
    ('Through SQL, I tracked usage.', 'Through SQL, tracked usage.'),
    ('In March 2022 I also collaborated with editors to author guides.',
     'In March 2022 collaborated with editors to author guides.'),
    ('The team and I tracked usage.', None),
])
def test_personal_wrapper_preserves_all_context(text, underlying):
    assert first_person_action(text) == underlying


def test_measured_growth_and_achievement_nouns_retain_patient_and_bounds():
    source = 'Grew revenue by 23% in pilot stores during June.'
    assert check(source, 'Achieved a 20% increase in revenue during June in pilot stores.')['grounded']
    assert check(source, 'Revenue rose by 23% during June in pilot stores.')['grounded']
    assert check('Attained a 12 percent reduction in wait time for applicants.',
                 'Cut wait time by 12% for applicants.')['grounded']
    for falsehood in ('Achieved a 23% increase in revenue.', 'Achieved a 23% reduction in revenue.',
                      'Achieved a 25% increase in revenue during June in pilot stores.'):
        assert not check(source, falsehood)['grounded']


@pytest.mark.parametrize('fact,proposal', [
    ('Grew trees.', 'Increased trees by 20%.'),
    ('Reported a 20% decrease in acquisition costs.', 'Reduced acquisition costs by 20%.'),
    ('Planned a 20% reduction in wait time.', 'Cut wait time by 20%.'),
    ('Targeted a 20% increase in referrals.', 'Raised referrals by 20%.'),
    ('Revenue rose by 12%.', 'Grew revenue by 12%.'),
])
def test_only_attained_quantified_changes_entail_personal_outcome(fact, proposal):
    assert not check(fact, proposal)['grounded']


@pytest.mark.parametrize('source,proposed', [
    ('Conducted weekly audits of payroll.', 'Audited payroll each week.'),
    ('Completed an analysis of spending for 4 divisions.', 'For four divisions, analyzed spending.'),
    ('Ran a logistics audit.', 'Audited logistics.'),
    ('The operations team and I developed a training program during Q2.',
     'In the second quarter, created a training program alongside the operations team.'),
    ('Developed campaign briefs with editors.', 'Teamed up with editors to develop campaign briefs.'),
    ('Working with analysts, designed a feedback survey.', 'Designed a feedback survey in collaboration with analysts.'),
    ('After reviewing requests from auditors, drafted a summary.', 'Drafted a summary after I reviewed requests from auditors.'),
    ('Rolled out releases across 25 sites.', 'Launched releases across twenty-five sites.'),
    ('Supported one hundred and twenty users.', 'Supported more than one hundred users.'),
    ('Scheduled nightly exports, saving 4 hours per month.', 'Saved four hours each month.'),
    ('Built a validation tool that reduced failed imports by 10%.',
     'Reduced failed imports by 10% by building a validation tool.'),
    ('Automated reviews, resulting in a 12% reduction in wait times.',
     'Reduced wait times by 12% by automating reviews.'),
])
def test_common_resume_predicate_frames(source, proposed):
    result = check(source, proposed)
    assert result['grounded'], result['flags']


@pytest.mark.parametrize('source,proposed', [
    ('Conducted interviews with account managers.', 'Managed the accounts.'),
    ('The operations team developed a training program.', 'Created a training program.'),
    ('Teamed up with editors to design posters.', 'Designed posters.'),
    ('Collaborated with counselors to launch a clinic.', 'Launched a clinic with counselors.'),
    ('Collaborated with counselors to launch a clinic, but funding fell through.', 'Launched a clinic with counselors.'),
    ('After reviewing delays, authored a summary.', 'Authored a summary before reviewing delays.'),
    ('Supported one hundred and twenty users.', 'Supported over one hundred and twenty users.'),
    ('Oversaw assistants scheduling exports, saving 4 hours per month.', 'Saved four hours each month.'),
    ('Scheduled exports in simulations, saving 4 hours per month.', 'Saved four hours each month.'),
    ('Reviewed a validation tool that cut failed imports by 10%.',
     'Reduced failed imports by 10% by reviewing a validation tool.'),
    ('Performed four sales audits.', 'Audited four sales.'),
])
def test_work_frames_preserve_actor_population_and_scope(source, proposed):
    assert not check(source, proposed)['grounded']


@pytest.mark.parametrize('source,proposed', [
    ('Stenciled signs using a pressure guide.', 'Used a pressure guide to stencil signs.'),
    ('Compiled forecasts using an interview rubric.', 'Leveraged an interview rubric to compile forecasts.'),
    ('Reviewed and approved invoices.', 'Approved invoices.'),
    ('Researched and tested a prototype.', 'Researched a prototype.'),
    ('Developed a queue to schedule pickups for stores.', 'To schedule pickups for stores, developed a queue.'),
    ('Printed schedules for operators to post in clinics.', 'For operators to post in clinics, printed schedules.'),
    ('Issued updates about transit under new requirements.', 'Under new requirements, issued updates about transit.'),
    ('Piloted a workflow that eliminated duplicate approvals.', 'Eliminated duplicate approvals with a workflow.'),
    ('Grew renewals from 30 to 60.', 'Increased renewals from thirty to sixty.'),
])
def test_anchored_frames_generalize_to_the_content_of_the_observation(source, proposed):
    result = check(source, proposed)
    assert result['grounded'], result['flags']


@pytest.mark.parametrize('source,proposed', [
    ('Used an intern to stencil signs.', 'Stenciled signs using an intern.'),
    ('Stenciled signs using a pressure guide.', 'Used a pressure guide to inspect signs.'),
    ('Reviewed records and phoned stores about orders.', 'Reviewed stores about orders.'),
    ('Developed a queue for auditors to schedule pickups.', 'Developed a queue to schedule pickups for auditors.'),
    ('Reviewed a workflow that eliminated duplicate approvals.', 'Eliminated duplicate approvals using a workflow.'),
    ('Piloted a workflow in one branch, eliminating duplicates.', 'Eliminated duplicates with a workflow.'),
    ('Created a workflow and eliminated duplicates.', 'Eliminated duplicates with a workflow.'),
])
def test_anchored_frames_reject_new_agent_method_and_unlinked_result(source, proposed):
    assert not check(source, proposed)['grounded']


@pytest.mark.parametrize('source,proposed', [
    ('Analyzed payments using SQL during June.',
     'During June, I used SQL for the analysis of payments.'),
    ('Used SQL for reviewing payment records.', 'Payment records were reviewed using SQL.'),
    ('Used Excel to conduct an audit of contracts.', 'Audited contracts using Excel.'),
    ('Reviewed applications using SQL in March 2022.',
     'In March 2022 I also leveraged SQL to review applications.'),
    ('Audited payments each quarter in Excel.',
     'Using Excel, each quarter, I audited payments.'),
    ('Reviewed records using SQL to train auditors.',
     'Using SQL, in order to train auditors, I reviewed records.'),
    ('I documented findings and I reviewed submissions to train assistants.',
     'I reviewed submissions in order to train assistants.'),
    ('I reviewed and approved invoices.', 'Approved invoices.'),
    ('Launched a clinic with counselors.', 'I collaborated with counselors to launch a clinic.'),
])
def test_composed_adjuncts_instrument_and_predicate_frames(source, proposed):
    result = check(source, proposed)
    assert result['grounded'], result['flags']


@pytest.mark.parametrize('source,proposed', [
    ('Used SQL for saving $500 per month.', 'Saved $500 per month using SQL.'),
    ('Used SQL for reviewing planned payments.', 'Reviewed payments using SQL.'),
    ('Used an assistant for the review of proposals.', 'Reviewed proposals.'),
    ('Used SQL to conduct an audit of forecasts during Q4.', 'Audited forecasts during Q1 using SQL.'),
    ('Documented findings and reviewed submissions to train assistants.',
     'Documented findings to train assistants.'),
    ('Documented scenarios where managers reviewed and approved budgets.', 'Approved budgets.'),
    ('Reviewed requests in order to reduce delays.', 'Reduced delays by reviewing requests.'),
    ('In March 2022, colleagues audited expenses.', 'In March 2022, I audited expenses.'),
])
def test_composed_frames_preserve_actors_purpose_and_time(source, proposed):
    assert not check(source, proposed)['grounded']


@pytest.mark.parametrize('source,proposed', [
    ('Edited and published a bulletin on Friday.', 'Edited a bulletin.'),
    ('Edited and published a bulletin on Friday.', 'Published a bulletin.'),
    ('Edited and published a bulletin on Friday.', 'On Friday, published a bulletin.'),
    ('Designed and tested a layout using Figma.', 'Designed a layout.'),
    ('Designed and tested a layout using Figma.', 'Tested a layout with Figma.'),
])
def test_coordination_shares_patient_without_copying_a_trailing_adjunct(source, proposed):
    result = check(source, proposed)
    assert result['grounded'], result['flags']


@pytest.mark.parametrize('source,proposed', [
    ('Designed and tested a layout using Figma.', 'Designed a layout with Figma.'),
    ('Edited and published a bulletin on Friday.', 'Edited a bulletin on Friday.'),
    ('Reduced and tracked costs in simulations.', 'Reduced costs.'),
    ('Reviewed and issued notices for donors.', 'Reviewed notices for donors.'),
    ('Reviewed new and used equipment.', 'Used equipment.'),
    ('Reviewed new and used tools to locate faults.', 'Used tools to locate faults.'),
])
def test_coordination_preserves_tool_time_population_and_participle_roles(source, proposed):
    assert not check(source, proposed)['grounded']
