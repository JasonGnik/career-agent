from datetime import date

import pytest

from career_agent.finder.criteria import JobRecord
from career_agent.finder.facts import extract, job_families, pay_ceiling, travel_range, years_required


def facts(**fields):
    defaults = dict(title='', company='', location='', url='', posted_at=None,
                    description='', route='', board='')
    return extract(JobRecord(**(defaults | fields)), date(2026, 1, 15))


def test_site_metadata_stays_independent_of_the_title_and_years():
    job = facts(title='Senior Researcher', description='Four years of experience.', posted_at='2026-01-13')
    assert job.years == (4, 4)
    assert job.level is None
    assert job.age_days == 2
    assert facts(title='Researcher', site_seniority='Mid-Senior level').level == 'mid_senior_level'
    assert facts(site_seniority='Middle').level == 'associate'
    assert facts(employment_type='Part-Time').employment_type == 'part_time'
    assert facts(employment_type='Part-Time (20 hours/week)').employment_type == 'part_time'
    assert facts(employment_type='Part-Time (or Full-Time)').employment_type is None


def test_families_use_title_then_strongest_duty_phrases_and_respect_word_boundaries():
    assert job_families('Pre-Sales Specialist', 'You will automate deployments.') == ('sales_engineer',)
    assert job_families('Senior Service Partner', 'Write SQL, build dashboards, and run experiments.') == ('data_analyst',)
    assert job_families('Supporting Talent') == ()


@pytest.mark.parametrize('description, expected', [
    ('Experience: 2+ years. Director: 13 years of experience.', (2, 2)),
    ('Requires 3–7 years of experience building products.', (3, 7)),
    ('Minimum 6 years of experience, with 2 years of Python.', (6, 6)),
    ('Engineer I: 1 year of experience. Engineer IV: 12 years of experience.', (1, 1)),
    ('Analyst 1\n2 years of experience\nAnalyst 3\n9 years of experience', (2, 2)),
    ('Associate: 2–4 years\nDirector: 15 years', (2, 4)),
    ('Preferred qualifications:\n9+ years of experience.', None),
    ('Founded 22 years ago, our team is growing.', None),
    ('With over 27 years of experience in consulting, we are expanding.\n1–2 years of experience.', (1, 2)),
    ('Must be at least 18 years old.', None),
])
def test_experience_ranges_requirements_and_alternative_levels(description, expected):
    assert years_required(description) == expected


@pytest.mark.parametrize('description, expected', [
    ('Travel up to 15%–35% annually.', (15, 35)),
    ('Willing to travel to clients (up to 45%).', (45, 45)),
    ('65% international travel expected.', (65, 65)),
    ('No travel. Annual bonus of 20%.', (0, 0)),
    ('100% remote. May require travel.', None),
    ('Frequent travel, 100% remote.', None),
    ('15–35% of your time will be spent traveling.', (15, 35)),
])
def test_travel_percentage_belongs_to_the_trip(description, expected):
    assert travel_range(description) == expected


@pytest.mark.parametrize('site, expected', [
    ('Washington, D.C.', ('washington_dc',)), ('Arlington, VA', ('washington_dc',)),
    ('Las Vegas, Nevada', ('other',)), ('Arlington, TX', ('other',)), ('Seattle, Washington', ('seattle_wa',)),
    ('Palo Alto, CA', ('san_francisco_bay_area',)), ('NYC or Boston', ('new_york_ny', 'boston_ma')),
    ('Remote - US', ('remote_us',)), ('Remote - Canada', ('other',)),
    ('Not yet determined', ()),
])
def test_metros_and_hiring_regions(site, expected):
    assert facts(location=site).places == expected


def test_worksite_and_office_requirement_override_indexed_city_and_mode():
    site = facts(location='Seattle', remote_status='remote',
                 description='Must work from Chicago, IL 2 days a week.')
    assert (site.places, site.mode) == (('chicago_il',), 'hybrid')
    office = facts(location='Seattle', remote_status='remote',
                   description='This position is on-site in Chicago, IL.')
    assert (office.places, office.mode) == (('chicago_il',), 'on_site')
    generic = facts(location='Chicago', description='We work in teams of 5. Our offices are in Seattle, WA.')
    assert generic.places == ('chicago_il',)
    job = facts(location='Boston', remote_status='remote',
                description='This role is hybrid in our Denver office. We allow two weeks of fully remote work.')
    assert (job.places, job.mode) == (('denver_co',), 'hybrid')
    remote = facts(location='Austin, TX', remote_status='remote')
    assert (remote.places, remote.mode) == (('remote_us',), 'remote')


@pytest.mark.parametrize('description, expected', [
    ('The salary will be $47,000–$63,500, based on skills.', 63500),
    ('Base pay $31.75 per hour.', 31.75 * 2080),
    ('Annual salary starting at $50k.', None),
    ('Base salary CAD $60,000.', None),
    ('Bonus of $15,000.', None),
    ('Annual bonus of $15,000.', None),
    ('Salary floor: $55,000.', None),
    ('Pay range $50,000 – TBD.', None),
    ('Salary ranges from $55k to $80k.', 80000),
    ('Compensation range: $48-63k.', 63000),
])
def test_comparable_pay(description, expected):
    assert pay_ceiling(None, description) == expected


def test_mandatory_requirements_are_distinct_from_preferences():
    job = facts(description="Must hold active Top Secret/SCI clearance. Bachelor's degree or equivalent experience required. "
                "Must be a US citizen or permanent resident. We cannot sponsor visas.")
    assert job.clearance == 'top_secret_sci'
    assert job.degree == 'bachelor' and job.equivalent_experience
    assert job.citizen_required and job.permanent_resident_ok and job.sponsorship is False
    optional = facts(description="Master's degree preferred. No security clearance required.")
    assert optional.clearance is None and optional.degree is None
    assert facts(description='Scrum master certification required.').degree is None
    assert facts(description='Must hold an active Top-Secret clearance.').clearance == 'top_secret'
