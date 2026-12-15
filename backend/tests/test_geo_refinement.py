"""Synthetic postings exercising the public Finder constraint API."""
from dataclasses import replace

import pytest

from career_agent.finder.constraints import constraints
from career_agent.finder.criteria import Criteria, JobRecord
from career_agent.finder.preferences import FinderPreferences

JOB = JobRecord('Example', 'Operations Lead', '', '', None, '', 'test', 'test')
REMOTE = Criteria(enabled_routes=[], local_workplace=[], remote_regions=['US'])
LOCAL = Criteria(enabled_routes=[], local_workplace=['Hybrid', 'On-site'], remote_ok=False, locations=['Boston, MA'])


def results(criteria, **posting):
    checks = constraints(replace(JOB, **posting), criteria, FinderPreferences())
    assert all(note and len(note.splitlines()) == 1 for _, note in checks)
    return [value for value, _ in checks]


@pytest.mark.parametrize('location, expected', [
    ('Austin, TX, Boston, MA, United States', True),
    ('Boston, MA, Austin, TX, USA', True),
    ('Boston, Massachusetts, United States; United States', True),
    ('New York, NY; United States', False),
    ('Chicago, Illinois, USA, United States', False),
    ('Boston MA (Hybrid)', True),
    ('Greater Boston Area', True),
    ('Cambridge, Massachusetts', True),
    ('Boston, Lincolnshire, United Kingdom', False),
    ('Toronto, ON; Canada', False),
    ('United States', None),
    ('Massachusetts, US', None),
    ('Boston / London, UK', True),
    ('Paris, France, Boston, MA', True),
    ('Chicago, IL / Unknown', None),
])
def test_city_options(location, expected):
    assert results(LOCAL, location=location, remote_status='hybrid') == [expected]


@pytest.mark.parametrize('location, expected', [
    ('Toronto, Ontario', False), ('London, England', False), ('Dublin, Ireland', False),
    ('LATAM', False), ('Asia Pacific', False), ('European Union', False), ('EMEA', False),
    ('São Paulo, Brazil', False), ('Cape Town, South Africa', False), ('Paris', False),
    ('Vancouver, BC', False), ('Bangalore, Karnataka, India', False),
    ('Mexico City, Mexico', False), ('Sydney NSW', False), ('Munich', False),
    ('North America', True), ('United States of America', True), ('Los Angeles CA', True),
    ('US - New York', True), ('San Francisco Bay Area', True), ('Canada | Boston, MA', True),
    ('California, United States', True), ('USA (Remote)', True), ('New Zealand', False),
    ('', None), ('Multiple locations', None), ('CA', None),
])
def test_remote_regions(location, expected):
    assert results(REMOTE, location=location, remote_status='remote') == [expected]


@pytest.mark.parametrize('location, description, mode, expected', [
    ('US', 'This role requires three days per week at our office.', 'remote', False),
    ('US', 'Employees must report to our office twice a week.', 'remote', False),
    ('Boston, MA', 'This is a hybrid position.', 'remote', False),
    ('United States', 'Work arrangement: Hybrid', 'remote', False),
    ('New York, NY', 'Onsite attendance is required.', 'unknown', False),
    ('New York, NY', 'Must be within commuting distance of our NYC office.', 'unknown', False),
    ('US', 'This is an in-person position.', 'remote', False),
    ('US', 'No office attendance required. This role is fully remote.', 'unknown', True),
    ('US', 'This is a remote position.', 'unknown', True),
    ('US', 'Our platform handles hybrid cloud deployments.', 'remote', True),
    ('US', 'Experience managing remote teams.', 'unknown', None),
    ('Boston, MA', '', 'unknown', None),
    ('Toronto, ON', '', 'unknown', False),
    ('EMEA', '', 'unknown', False),
    ('Remote - US', 'This position is open only to candidates based in Canada.', 'remote', False),
    ('Remote - US', 'Applicants must reside in the UK to be considered.', 'remote', False),
    ('Remote - US', 'Our headquarters are in Berlin.', 'remote', True),
    ('Hybrid or remote - US', '', 'unknown', True),
])
def test_remote_evidence(location, description, mode, expected):
    assert results(REMOTE, location=location, remote_status=mode, description=description) == [expected]


