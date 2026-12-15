"""Synthetic occupational contrasts for the offline Finder."""

import pytest

from career_agent.finder.roles import role_candidate, role_match, role_variants


@pytest.mark.parametrize(('target', 'title'), [
    ('Sales Executive', 'Revenue Operations Director'),
    ('Account Executive', 'Sales Strategy & Operations Manager'),
    ('Sales Director', 'Director of Sales Enablement'),
    ('Sales Executive', 'Sales Support Specialist'),
    ('Sales', 'Sales Compensation Analyst'),
    ('Sales', 'Salesforce Administrator'),
    ('Sales Operations', 'Enterprise Sales Executive'),
    ('Revenue Ops', 'Business Development Representative'),
    ('Sales Operations', 'VP Sales'),
    ('Sales Executive', 'Sales Development Representative'),
    ('Sales Leadership', 'Enterprise Account Executive'),
    ('Sales Team Manager', 'Inside Sales Representative'),
    ('Sales IC', 'Sales Team Leader'),
    ('Operations Director', 'Director of Software Engineering'),
    ('Director of Ops', 'Director of Marketing'),
    ('Operations Director', 'Account Executive'),
    ('Operations Manager', 'Office Assistant'),
    ('Warehouse Operations Director', 'Director of Revenue Operations'),
    ('Sales Ops', 'Warehouse Operations Manager'),
    ('People Operations', 'Sales Operations Director'),
    ('Senior RN', 'Certified Nursing Assistant'),
    ('Registered Nurse', 'LPN'),
    ('Staff Nurse', 'Licensed Vocational Nurse'),
    ('RN', 'Medical Assistant'),
    ('RN', 'Pharmacy Technician'),
    ('Registered Nurse', 'Physician Assistant'),
    ('Nurse', 'Sales Representative'),
    ('Nursing', 'Software Developer'),
    ('Software Development', 'Civil Engineer'),
    ('Information Technology', 'Account Executive'),
    ('IT Support', 'Customer Service Representative'),
    ('Software Engineering', 'IT Help Desk Technician'),
    ('Technology', 'Nursing Assistant'),
])
def test_different_occupation_or_explicit_scope(target, title):
    assert not role_candidate(title, [target])
    assert role_match(title, f'Partner with the {target} team.', [target])[0] is False


@pytest.mark.parametrize(('target', 'title'), [
    ('Sales Executive', 'Enterprise Account Executive'),
    ('Sales', 'Regional Sales Manager'),
    ('Sales', 'SDR'),
    ('Sales Operations', 'Revenue Ops Analyst'),
    ('Sales Leadership', 'Head of Sales'),
    ('Sales IC', 'Account Executive'),
    ('Operations Director', 'Director, Ops'),
    ('Operations Director', 'Head of Business Operations'),
    ('Director of Operations', 'COO'),
    ('Operations', 'Warehouse Operations Manager'),
    ('Operations', 'Sales Ops Manager'),
    ('Senior RN', 'Registered Nurse, ICU'),
    ('RN', 'R.N. - Home Health'),
    ('RN', 'Nurse Manager, RN'),
    ('Nurse', 'Staff Nurse'),
    ('Nursing', 'Licensed Practical Nurse'),
    ('Software Development', 'Backend Engineer'),
    ('Information Technology', 'IT Support Specialist'),
    ('IT Support', 'Helpdesk Technician'),
    ('Technical Support', 'Desktop Support Technician'),
])
def test_occupational_variants(target, title):
    assert role_candidate(title, [target])
    assert role_match(title, '', [target])[0] is True


