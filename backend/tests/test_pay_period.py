import pytest
from career_agent.models import DiscoveredJob
from career_agent.filters import check_filters


@pytest.mark.parametrize('period', ['year','yearly','per year','annual'])
def test_equivalent_annual_periods_preserve_known_range_without_promising_offer(period):
    job=DiscoveredJob(title='Project Manager',company='Example',description='Coordinate projects.',url='https://example.com/jobs/1',salary_max=150000,salary_currency='USD',salary_period=period)
    check=next(c for c in check_filters(job.model_dump(),{'salary_min':90000,'salary_currency':'USD'}) if c['filter']=='salary_min')
    assert check['status']=='clear' and 'not guaranteed' in check['detail']


def test_hourly_salary_is_not_converted_to_annual():
    job=DiscoveredJob(title='Project Manager',company='Example',description='Coordinate projects.',url='https://example.com/jobs/1',salary_max=90,salary_currency='USD',salary_period='hourly')
    assert check_filters(job.model_dump(),{'salary_min':90000,'salary_currency':'USD'})[0]['status']=='unknown'
