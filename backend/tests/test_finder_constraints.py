"""Synthetic Finder postings only."""
from dataclasses import replace

import pytest

from career_agent.finder.constraints import constraints
from career_agent.finder.criteria import Criteria, JobRecord
from career_agent.finder.preferences import FinderPreferences

JOB = JobRecord('Example', 'Engineer', 'Remote - US', '', None, '', 'test', 'test')


class Selections(Criteria):
    employment_types: list[str] = []
    open_to_relocation: bool = False


def check(job=JOB, prefs=None, **criteria):
    results = constraints(job, Selections(enabled_routes=[], **criteria), prefs or FinderPreferences())
    assert all(note and len(note) <= 240 and len(note.splitlines()) == 1 for _, note in results)
    return [value for value, _ in results]


@pytest.mark.parametrize('location, regions, expected', [
    ('Remote - TX', ['US'], True),
    ('Remote - California', ['USA'], True),
    ('Remote - U.S.A.', ['United States'], True),
    ('Remote - United Kingdom', ['UK'], True),
    ('Remote - Toronto, Canada', ['US'], False),
    ('Remote - EMEA', ['US'], False),
    ('Remote - North America', ['Canada'], True),
    ('Remote - Canada / US', ['US'], True),
    ('Remote - Worldwide', ['Germany'], True),
    ('Remote - Seattle, WA', ['Texas'], False),
    ('Remote', ['US'], None),
    ('Remote - CA', ['US'], None),
    ('Remote - unknown', [], True),
])
def test_remote(location, regions, expected):
    assert check(replace(JOB, location=location), remote_regions=regions) == [expected]


@pytest.mark.parametrize('place, wanted, expected', [
    ('NYC', 'New York, NY', True),
    ('San Jose, CA', 'SF Bay Area', True),
    ('Washington, D.C.', 'District of Columbia', True),
    ('San Francisco, California', 'CA, US', True),
    ('Austin, TX', 'Chicago', False),
    ('Springfield, IL', 'Springfield, MA', False),
    ('United States', 'Boston', None),
    ('', 'Boston', None),
])
def test_local(place, wanted, expected):
    assert check(replace(JOB, location=place, remote_status='onsite'), locations=[wanted]) == [expected]


def test_workplace_conflicts_and_relocation():
    job = replace(JOB, remote_status='remote', location='Boston, MA',
                  description='This is a hybrid role. Three days a week in the office.')
    assert check(job, local_workplace=[]) == [False]
    assert check(job, local_workplace=['Hybrid'], locations=['Boston']) == [True]
    assert check(job, local_workplace=['On-site'], locations=['Boston']) == [False]
    assert check(job, locations=['Dallas'], open_to_relocation=True) == [None]
    assert check(JOB, remote_ok=False, locations=['New York']) == [False]
    assert check(replace(JOB, description='Applicants must reside in Canada.')) == [False]
    assert check(replace(JOB, description='Must live in Texas or Florida.'), remote_regions=['Ohio']) == [False]


@pytest.mark.parametrize('salary, description, expected', [
    ('USD 85k-105k year', '', True),
    ('USD 70k-99k year', '', False),
    ('USD 70k-99k year', 'Benefits include $500 for training.', False),
    (None, 'Annual base salary: $70k-$90k plus benefits. OTE $130k.', False),
    (None, 'Annual base pay: $90,000 to $120,000. Bonus $5k.', True),
    (None, 'Annual salary: $80k-$90k. Annual salary: $100k-$130k.', True),
    (None, 'Annual salary: $80k-$90k. Salary from $95k annually.', None),
    ('USD 75k annual OTE', '', None),
    ('Annual salary USD 75,000 OTE', '', None),
    ('CAD 75k annual', '', None),
    ('USD 50/hour', '', None),
    ('$80k+', '', None),
    (None, 'Annual benefits allowance: $4,000.', None),
    (None, 'Annual salary: competitive. Health benefits $200 per month.', None),
])
def test_pay(salary, description, expected):
    assert check(replace(JOB, salary=salary, description=description), salary_min=100000) == [True, expected]


def test_currency_and_ceiling():
    assert check(replace(JOB, location='Remote - Canada', salary='$75k annual'), salary_min=100000) == [False, None]
    assert check(replace(JOB, salary='USD 120k-150k annual'), experience_levels=['Entry'],
                 associate_pay_ceiling=120000) == [True, False]
    assert check(replace(JOB, salary='USD up to 120k annual'), experience_levels=['Associate'],
                 associate_pay_ceiling=100000) == [True, None]