@pytest.mark.parametrize(('target', 'title', 'duties', 'expected'), [
    ('Sales', 'Commercial Lead', 'Administer the CRM and build sales forecasts.', False),
    ('Sales Operations', 'Commercial Lead', 'Prospect new clients and close deals.', False),
    ('Sales Executive', 'Growth Lead', 'Own a personal quota and close new business.', True),
    ('Sales Leadership', 'Sales Manager', 'Lead and coach a team of account executives.', True),
    ('Sales Leadership', 'Sales Director', 'Individual contributor role with no direct reports.', False),
    ('Sales IC', 'Sales Manager', 'Manage a team of six sales reps.', False),
    ('Sales', 'Sales Manager', 'Manage a team of six sales reps.', True),
    ('Sales Executive', 'Sales Executive', 'Coach five direct reports.', True),
    ('Sales Operations', 'Commercial Lead', 'Administer Salesforce and close deals.', None),
    ('Sales', 'Commercial Lead', 'Maintain the CRM.', None),
    ('Sales Leadership', 'Sales Manager', 'Manage a pipeline of opportunities.', None),
    ('Sales IC', 'Sales Director', 'Partner with team leaders.', None),
    ('Sales IC', 'Sales Lead', 'You will not manage a team of sellers.', None),
    ('Sales Leadership', 'Sales Lead', 'Manage a team of reps and carry a personal quota.', True),
    ('Operations Director', 'Director', 'Oversee daily operations across multiple sites.', True),
    ('Operations Director', 'Director', 'Work with the operations team.', None),
    ('RN', 'Clinical Lead', 'Active RN license required. Provide direct patient care.', True),
    ('RN', 'Clinical Lead', 'Work with registered nurses.', None),
    ('RN', 'Nurse', 'RN or LPN accepted.', None),
    ('RN', 'Nurse Manager', 'Supervise five direct reports.', None),
    ('RN', 'Nurse Practitioner', '', None),
    ('Registered Nurse', 'RN / LPN', '', True),
    ('IT', 'Technician', '', None),
    ('Engineer', 'Field Engineer', '', None),
])
def test_scope_and_function_from_duties(target, title, duties, expected):
    assert role_match(title, duties, [target])[0] is expected


def test_specialized_targets_do_not_expand_to_unrelated_searches():
    for target, include, exclude in [
        ('Sales Executive', 'account executive', 'SDR'),
        ('Sales Leadership', 'head of sales', 'account executive'),
        ('Sales Operations', 'revenue operations', 'sales'),
        ('Operations Director', 'director of operations', 'sales operations'),
        ('RN', 'registered nurse', 'nursing assistant'),
        ('IT Support', 'help desk', 'software developer'),
    ]:
        variants = role_variants([target])
        assert include in variants
        assert exclude not in variants


def test_mixed_target_sets_preserve_uncertainty_and_positive_matches():
    for targets in (['RN', 'Sales IC'], ['Sales IC', 'RN']):
        assert role_match('Sales Manager', '', targets)[0] is None
        assert role_match('Account Executive', '', targets)[0] is True
        assert role_match('Sales Operations Analyst', '', targets)[0] is False


@pytest.mark.parametrize(('target', 'title', 'description', 'expected'), [
    ('Sales Operations', 'Sales Manager', 'Administer Salesforce and prepare sales forecasts.', True),
    ('Sales', 'Sales Manager', 'Administer Salesforce and prepare sales forecasts.', False),
    ('Sales', 'Sales Manager', 'Prepare sales forecasts and close deals.', True),
    ('Sales', 'Sales Manager', 'Administer Salesforce, prepare sales forecasts and close deals.', None),
    ('Sales Leadership', 'Sales Executive', 'Manage our sales team.', True),
    ('Sales Leadership', 'Sales Executive', '', None),
    ('Sales IC', 'Sales Lead', 'This is not an individual contributor role.', None),
    ('Sales IC', 'Sales Lead', 'This is an individual-contributor position.', True),
    ('Sales Operations', 'Head of Sales Operations', '', True),
    ('Sales Operations', 'Director of Business Development', '', False),
    ('Engineering', 'Nurse Practitioner', '', False),
    ('Engineering', 'Software Engineer', '', True),
    ('Engineering', 'IT', '', None),
    ('Technology', 'Dev Ops Engineer', '', True),
    ('Business Operations', 'Sales Ops Manager', '', False),
    ('Operations', 'Director of Marketing Operations', '', True),
    ('RN', 'Certified Nurse Assistant', '', False),
    ('Software Engineer', 'Engineering', '', None),
])
def test_broad_and_specific_occupations(target, title, description, expected):
    assert role_match(title, description, [target])[0] is expected


