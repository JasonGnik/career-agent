from datetime import date

import pytest

from career_agent.finder.criteria import Criteria, record, rejection
from career_agent.finder.rule_profile import Profile


def test_listed_city_wins_over_incidental_description_locations():
    job = record(dict(location='Chicago, IL', remote_status='hybrid',
                      description='If you plan to work from Boston, MA, review our privacy notice.'))
    profile = Profile(locations={'tiers': [['chicago_il']]})
    assert rejection(job, Criteria(enabled_routes=[], rule_profile=profile), date.today()) is None


@pytest.mark.parametrize('listing', [
    dict(location='Remote - North America', country_codes=['CA']),
    dict(location='Remote', country_codes=['BR']),
    dict(location='Remote, London, UK'),
    dict(location='Remote in Toronto, Ontario, Canada'),
    dict(location='Remote within India'),
    dict(location='EMEA - France Home Office; United States', board='freehire'),
    dict(location='Regional - Australia Home Office; United States', board='freehire'),
    dict(location='Remote - UK; United States', board='freehire'),
    dict(location='Mexico City, Mexico'),
    dict(location='San Jose, Costa Rica'),
    dict(location='Remote - Europe'),
    dict(location='Berlin; United States', source_location='Berlin', country_codes=['de', 'us']),
    dict(location='Toronto; Canada; United States', board='freehire'),
])
@pytest.mark.parametrize('legacy', [True, False])
def test_foreign_roles_are_not_remote_us(listing, legacy):
    profile = Profile(locations={'tiers': [['remote_us']]})
    criteria = Criteria(enabled_routes=[], rule_profile=None if legacy else profile)
    job = record(dict(remote_status='remote', **listing))
    assert rejection(job, criteria, date.today()) == 'locations'


@pytest.mark.parametrize('listing', [
    dict(location='Remote', country_codes=['ca', 'us']),
    dict(location='Remote - Canada or United States'),
    dict(location='Remote', country_codes=[]),
    dict(location='Remote - San Jose, CA'),
    dict(location='Remote - New Mexico'),
    dict(location='Remote - Ontario, CA'),
    dict(location='Remote - London KY'),
    dict(location='Remote - Vancouver, WA'),
    dict(location='Remote - London & San Francisco'),
    dict(location='Remote - Chicago / Paris, FR'),
    dict(location='Remote - Mexico & San Francisco'),
    dict(location='Remote - Texas / Canada'),
])
def test_us_or_unrestricted_roles_stay_eligible(listing):
    profile = Profile(locations={'tiers': [['remote_us']]})
    assert rejection(record(listing), Criteria(enabled_routes=[], rule_profile=profile), date.today()) is None