@pytest.mark.parametrize('kind, title, expected', [
    ('FULL_TIME', 'Engineer', True), ('Part-time', 'Engineer', False),
    ('Contract', 'Engineer', True), ('Internship', 'Engineer', False),
    ('Temporary', 'Engineer', False), (None, 'Engineer (Contract)', True),
    (None, 'Contract Manager', None), (None, 'Engineer', None),
])
def test_employment(kind, title, expected):
    assert check(replace(JOB, employment_type=kind, title=title), employment_types=['Full-time', 'Contract']) == [True, expected]


@pytest.mark.parametrize('description, expected', [
    ('Must be authorized to work in the US without current or future sponsorship.', [True, False]),
    ('Must be authorized to work in the U.S. without sponsorship now or in the future.', [True, False]),
    ('US work authorization required.', [True]),
    ('Must have the right to work in Canada.', [False]),
    ('Must be a US citizen.', [False]),
    ('US citizenship preferred.', []),
    ('Must be a US citizen or permanent resident.', [None]),
    ('Must hold an active security clearance.', [None]),
    ('US visa sponsorship is available.', [True]),
    ('Must be authorized to work in the US with or without sponsorship.', [True, None]),
])
def test_explicit_country_without_location(description, expected):
    prefs = FinderPreferences(work_authorization={
        'US': dict(authorized=True, citizen=False, needs_sponsorship=True), 'Canada': dict(authorized=False)})
    assert check(replace(JOB, location='', description=description), prefs)[1:] == expected


def test_eligibility_does_not_infer_credentials():
    prefs = FinderPreferences(work_authorization={'US': dict(authorized=True)})
    assert check(replace(JOB, description='US citizenship required. No visa sponsorship.'), prefs) == [True, None, None]
    assert check(replace(JOB, description='Must be authorized to work.'), FinderPreferences()) == [True, None]
    assert check(replace(JOB, description='Security clearance required.'),
                 FinderPreferences(can_meet_clearance=False)) == [True, False]


@pytest.mark.parametrize('text, expected', [
    ('We cannot sponsor now or in the future.', False),
    ('We cannot provide visa sponsorship.', False),
    ('No current or future visa sponsorship.', False),
    ('Applicants must not require sponsorship now or in the future.', False),
    ('Visa sponsorship available.', True),
    ('Will you require sponsorship now or in the future?', None),
    ('', None),
])
def test_sponsorship(text, expected):
    prefs = FinderPreferences(work_authorization={'US': dict(needs_sponsorship=True)})
    assert check(replace(JOB, description=text), prefs) == [True, expected]


@pytest.mark.parametrize('location, description, allowed, expected', [
    ('Remote - US', 'Must reside in CA, NY, or TX.', 'Texas', True),
    ('Remote - US', 'Must reside in CA, NY, or TX.', 'Ohio', False),
    ('Remote - US', 'We cannot hire in California.', 'San Diego, CA', False),
    ('Remote - US except California', '', 'Oregon', True),
    ('Remote - US except California', '', 'California', False),
    ('Remote - US', 'Must be located in the United Kingdom.', 'US', False),
    ('Remote - Canada, US', '', 'US', True),
])
def test_hiring_boundaries(location, description, allowed, expected):
    assert check(replace(JOB, location=location, description=description), remote_regions=[allowed]) == [expected]


def test_active_clearance_is_a_separate_fact():
    job = replace(JOB, description='Must hold an active security clearance.')
    assert check(job, FinderPreferences(can_meet_clearance=True)) == [True, None]


def test_no_future_with_intervening_words():
    prefs = FinderPreferences(work_authorization={'US': dict(needs_sponsorship=True)})
    job = replace(JOB, description='Candidates must not, now or in the future, require visa sponsorship.')
    assert check(job, prefs) == [True, False]


def test_conflicting_ote_and_base():
    job = replace(JOB, salary='USD 150k annual OTE',
                  description='Annual base salary: $80k-$90k + commission. Benefits include a $500 stipend.')
    assert check(job, salary_min=100000) == [True, False]
    assert check(replace(JOB, salary='Annual OTE salary $80k'), salary_min=100000) == [True, None]


def test_country_scopes_separate_sponsorship_sentence():
    job = replace(JOB, location='', description='Must be authorized to work in the United States. No visa sponsorship.')
    prefs = FinderPreferences(work_authorization={'US': dict(authorized=True, needs_sponsorship=True)})
    assert check(job, prefs) == [None, True, False]


def test_alternative_permits():
    job = replace(JOB, location='', description='Must be authorized to work in the US or Canada.')
    prefs = FinderPreferences(work_authorization={'US': dict(authorized=False)})
    assert check(job, prefs) == [None, None]
