"""A grammatical change must preserve the head of a phrase, its participants, and its amount."""

import pytest

from career_agent.tailoring_grounding import ground_qualification


def checked(source, proposal):
    fact = dict(id='event', key='experience.ops.bullet.0', value=source, confidence=1, status='active')
    return ground_qualification(proposal, [fact])


@pytest.mark.parametrize('source, proposal', [
    ('Led a team of 5 engineers to migrate billing to PostgreSQL.',
     'Led 5 engineers migrating billing to SQL.'),
    ('Led a team of 5 engineers to migrate billing to PostgreSQL.',
     'Led a five-person team migrating billing to SQL.'),
    ('Directed a team of four data analysts.', 'Directed a four-member team.'),
    ('Directed a four-member research team.', 'Directed a research team of 4.'),
    ('Managed a team of six customer representatives.', 'Managed six customer representatives.'),
    ('Managed a $1.2M budget for vendor contracts.', 'Managed a $1M+ vendor contract budget.'),
    ('Managed a budget of $1.2M for training.', 'Managed a $1M+ training budget.'),
    ('Managed a quarterly advertising budget of $90,000.', 'Managed a quarterly $90k advertising budget.'),
    ('Managed a yearly recruitment budget of $1.2M.', 'Managed a $1M+ yearly recruitment budget.'),
    ('Reduced response time of services by 20%.', 'Cut service response time by 20%.'),
    ('Reduced latency of PostgreSQL queries by 25%.', 'Cut SQL query latency by 25%.'),
    ('Reduced downtime of machines by 10%.', 'Reduced machine downtime by 10%.'),
    ('Reduced the volume of complaints by 12%.', 'Reduced complaint volume by 12%.'),
    ('Built a Python API for traffic measurements.', 'Developed a Python API to serve traffic measurements.'),
    ('Designed a website to support scheduling.', 'Designed a website for scheduling.'),
    ('Reduced the clinic’s operating costs by 15%.', 'Cut the operating costs of the clinic by 15%.'),
    ("Reduced Atlas Works's rejection rate by 12%.", 'Cut the rejection rate of Atlas Works by 12%.'),
    ('Reduced visitors’ waiting time by three hours.', 'Cut waiting time of visitors by three hours.'),
    ('Created a checklist for risk-based audits.', 'Developed a checklist for risk based audits.'),
    ('Generated $150,000 in subscription revenue.', 'Generated subscription revenue totaling $150k.'),
    ('Wrote employee handbooks.', 'Authored handbooks for employees.'),
    ('Wrote manuals for users.', 'Wrote user manuals.'),
    ('Wrote three guides for users.', 'Wrote three user guides.'),
    ('Produced a guide for new hires.', 'Produced a new-hire guide.'),
    ('Reviewed a total of 18 claims.', 'Reviewed 18 claims.'),
    ('Managed a portfolio of six projects.', 'Managed six projects.'),
    ('Led a five-member group of analysts.', 'Led five analysts.'),
    ('Drafted a checklist for inspection of loading bays.', 'Drafted a loading bay inspection checklist.'),
    ('Built a tool to assess warranty requests.', 'Developed a warranty request assessment tool.'),
    ('Wrote a guide to monitoring of wetlands.', 'Authored a wetland monitoring guide.'),
    ('Built four templates for review of routing policies.', 'Created four routing policy review templates.'),
    ('Created a chart on utilization of wells.', 'Created a well utilization chart.'),
    ('Wrote a Python reconciliation script.', 'Authored a reconciliation script.'),
    ('Designed a marketing dashboard.', 'Designed a dashboard.'),
    ('Led a team of five metallurgical engineers.', 'Led 5 metallurgical engineers.'),
    ('Led a five-member group of acoustic signal analysts.', 'Led five acoustic signal analysts.'),
    ('Compiled a forecast for regional sales.', 'Compiled a regional sales forecast.'),
    ('Published a weekly calendar for campus visits.', 'Published a weekly campus visit calendar.'),
    ('Edited a quarterly digest of shipments of machine parts.',
     'Edited a quarterly machine part shipment digest.'),
    ('Organized archive folders in SharePoint.', 'Organized SharePoint archive folders.'),
    ('Built a monthly dashboard in Tableau.', 'Created a monthly Tableau dashboard.'),
    ('Shipped parts to warehouses in the coastal district.', 'Shipped parts to coastal-district warehouses.'),
    ('Routed supplies to three branches in the western region.', 'Routed supplies to 3 western region branches.'),
])
def test_licensed_noun_phrases(source, proposal):
    result = checked(source, proposal)
    assert result['grounded'], result['flags']
    assert all(c['fact_ids'] == ['event'] for c in result['claims'])