@pytest.mark.parametrize(('target', 'title', 'description'), [
    ('Clinical Registered Nurse', 'RN Utilization Review', 'Review insurance claims.'),
    ('Bedside RN', 'Registered Nurse', 'Non-clinical role with no direct patient care.'),
    ('Nonclinical RN', 'RN', 'Provide bedside care and administer medications.'),
    ('Clinical Nurse', 'RN - Medical Coding', 'Assign billing codes.'),
    ('Registered Nurse', 'Medical Device Sales Representative - RN', 'Sell medical devices.'),
    ('Senior RN', 'Nurse Practitioner', 'Active NP license required. Prescribe medications.'),
    ('Staff Nurse', 'RN Claims Auditor', 'Audit insurance claims. No patient contact.'),
    ('Sales Leadership', 'Customer Success Manager', 'Manage onboarding and customer retention.'),
    ('Head of Sales', 'Account Manager', 'Handle renewals for existing accounts.'),
    ('Sales Leadership', 'Commercial Director', 'Carry an individual quota. No direct reports.'),
    ('Sales Leadership', 'Regional Sales Director', 'Coach sales reps on CRM usage. Individual contributor role.'),
    ('Sales Executive', 'Sales Trainer', 'Train the sales team.'),
    ('Sales Executive', 'Sales Executive Assistant', 'Schedule meetings and manage calendars.'),
    ('Sales Executive', 'Sales Manager', 'Own sales operations and administer Salesforce.'),
    ('Sales', 'Sales Operations Director', 'Maintain sales dashboards. Help sellers close deals.'),
    ('Sales', 'Commercial Lead', 'Train sales representatives and deliver sales training.'),
    ('Product Manager', 'Product Support Manager', 'Resolve support tickets.'),
    ('Product Manager', 'Product Sales Manager', 'Close deals with distributors.'),
    ('Product Management', 'General Manager', 'Run day-to-day operations across stores.'),
    ('Product Manager', 'Manager', 'Manage project timelines and budgets.'),
    ('Product Manager', 'Retail Store Manager', 'Manage retail staff.'),
    ('Director of Operations', 'Operations Assistant', 'Schedule meetings and manage calendars.'),
    ('Operations Director', 'Operations Manager', 'Process orders and enter data into the system.'),
    ('Operations Director', 'Operations Analyst', 'Build Tableau dashboards and prepare reports.'),
    ('Operations Director', 'Operations Coordinator', 'Perform data entry and schedule meetings.'),
    ('Business Operations', 'Director of Operations', 'Own sales operations and administer Salesforce.'),
    ('Operations Director', 'Executive Assistant to the Director of Operations', ''),
    ('Data Scientist', 'Data Analyst', 'Build Tableau dashboards and prepare monthly reports.'),
    ('Data Analyst', 'Data Scientist', 'Train machine learning models and deploy them.'),
    ('Business Analyst', 'Data Scientist', 'Develop predictive models.'),
    ('Data Scientist', 'Data Entry Analyst', 'Enter data into spreadsheets.'),
    ('Data Analyst', 'Data Entry Clerk', ''),
    ('Data Analyst', 'Analyst', 'Gather business requirements and map business processes.'),
    ('Software Engineer', 'Data Engineer', 'Build ETL pipelines and maintain data warehouses.'),
    ('Data Engineer', 'Software Engineer', 'Build frontend applications.'),
])
def test_conflicting_primary_function(target, title, description):
    assert role_match(title, description, [target])[0] is False