def test_unknown_mode_cannot_fix_a_city_conflict():
    hybrid = LOCAL.model_copy(update={'local_workplace': ['Hybrid']})
    assert results(hybrid, location='Chicago, IL') == [False]
    assert results(hybrid, location='Boston, MA') == [None]
    assert results(hybrid, location='Boston, MA', remote_status='onsite') == [False]
    assert results(hybrid, location='Boston, MA', remote_status='remote') == [False]


def test_city_match_with_an_optional_remote_arrangement():
    assert results(LOCAL, location='Boston, MA (Hybrid or Remote)') == [True]
    assert results(LOCAL, location='Boston, MA', description='Manage a fully remote team.') == [True]
    assert results(LOCAL, location='Boston, MA', title='Hybrid Cloud Manager') == [True]
    assert results(LOCAL, location='US', description='This role is based in our Chicago office.') == [False]


@pytest.mark.parametrize('title, expected', [
    ('Director of Contract Operations', None), ('Contract Compliance Lead', None),
    ('Contract Negotiation Manager', None), ('Government Contract Analyst', None),
    ('Operations Lead (Contract)', False), ('Operations Lead - 6 month contract', False),
    ('Operations Lead (Full Time)', True),
])
def test_employment_evidence(title, expected):
    criteria = LOCAL.model_copy(update={'employment_types': ['Full-time']})
    assert results(criteria, location='Boston, MA', title=title) == [True, expected]


@pytest.mark.parametrize('salary, description, expected', [
    ('USD 140k annual', 'Annual base salary: $65k-$90k. OTE is $140k.', False),
    ('USD 75k annual', 'Annual base pay: $95k-$120k plus bonus.', True),
    (None, 'Annual base salary is $70k-$90k, plus equity and benefits.', False),
    (None, 'Annual salary: $80k including bonus.', None),
    (None, 'Annual salary: $80k including commission.', None),
    ('USD 75k annual OTE', 'Annual benefits: $12k.', None),
    (None, 'Annual base salary starts at $75k.', None),
    (None, 'Annual base salary: $75k-$120k. Annual bonus $15k.', True),
])
def test_base_pay(salary, description, expected):
    criteria = REMOTE.model_copy(update={'salary_min': 100000})
    assert results(criteria, location='Remote - US', salary=salary, description=description) == [True, expected]


@pytest.mark.parametrize('location, description, expected', [
    ('Remote - US', 'Candidates must work in the United States.', True),
    ('Remote - US', 'Candidates must work in the Boston office.', False),
    ('Remote - US', 'This role is hybrid, with three days in the office.', False),
    ('Remote - US', 'This is not a remote position.', False),
    ('Remote - US', 'Workplace type: On-site', False),
    ('Remote - US', 'Our team works remotely. Location: Remote.', True),
    ('Remote - US', 'Location: Remote. You must be based in Canada.', False),
    ('Remote - Canada', 'The position supports US customers.', False),
    ('Remote - US', 'Applicants must be located in the following states: NY, NJ or CT.', True),
    ('Remote - EU', '', False),
    ('Remote - United Kingdom (UK)', '', False),
    ('Remote - London, UK / Boston, MA', '', True),
    ('Remote - US (Eastern Time)', '', True),
    ('Remote - US or Canada', '', True),
    ('Remote - Mountain Time', '', None),
])
def test_remote_policy_vs_incidental_words(location, description, expected):
    assert results(REMOTE, location=location, description=description) == [expected]


def test_multiple_work_arrangements_are_alternatives():
    assert results(REMOTE, location='Chicago, IL (Hybrid); Remote - US') == [True]
    assert results(LOCAL, location='Boston, MA (Hybrid); Remote - Canada') == [True]
    assert results(LOCAL, location='Seattle, WA (Hybrid); Remote - Boston, MA') == [False]
    assert results(REMOTE, location='Chicago, IL (Hybrid); Remote - Canada') == [False]
    assert results(REMOTE, location='Remote - US (Hybrid)') == [False]


def test_country_only_unknown_mode():
    assert results(REMOTE, location='United States', description='Candidates must be based in Canada.') == [False]
    assert results(LOCAL, location='US', description='This role is based in Chicago, IL.') == [False]
    assert results(LOCAL, location='US', description='This role is based in Boston, MA.') == [True]


def test_employment_in_prose():
    criteria = LOCAL.model_copy(update={'employment_types': ['Full-time']})
    for description, expected in [
        ('This is a contract compliance role.', None),
        ('Manage contract negotiations and temporary staffing.', None),
        ('This is a 12-month contract position.', False),
        ('Employment type: Contract.', False),
        ('This is a full-time position managing contracts.', True),
    ]:
        assert results(criteria, location='Boston, MA', description=description) == [True, expected]


