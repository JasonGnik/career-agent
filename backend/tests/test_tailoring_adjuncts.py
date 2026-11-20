"""Independent adjuncts can move. Measures and the people or things they describe move together."""
import pytest

from career_agent.tailoring_grounding import ground_qualification


def check(source, proposal):
    fact = dict(key='experience.example.bullet.1', id='bullet', confidence=1, status='active', value=source)
    return ground_qualification(proposal, [fact])


@pytest.mark.parametrize('source,proposal', [
    ('Designed onboarding flows in Figma for 3 products.', 'Designed onboarding flows for 3 products in Figma.'),
    ('Designed forms and surveys in Figma for 3 products.', 'Designed forms and surveys for 3 products in Figma.'),
    ('Documented standards for auditors for retailers.', 'Documented standards for retailers for auditors.'),
    ('Built 43 support dashboards for operations.', 'Developed over 40 support dashboards.'),
    ('Published 17 surveys for sales.', 'Published surveys.'),
    ('Reviewed quarterly statements across 12 offices.', 'Reviewed statements across 12 offices.'),
    ('Prepared daily schedules for dispatch.', 'Prepared schedules for dispatch.'),
    ('Published product guides and newsletters.', 'Published newsletters.'),
    ('Wrote detailed online manuals.', 'Authored manuals.'),
    ('Catalogued versions for 27 regional offices.', 'Catalogued versions for over 20 regional offices.'),
    ('Managed the review.', 'Oversaw the review.'),
    ('Catalogued 372 timber samples per month.', 'Catalogued over 300 timber samples per month.'),
    ('Printed a mailing label and an itemized receipt.', 'Printed an itemized receipt.'),
    ('Interviewed merchants about the freight manifest and the late shipments.',
     'Interviewed merchants about the late shipments.'),
])
def test_independent_roles_and_optional_detail(source, proposal):
    result = check(source, proposal)
    assert result['grounded'], result['flags']


@pytest.mark.parametrize('source,proposal', [
    ('Designed workflows for 3 products with 6 operators.', 'Designed workflows for 6 products with 3 operators.'),
    ('Designed workflows with 6 operators for 3 products.', 'Designed workflows for 3 products with 3 products.'),
    ('Documented guides for auditors.', 'Documented guides for auditors for auditors.'),
    ('Reduced volume by 10% in spring and by 40% in winter.', 'Reduced volume by 40% in spring and by 10% in winter.'),
    ('Built a dashboard using SQL and a tracker using Python.', 'Built a dashboard using Python and a tracker using SQL.'),
    ('Recorded outcomes for 10 users in Boston for 5 users in Denver.',
     'Recorded outcomes for 5 users in Boston for 10 users in Denver.'),
    ('Prepared invoices for suppliers in Peru for buyers in Chile.',
     'Prepared invoices for suppliers in Chile for buyers in Peru.'),
    ('Collected details of vendors for auditors.', 'Collected details for auditors of vendors.'),
    ('Reduced cost from $200 to $150.', 'Cut cost to $200 from $150.'),
    ('Recorded 20 monthly subscriptions.', 'Recorded 20 subscriptions.'),
    ('Published up to 17 surveys.', 'Published surveys.'),
    ('Reviewed sample invoices.', 'Reviewed invoices.'),
    ('Published sales and usage reports.', 'Published sales.'),
    ('Published no reports and newsletters.', 'Published newsletters.'),
    ('Spent $45k on equipment.', 'Spent $40k on equipment.'),
    ('Reviewed tickets for up to 35 stores.', 'Reviewed tickets for over 30 stores.'),
    ('Catalogued 372 timber samples per month.', 'Catalogued over 300 timber samples per week.'),
    ('Printed paper or electronic receipts.', 'Printed paper receipts.'),
    ('Compared the mailing label and the itemized receipt.', 'Compared the mailing label.'),
])
def test_bound_quantities_and_evidence_cannot_move_independently(source, proposal):
    result = check(source, proposal)
    assert not result['grounded'] and result['flags']


def test_attributed_effort_displays_the_purpose_in_its_original_context():
    line = 'Partnered with librarians to review records.'
    result = check('Reviewed records with librarians.', line)
    assert result['grounded'] and any(
        c['kind'] == 'scope' and 'to review' in c['text'] for c in result['claims'])
    assert not any(c['kind'] == 'action' and c['text'] == 'reviewed' for c in result['claims'])