@pytest.mark.parametrize(('target', 'title', 'description', 'expected'), [
    ('Clinical RN', 'Registered Nurse', 'Provide direct patient care.', True),
    ('Clinical Registered Nurse', 'RN', 'Active RN license required.', None),
    ('Clinical RN', 'RN Case Manager', 'Provide direct patient care.', True),
    ('Registered Nurse', 'RN Utilization Review', 'Active RN license required.', True),
    ('Non-clinical RN', 'RN Utilization Review', '', True),
    ('Bedside RN', 'RN', 'No direct patient care. Provide bedside care.', None),
    ('RN', 'Nurse Practitioner', 'Work alongside registered nurses.', None),
    ('Sales Leadership', 'Commercial Director', 'Lead a team of sales representatives.', True),
    ('Sales Leadership', 'Regional Sales Manager', 'Manage a team of reps and close deals.', True),
    ('Sales Leadership', 'Sales Director', 'Coordinate with the sales team.', None),
    ('Sales Executive', 'Account Manager', 'Own renewals and close new business.', None),
    ('Sales', 'Commercial Lead', 'Help sellers close deals.', None),
    ('Product Manager', 'Manager', 'Own the product roadmap and oversee project timelines.', True),
    ('Product Manager', 'Manager', 'Manage a team of engineers.', None),
    ('Product Manager', 'Manager', 'Partner with teams that manage project timelines.', None),
    ('Operations Director', 'Operations Manager', 'Run daily operations and manage staff.', True),
    ('Operations Director', 'Operations Analyst', 'Work across departments.', None),
    ('Operations Director', 'Director', 'Prepare reports.', None),
    ('Operations Director', 'Operations Manager', 'Manage daily operations and process orders.', True),
    ('Operations Director', 'Operations Coordinator', 'Oversee daily operations across sites.', True),
    ('Data Scientist', 'Data Analyst', 'Build dashboards and train predictive models.', None),
    ('Data Scientist', 'Data Analyst', 'Collaborate with scientists.', None),
    ('Data Analyst', 'Analyst', 'Build Tableau dashboards.', True),
    ('Data Engineer', 'Engineer', 'Build ETL pipelines.', True),
    ('Data Analyst', 'Analyst', 'Partner with teams that train machine learning models.', None),
])
def test_direct_or_mixed_function_evidence(target, title, description, expected):
    assert role_match(title, description, [target])[0] is expected


def test_alternative_function_can_still_qualify():
    for targets in (['Clinical RN', 'Nonclinical RN'], ['Nonclinical RN', 'Clinical RN']):
        assert role_match('RN Utilization Review', '', targets)[0] is True


@pytest.mark.parametrize(('target', 'title', 'description', 'expected'), [
    ('Director of Product', 'General Manager', 'Oversee daily operations.', False),
    ('Director of Product', 'Product Owner', 'Own the product roadmap.', True),
    ('Product Manager', 'Manager', 'Assist colleagues who manage project budgets.', None),
    ('Operations Director', 'Operations Supervisor', 'Lead a team of five and run daily operations.', True),
    ('Operations Director', 'Sales Operations Analyst', 'Build sales dashboards and prepare reports.', False),
    ('Operations Director', 'Sales Operations Director', 'Oversee daily operations.', True),
    ('Sales Leadership', 'Sales Manager', 'Seeking someone who will manage our sales team.', True),
    ('Sales Leadership', 'Director of Customer Success', 'Own customer onboarding.', False),
    ('Sales', 'Medical Device Sales Representative - RN', 'Sell medical devices.', True),
    ('Staff Nurse', 'RN', 'Provide bedside care and review insurance claims.', None),
    ('Clinical RN', 'RN - ICU', '', True),
    ('Registered Nurse', 'Nurse Manager', 'Manage our staff. Active RN license required.', True),
    ('Data Scientist', 'Data Analyst', 'You will not build dashboards.', None),
    ('Data Analyst', 'Analyst', 'Enable stakeholders to develop predictive models.', None),
    ('Data Analyst', 'Data Scientist', 'Develop predictive models and build dashboards.', None),
])
def test_role_scope_preserves_direct_and_indirect_evidence(target, title, description, expected):
    assert role_match(title, description, [target])[0] is expected


@pytest.mark.parametrize(('target', 'title', 'description'), [
    ('Data Scientist', 'Specialist', 'Build dashboards.'),
    ('Operations Director', 'Operations Lead', 'Occasionally enter data into spreadsheets.'),
    ('Product Manager', 'Manager', 'Occasionally manage project budgets.'),
    ('Sales Leadership', 'Manager', 'Work alongside sales team leaders.'),
    ('Clinical RN', 'RN', 'Partner with staff who review insurance claims.'),
])
def test_incidental_work_stays_for_review(target, title, description):
    assert role_match(title, description, [target])[0] is None