def test_pay_with_variable_components():
    criteria = REMOTE.model_copy(update={'salary_min': 100000})
    for description, expected in [
        ('Annual salary: $85k, including bonus.', None),
        ('Annual salary: $85k (including bonus).', None),
        ('Annual base salary: $85k plus bonus.', False),
        ('Annual base salary: $85k-$110k. Total compensation $140k.', True),
    ]:
        assert results(criteria, location='Remote - US', description=description) == [True, expected]


@pytest.mark.parametrize('location, expected', [
    ('Toronto, ON; CA', False),
    ('Berlin; DE', False),
    ('London; GB', False),
    ('Bengaluru, Karnataka; IN', False),
    ('New York, NY; US', True),
    ('Austin, TX; CA', True),
    ('Toronto, ON; US', True),
    ('Toronto, ON; Unknown', None),
    ('Remote - CA', None),
])
def test_country_code_after_city(location, expected):
    assert results(REMOTE, location=location, remote_status='remote') == [expected]


@pytest.mark.parametrize('salary, description, expected', [
    (None, '', False),
    ('USD 190k-260k annual', '', False),
    ('USD 200k-260k annual', '', True),
    ('USD from 205000 year', '', True),
    ('USD up to 300000 year', '', False),
    ('USD 250k annual OTE', '', False),
    ('USD 250k annual', 'On-target earnings: USD 250k annually.', False),
    ('CAD 250000-300000 year', '', False),
    ('USD 250/hour', '', False),
    ('$210k-250k', '', False),
    (None, 'Annual base salary is $200k-$230k plus equity and bonus.', True),
    (None, 'Annual base salary starts at USD 210,000.', True),
    (None, 'Annual base salary: $170k-$220k. OTE: $300k.', False),
    (None, 'Annual base salary: $210k-$220k. OTE: $300k.', True),
    (None, 'Annual base pay: $210k-$240k. Annual base pay: $190k-$220k.', False),
    (None, 'Annual base pay: $210k-$240k. Annual base pay: up to $320k.', False),
    (None, 'Base salary range for this role is USD 200,000 to 245,000 per year.', True),
    (None, 'Annual total compensation: USD 250k.', False),
    (None, 'Annual bonus: USD 220k.', False),
    (None, 'Annual salary: USD 240k including commission.', False),
])
def test_published_floor_requires_a_comparable_lower_bound(salary, description, expected):
    criteria = REMOTE.model_copy(update={'salary_min': 200000, 'require_published_floor': True})
    assert results(criteria, location='Remote - US', salary=salary, description=description) == [True, expected]


def test_floor_is_opt_in_and_inactive_at_zero():
    normal = REMOTE.model_copy(update={'salary_min': 200000})
    assert results(normal, location='Remote - US', salary='USD 180k-220k year') == [True, True]
    assert results(normal, location='Remote - US') == [True, None]
    no_floor = REMOTE.model_copy(update={'salary_min': 0, 'require_published_floor': True})
    assert results(no_floor, location='Remote - US') == [True]


@pytest.mark.parametrize('location, regions, expected', [
    ('Canada; Canada', ['Canada'], None),
    ('United States; US', ['US'], None),
    ('Canada', ['US'], False),
    ('Seattle; United States', ['US'], False),
    ('Toronto; Canada', ['Canada'], False),
])
def test_mixed_search_unknown_mode(location, regions, expected):
    mixed = LOCAL.model_copy(update={'remote_ok': True, 'remote_regions': regions})
    assert results(mixed, location=location) == [expected]


@pytest.mark.parametrize('description', [
    'The position requires working on-site at our headquarters.',
    'You will be required to be in the office at least twice weekly.',
    'This role follows a hybrid schedule with two days onsite.',
    'We work in the office 3 days per week.',
    'This position requires 3 days/week onsite.',
    'Employees are expected to be onsite three days a week.',
    'This position is based out of our Boston office.',
    'The work location is on-site in Denver.',
    'Remote work is not an option for this role.',
    'This is an office-based role.',
    'This role cannot be performed remotely.',
    'Hybrid in our Denver office, 3 days a week.',
])
def test_remote_only_office_requirements(description):
    assert results(REMOTE, location='United States', remote_status='remote', description=description) == [False]


