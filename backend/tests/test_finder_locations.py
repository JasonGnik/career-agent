from datetime import date

import pytest

from career_agent.finder.criteria import Criteria, decide, record, rejection
from career_agent.finder.freehire import workplace_queries
from career_agent.finder.options import derive, migrate
from career_agent.finder.rule_profile import Profile
from career_agent.finder.widening import search_tiers


@pytest.mark.parametrize('tiers', [
    [['city:']], [['city: ']], [['city:---']], [['city:Madison\nWI']], [['city:' + 'x' * 121]],
    [['city:Madison, WI'], ['city:madison, wi']], [['chicago_il', 'city:Chicago, IL']],
])
def test_custom_city_validation(tiers):
    with pytest.raises(ValueError):
        Profile(locations={'tiers': tiers})


def test_custom_cities_survive_legacy_conversion_and_scope_provider_requests():
    old = Criteria(enabled_routes=['freehire_search'], target_roles=['Data Analyst'],
                   locations=['Chicago', 'Reno, NV', 'Portland, ME', 'São Paulo'])
    selected = migrate(old)
    assert selected.rule_profile.locations.tiers == [
        ['chicago_il', 'city:Reno, NV', 'city:Portland, ME', 'city:São Paulo', 'remote_us']]
    selected.rule_profile.locations.tiers = [['city:Reno, NV'], ['remote_us'], ['city:São Paulo', 'chicago_il']]
    frozen = Criteria.model_validate_json(derive(selected).model_dump_json())
    assert frozen.profile == selected.rule_profile
    assert [list(workplace_queries(c)) for c in search_tiers(frozen)] == [
        [[('cities', 'Reno')]], [[('countries', 'us'), ('work_mode', 'remote')]],
        [[('cities', 'São Paulo')], [('cities', 'Chicago')]]]


@pytest.mark.parametrize('site, tier', [
    ('Reno, Nevada', 0), ('Reno', 0), ('Hybrid - RENO, NV', 0), ('Chicago, IL / Reno, NV', 0),
    ('Remote', 1), ('Remote - Reno, NV', 1), ('Chicago, IL', 2),
    ('São Paulo, Brazil', 2), ('Sao Paulo', 2), ('東京', 2), ('', None),
])
def test_custom_cities_rank_alongside_presets_and_remote(site, tier):
    profile = Profile(locations={'tiers': [['city:Reno, NV'], ['remote_us'],
                                           ['city:São Paulo', 'city:東京', 'chicago_il']]})
    decision = decide(record(dict(location=site)), Criteria(enabled_routes=[], rule_profile=profile), date.today())
    assert decision.keep and decision.location_tier == tier


@pytest.mark.parametrize('site', ['Reno, TX', 'Moreno Valley, CA', 'Chicago', 'Boise', 'Remote - US'])
def test_city_only_profile_rejects_other_sites(site):
    profile = Profile(locations={'tiers': [['city:Reno, NV']]})
    assert rejection(record(dict(location=site)), Criteria(enabled_routes=[], rule_profile=profile), date.today()) == 'locations'


@pytest.mark.parametrize('site', ['Portland, OR 97201', 'Portland, OR (Hybrid)', 'Portland, Oregon',
                                  'Portland OR 97201', 'Portland OR (Hybrid)'])
def test_oregon_abbreviation_is_not_an_alternative_location(site):
    profile = Profile(locations={'tiers': [['city:Portland, ME']]})
    assert rejection(record(dict(location=site)), Criteria(enabled_routes=[], rule_profile=profile), date.today()) == 'locations'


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


@pytest.mark.parametrize('site', [
    'Northfield, IL', 'Deerfield, Illinois', 'Northbrook IL', 'Glenview, IL', 'Skokie, IL',
    'Lake Forest, IL', 'Oak Park, IL', 'Downers Grove, IL', 'Itasca, IL', 'Rosemont, IL',
    'Des Plaines, IL', 'Lombard, IL', 'Lisle, IL', 'Elk Grove Village, IL',
])
def test_illinois_suburbs_rank_with_chicago(site):
    profile = Profile(locations={'tiers': [['chicago_il']]})
    decision = decide(record(dict(location=site)), Criteria(enabled_routes=[], rule_profile=profile), date.today())
    assert decision.location_tier == 0


@pytest.mark.parametrize('site', ['Northfield, MN', 'Northfield', 'Oak Park, Michigan', 'Lake Forest, CA'])
def test_suburb_requires_illinois_context(site):
    profile = Profile(locations={'tiers': [['chicago_il']]})
    decision = decide(record(dict(location=site)), Criteria(enabled_routes=[], rule_profile=profile), date.today())
    assert decision.location_tier is None


@pytest.mark.parametrize('description', [
    'Based at the Boston, MA headquarters or our Chicago, IL office.',
    'This role can also be based in Chicago, IL.',
    'The team is based out of our Boston, MA headquarters and our Northfield, IL office. '
    'The selected candidate can be based out of either location.',
])
def test_alternative_offices_add_to_listed_city(description):
    job = record(dict(location='Boston, MA', description=description))
    for preferred in ('chicago_il', 'boston_ma'):
        profile = Profile(locations={'tiers': [[preferred]]})
        decision = decide(job, Criteria(enabled_routes=[], rule_profile=profile), date.today())
        assert decision.keep and decision.location_tier == 0


@pytest.mark.parametrize('description', [
    'The team is based in Northfield, IL and Chicago, IL. Travel to either location once a year.',
    'The team is based in Portland, OR and Chicago, IL.',
])
def test_incidental_offices_do_not_improve_location_rank(description):
    job = record(dict(location='Boston, MA', description=description))
    profile = Profile(locations={'tiers': [['chicago_il'], ['boston_ma']]})
    decision = decide(job, Criteria(enabled_routes=[], rule_profile=profile), date.today())
    assert decision.location_tier == 1
