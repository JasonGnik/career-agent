"""A match needs comparable job evidence, including the units and the relevant country."""
import pytest

from career_agent.criteria import criteria_from_facts, match_criteria


def test_four_of_five_with_travel_miss():
    criteria = {'target_roles': ['Designer'], 'remote': ['remote'], 'salary_floor': {'amount': 140000, 'currency': 'USD'},
                'travel_limit': 25, 'company_sizes': ['101-500']}
    job = {'title': 'Senior Designer', 'remote_status': 'remote', 'salary_min': 130000, 'salary_max': 140000,
           'salary_currency': 'USD', 'salary_period': 'year', 'company_size': 120,
           'description': 'Team members are expected to travel up to 30%.'}
    result = match_criteria(job, criteria)
    assert (result.met, result.total) == (4, 5)
    travel = next(item for item in result.items if item.criterion == 'travel_limit')
    assert travel.status == 'miss' and travel.detail == 'Travel up to 30% vs your limit 25%.'
    assert travel.job_evidence == 'travel up to 30%' and travel.job_evidence in job['description']
    assert all(item.job_evidence for item in result.items)


def test_absent_job_data_keeps_every_requested_criterion_unknown():
    criteria = {'target_roles': ['Designer'], 'remote': ['onsite'], 'locations': ['Toronto'],
                'travel_limit': 0, 'salary_floor': {'amount': 145000, 'currency': 'CAD'},
                'company_sizes': ['small'], 'start_date': '2027-01-10', 'visa_sponsorship': {'Canada': True},
                'deal_breakers': ['night shifts'], 'industries': ['education']}
    match = match_criteria({}, criteria)
    assert (match.met, match.total) == (0, len(criteria))
    assert all(i.status == 'unknown' and i.job_evidence is None for i in match.items)
    assert match_criteria({}, {}).total == 0


@pytest.mark.parametrize(('criterion', 'job', 'expected'), [
    ({'salary_floor': {'amount': 120000, 'currency': 'CAD'}},
     {'salary_min': 150000, 'salary_period': 'annual', 'salary_currency': 'CAD'}, 'unknown'),
    ({'salary_floor': {'amount': 120000, 'currency': 'CAD'}},
     {'salary_max': 125000, 'salary_period': 'annual', 'salary_currency': 'USD'}, 'unknown'),
    ({'salary_floor': {'amount': 120000, 'currency': 'CAD'}},
     {'salary_max': 60, 'salary_period': 'hourly', 'salary_currency': 'CAD'}, 'unknown'),
    ({'salary_floor': {'amount': 120000, 'currency': 'CAD'}},
     {'salary_max': 119000, 'salary_period': 'annual', 'salary_currency': 'CAD'}, 'miss'),
    ({'target_roles': ['Engineer']}, {'title': 'Engineering Manager'}, 'miss'),
    ({'remote': ['hybrid', 'onsite']}, {'remote_status': 'remote'}, 'miss'),
    ({'locations': ['Toronto']}, {'location': 'Toronto, ON'}, 'met'),
    ({'locations': ['Toronto']}, {'location': 'Seattle, WA', 'remote_status': 'onsite'}, 'miss'),
    ({'locations': ['Toronto']}, {'location': 'Canada', 'remote_status': 'remote'}, 'unknown'),
    ({'travel_limit': 0}, {'travel_percent': 0}, 'met'),
    ({'travel_limit': 0}, {'description': 'Save 40% using the corporate travel portal.'}, 'unknown'),
    ({'company_sizes': ['51-200']}, {'company_size': '201-500 employees'}, 'miss'),
    ({'company_sizes': ['51-200']}, {'company_size': '100-250'}, 'unknown'),
    ({'company_sizes': ['500+']}, {'company_size': '1,000+'}, 'met'),
    ({'start_date': '2027-01-10'}, {'start_date': '2027-01-09'}, 'miss'),
    ({'start_date': '2027-01-10'}, {'start_date': '2027-01-10'}, 'met'),
    ({'start_date': '2027-01-10'}, {'start_date': 'ASAP'}, 'unknown'),
    ({'visa_sponsorship': {'Canada': True}}, {'country': 'Canada', 'description': 'No visa sponsorship.'}, 'miss'),
    ({'visa_sponsorship': {'Canada': True}}, {'country': 'Canada', 'description': 'We offer visa sponsorship.'}, 'met'),
    ({'visa_sponsorship': {'Canada': True}}, {'country': 'Canada', 'description': 'May consider sponsorship.'}, 'unknown'),
    ({'visa_sponsorship': {'Canada': True}}, {'country': 'United States', 'visa_sponsorship': True}, 'unknown'),
    ({'deal_breakers': ['night shifts']}, {'description': 'The schedule includes night shifts weekly.'}, 'miss'),
    ({'deal_breakers': ['night shifts']}, {'description': 'Join our team!'}, 'unknown'),
])
def test_individual_comparisons(criterion, job, expected):
    result = match_criteria(job, criterion)
    assert result.total == 1 and result.items[0].status == expected
    if expected != 'unknown':
        assert result.items[0].job_evidence


def test_weak_raw_values_and_declines_do_not_create_match_constraints():
    facts = [
        {'key': 'criteria.travel_limit', 'value': None, 'confidence': 0, 'status': 'active'},
        {'key': 'criteria.salary_floor', 'value': None, 'confidence': 1, 'status': 'declined'},
        {'key': 'criteria.locations', 'value': ['Example City'], 'confidence': 1, 'status': 'conflict'},
        {'key': 'criteria.deal_breakers', 'value': [], 'confidence': 1, 'status': 'active'},
        {'key': 'application.visa_sponsorship.Canada', 'value': True, 'confidence': 1, 'status': 'active'},
        {'key': 'application.visa_sponsorship.Spain', 'value': False, 'confidence': 1, 'status': 'active'},
    ]
    criteria = criteria_from_facts(facts)
    assert criteria == {'deal_breakers': [], 'visa_sponsorship': {'Canada': True, 'Spain': False}}
    assert match_criteria({'country': 'Spain', 'visa_sponsorship': False}, criteria).total == 0


def test_qualified_offers_and_lower_bounds_are_not_confirmed_matches():
    need = {'visa_sponsorship': {'Canada': True}}
    for policy, status in [('No visa sponsorship available.', 'miss'), ('We do not sponsor visas.', 'miss'),
                           ('The employer does not offer visa sponsorship for this role.', 'miss'),
                           ('We offer visa sponsorship for senior roles only.', 'unknown'),
                           ('No sponsorship required to apply.', 'unknown')]:
        match = match_criteria({'country': 'Canada', 'description': policy}, need)
        assert match.items[0].status == status
    assert match_criteria({'description': 'Travel: up to 30%.'}, {'travel_limit': 25}).items[0].status == 'miss'
    for description in ('At least 20% travel.', 'Travel 10% to 40%.'):
        assert match_criteria({'description': description}, {'travel_limit': 25}).items[0].status == 'unknown'