@pytest.mark.parametrize('description', [
    'No regular office attendance is required.',
    'This role does not require working on-site.',
    'You are not required to be in the office.',
    'Remote employees may visit our office twice a week.',
    'You will support on-site staff and hybrid teams.',
    'Our customer is based out of our Boston office.',
])
def test_remote_only_incidental_office_references(description):
    assert results(REMOTE, location='United States', remote_status='remote', description=description) == [True]


def test_country_only_hybrid_resolves_office_from_description():
    assert results(LOCAL, location='United States; US', remote_status='hybrid',
                   description='Hybrid in our Denver office, 3 days a week.') == [False]
    assert results(LOCAL, location='United States; US', remote_status='hybrid',
                   description='Hybrid in our Boston office, 3 days a week.') == [True]


@pytest.mark.parametrize('location, expected', [
    ('Berlin, DE', False), ('Bengaluru, IN', False), ('Toronto, CA', False),
    ('Indianapolis, IN', True), ('Wilmington, DE', True), ('San Diego, CA', True),
    ('Ontario, Canada', False), ('British Columbia', False),
    ('Remote - Europe (CET)', False), ('UK-based only', False),
    ('Work from anywhere in Canada', False), ('Remote - South America', False),
    ('Remote - Asia', False), ('Remote - Australia / New Zealand', False),
])
def test_remote_international_qualification(location, expected):
    assert results(REMOTE, location=location, remote_status='remote') == [expected]


@pytest.mark.parametrize('description', [
    'This role is only available to candidates residing in Canada.',
    'You must be based in the United Kingdom for this position.',
    'Candidates must work from Canada.',
    'Work remotely from anywhere in Germany.',
])
def test_explicit_remote_hiring_area(description):
    assert results(REMOTE, location='Remote', description=description) == [False]


def test_unlisted_strict_floor_explains_the_cut():
    strict = REMOTE.model_copy(update={'require_published_floor': True, 'salary_min': 120000})
    met, evidence = constraints(replace(JOB, location='Remote - US'), strict, FinderPreferences())[-1]
    assert met is False and 'base' in evidence.lower() and '$120,000' in evidence


def test_generic_home_work_requirement_does_not_erase_country():
    assert results(REMOTE, location='Remote - Canada', description='You must work from home.') == [False]


@pytest.mark.parametrize('text', [
    '**Base Salary Range:** **$200,000 – $240,000**',
    '### Base pay range\n\n- **$215,000 - $265,000**\n- Equity eligible',
    '__Base salary__\nUSD 210K to 250K\n**OTE**\n$350,000',
    'The base salary range for this position is $205,000-$240,000, depending on experience.',
    'The expected base salary range for this role in the United States is $200,000 to $280,000.',
    'We anticipate a base salary of between $210,000 and $250,000 for this position.',
    'Base salary range (USD): 215,000 – 245,000',
    'Base Salary: $220,000.00 — $260,000.00 USD + bonus + equity.',
    'Base pay: $215k–$240k | OTE: $320k–$360k.',
    'OTE: $350k. Base salary: $210k-$245k. Bonus: $30k.',
    'Base salary: $205k-$225k, plus an annual bonus of $10,000.',
    'Annual base salary for this position is expected to be USD 210,000 - 225,000.',
    'Base salary range:\n$210,000 –\n$260,000 per year',
    '**Base Salary** | **$210,000 &ndash; $225,000**',
    'The US base salary range for this full-time position is $210,000 - $250,000 + benefits.',
    'Base salary: US$210,000 to US$250,000.',
])
def test_formatted_published_base(text):
    strict = REMOTE.model_copy(update={'salary_min': 200000, 'require_published_floor': True})
    assert results(strict, location='Remote - US', description=text) == [True, True]


@pytest.mark.parametrize('text', [
    '**Base pay**\n$85 - $120 per hour',
    'Hourly base salary range: $100 - $220',
    'Base salary range: $210,000 to $240,000 per month',
    'Base salary: CAD $210,000 - $245,000',
    'Base pay: $210,000–$250,000 AUD',
    'Base salary: C$210,000-C$270,000',
    'Base salary: €210,000 – €270,000',
    'Base pay: $225,000 - €250,000',
    'Base salary: 220,000 - 270,000',
    'Base salary: $90-$120',
    'Base salary: competitive\n**OTE**\n$300,000 – $350,000',
    'Base salary: not disclosed. Sign-on bonus: $20,000.',
    'Base salary\nAnnual bonus of $215,000',
    'Base pay: competitive, plus $250,000 in equity',
    'On-target earnings (OTE): $260,000-$320,000',
    'Salary range (OTE): $210,000 - $230,000',
    'Total compensation (base salary plus commission): $225,000-$250,000.',
    'Annual salary: $240k including a $40k bonus.',
    'Base salary is negotiable. Manage a $300,000 budget.',
    'Base salary\n\n$240,000 in annual sales targets',
    'Base salary: $220,000 and $250,000 in equity.',
])
def test_uncertain_pay_is_not_an_annual_base(text):
    for strict, expected in [(True, False), (False, None)]:
        criteria = REMOTE.model_copy(update={'salary_min': 200000, 'require_published_floor': strict})
        assert results(criteria, location='Remote - US', description=text) == [True, expected]