@pytest.mark.parametrize('source, proposal', [
    ('Led a five-person team.', 'Led five engineers.'),
    ('Led a five-person engineering team.', 'Led five engineers.'),
    ('Led a team of four data analysts.', 'Led a team of four data engineers.'),
    ('Directed a four-member research team.', 'Directed a four-member sales team.'),
    ('Led a team of 5 engineers to migrate billing.', 'Led a 6-person team migrating billing.'),
    ('Led a team of 5 engineers to migrate billing.', 'Led 5 engineers migrating payroll.'),
    ('Led 5 projects.', 'Led a five-person team.'),
    ('Managed three engineers and three contractors.', 'Managed a six-person team.'),
    ('Managed a budget for travel.', 'Managed a $1M travel budget.'),
    ('Managed a $19k office supply budget.', 'Managed a $19k office budget.'),
    ('Managed a $19k office supply budget.', 'Managed a $19k supply office budget.'),
    ('Managed a $19k budget for securities.', 'Managed a $19k security budget.'),
    ('Managed a budget for annual contracts.', 'Managed an annual contract budget.'),
    ('Managed a monthly training budget of $50k.', 'Managed a $50k yearly training budget.'),
    ('Managed a budget for contracts of $19k.', 'Managed a $19k contract budget.'),
    ('Reduced response time of reports by 20%.', 'Cut report volume by 20%.'),
    ('Reduced call volume by 40%.', 'Reduced calls by 40%.'),
    ('Built a Python API for traffic measurements.', 'Built a Python API to increase traffic measurements.'),
    ('Led 5 analysts publishing reports.', 'Published reports.'),
    ('Led a team of 5 prospective engineers.', 'Led 5 engineers.'),
    ('Built a platform for managers to support staff.', 'Built a platform for staff and managers.'),
    ('Built a platform for managers to support staff.', 'Built a platform for staff for managers.'),
    ('Reduced latency of SQL queries by 25%.', 'Cut PostgreSQL query latency by 25%.'),
    ('Cut the clinic’s rejection rate by 12%.', 'Reduced the laboratory rejection rate by 12%.'),
    ('Managed a budget for Atlas Works.', "Managed Atlas Works's budget."),
    ("Managed Atlas Works's budget.", "Managed North Forge's budget."),
    ('Managed a portfolio of six projects.', 'Completed six projects.'),
    ('Generated $150k in subscription revenue.', 'Generated subscription profit totaling $150k.'),
    ('Wrote guides for three users.', 'Wrote three user guides.'),
    ('Designed training for new engineers.', 'Designed training for returning engineers.'),
    ('Produced a partner program newsletter.', 'Produced a program newsletter for partners.'),
    ('Reviewed a list of 20 accounts.', 'Reviewed 20 accounts.'),
    ('Led a group of 5 in research.', 'Led 5 researchers.'),
    ('Created a checklist for inspection of loading bays.', 'Created an inspection loading bay checklist.'),
    ('Created a checklist for pilot inspection of loading bays.', 'Created a loading bay inspection checklist.'),
    ('Built four templates for review of twelve contracts.', 'Built twelve contract review templates.'),
    ('Built a guide for contractors to assess bids.', 'Built a contractor bid assessment guide.'),
    ('Wrote a report for partners.', 'Wrote a partner report.'),
    ('Wrote a report on paper.', 'Wrote a paper report using paper.'),
    ('Wrote a guide to onboarding.', 'Onboarded new workers.'),
    ('Designed a marketing dashboard.', 'Designed a dashboard for the marketing team.'),
    ('Designed a prospective customer tool.', 'Designed a tool.'),
    ('Led five hypothetical signal analysts.', 'Led a five-person team.'),
    ('Led five acoustic signal analysts.', 'Led five acoustic engineers.'),
    ('Wrote a Python manual.', 'Wrote a manual using Python.'),
    ('Wrote a manual in Excel.', 'Wrote an Excel manual.'),
    ('Organized archive folders using SharePoint.', 'Organized SharePoint archive folders.'),
    ('Published a calendar for weekly campus visits.', 'Published a weekly campus visit calendar.'),
    ('Compiled three forecasts for twelve products.', 'Compiled twelve product forecasts.'),
    ('Compiled a forecast for technical consultants.', 'Compiled a technical consultant forecast.'),
    ('Compiled a forecast for small hospitals.', 'Compiled a small hospital forecast.'),
    ('Compiled a regional sales forecast.', 'Compiled a sales forecast for regions.'),
    ('Prepared technicians for certification.', 'Prepared certification technicians.'),
    ('Edited a digest of shipments of spare motors.', 'Edited a motor shipment spare digest.'),
    ('Shipped parts from depots in the coastal district.', 'Shipped parts to coastal-district depots.'),
    ('Routed boxes to offices in the central zone.', 'Routed boxes to northern-zone offices.'),
    ('Routed boxes to two offices in the central zone.', 'Routed boxes to four central-zone offices.'),
])
def test_changed_quantity_specialty_head_or_purpose_requires_evidence(source, proposal):
    result = checked(source, proposal)
    assert not result['grounded'] and result['flags']


@pytest.mark.parametrize('partial', ['Led a team of a.', 'Led a team of five to the.',
                                     'Owned a budget of the.', 'Managed a five-person.'])
def test_incomplete_group_or_budget_does_not_establish_a_complete_claim(partial):
    assert not checked(partial, 'Led five engineers.')['grounded']