@pytest.mark.parametrize('text, strict, normal', [
    ('**Base salary:** $180k-$220k. OTE: $350k.', False, True),
    ('**Base salary:** $150k-$180k. OTE: $350k.', False, False),
    ('Base salary: up to $280,000.', False, True),
    ('Base salary starts at $205,000 annually.', True, None),
    ('Base pay: $230K-$250K\nBase pay: $185K-$220K', False, True),
])
def test_formatted_pay_bounds(text, strict, normal):
    for required, expected in [(True, strict), (False, normal)]:
        criteria = REMOTE.model_copy(update={'salary_min': 200000, 'require_published_floor': required})
        assert results(criteria, location='Remote - US', description=text) == [True, expected]


@pytest.mark.parametrize('text', [
    'Base salary: $220,000-$250,000 (CAD) plus benefits',
    'Base salary: $210,000-$250,000 (monthly) + bonus',
    'Base salary: $210,000-$250,000 OTE',
    'Base salary: $210,000-$250,000 (including commissions)',
    'Base salary: $210,000-$250,000, paid in Canadian dollars plus bonus',
    'Base salary: $210,000-$250,000\nper month',
    'Base salary: $210,000-$250,000\nCAD',
    'Base salary: $210,000-$250,000\n(OTE)',
    'Base salary: $210,000-$250,000 plus commission (CAD)',
    'Base salary is not available\n$250,000 - $275,000',
])
def test_base_qualifiers_survive_cleanup(text):
    for required, expected in [(True, False), (False, None)]:
        criteria = REMOTE.model_copy(update={'salary_min': 200000, 'require_published_floor': required})
        assert results(criteria, location='Remote - US', description=text) == [True, expected]


@pytest.mark.parametrize('text', [
    'The base salary range for this position in the U.S. is $215,000 to $235,000.',
    'Base salary (USD): $220,000-$255,000 plus bonus.',
    'Base salary range: $210,000 - $230,000, and may include equity.',
    'Base salary: $210,000 to $240,000 (plus stock options).',
    'Base salary: $220,000-$250,000 (OTE: $315,000)',
    'The anticipated annual base salary range for this role is **$205,000–$230,000**.',
    'Base salary: **$210,000** to **$240,000**, based on skills and experience.',
])
def test_recruiter_base_qualifiers(text):
    strict = REMOTE.model_copy(update={'salary_min': 200000, 'require_published_floor': True})
    assert results(strict, location='Remote - US', description=text) == [True, True]


@pytest.mark.parametrize('salary, description, location, expected', [
    ('**Base salary range**\n$215,000 - $230,000', '', 'Remote - US', True),
    ('$215,000-$230,000', '', 'Remote - US', False),
    (None, 'Base salary: $215,000-$230,000', 'Remote - Canada', False),
    (None, 'Base salary: USD $215,000-$230,000', 'Remote - Canada', True),
    ('USD 300k annual OTE', 'Base: $210,000 - $230,000', 'Remote - US', True),
    (None, '**Base range:** $205K–$230K\n**OTE:** $320K', 'Remote - US', True),
    (None, 'Customer base: $250,000-$380,000', 'Remote - US', False),
    (None, 'Annual base salary: $210,000-$250,000\n**Bonus**\n$40,000', 'Remote - US', True),
    (None, 'Base pay: $205k-$225k\n**Base pay:** $190k-$230k', 'Remote - US', False),
])
def test_structured_and_shorthand_pay(salary, description, location, expected):
    strict = REMOTE.model_copy(update={'salary_min': 200000, 'require_published_floor': True,
                                       'remote_regions': []})
    assert results(strict, location=location, description=description, salary=salary) == [True, expected]
