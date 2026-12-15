"""Offline examples of the same posting producing different decisions for different settings."""
from dataclasses import replace

import pytest
from pydantic import ValidationError

from career_agent.finder.facts import JobFacts
from career_agent.finder.rule_profile import SCHEMA, Profile
from career_agent.finder.rules import evaluate


def test_picker_and_tool_schema_publish_the_same_family_choices():
    choices = SCHEMA['$defs']['job_family']['oneOf']
    tool = Profile.model_json_schema()['$defs']['Families']['properties']
    assert len(choices) == 44
    assert all(choice['x-title_words'] and choice['x-duty_words'] for choice in choices)
    for stance in ('wanted', 'nearby', 'excluded'):
        assert tool[stance]['items']['enum'] == [choice['const'] for choice in choices]


@pytest.mark.parametrize('settings', [
    {'locations': {'tiers': [['denver_co'], ['denver_co']]}},
    {'locations': {'tiers': [['invented_place']]}},
    {'families': {'wanted': ['clinical_nursing'], 'excluded': ['clinical_nursing']}},
    {'families': {'wanted': ['invented_title']}},
    {'work_modes': []},
    {'travel': {'cut_above': 't0_10', 'rank_lower_above': 't11_25'}},
    {'years': {'experience': 1.25}}, {'years': {'experience': 3, 'stretch': 11}},
    {'levels': {'keep': ['senior']}}, {'ranking': {'order': ['higher_pay', 'higher_pay']}},
    {'ranking': {'order': ['company_history']}}, {'pay': {'minimum_annual_usd': -1}},
    {'excluded_companies': [' ']}, {'extra_setting': True},
])
def test_picker_rejects_unknown_or_conflicting_choices(settings):
    with pytest.raises(ValidationError):
        Profile.model_validate(settings)


def test_unknown_facts_never_trigger_cuts():
    profile = Profile(
        locations={'tiers': [['austin_tx']]}, work_modes=['hybrid'], posting_age='d3',
        years={'experience': 0}, levels={'keep': ['internship']}, employment_types=['internship'],
        families={'unlisted_action': 'cut'}, pay={'minimum_annual_usd': 150000},
        work_authorization={'status': 'no_us_authorization', 'needs_sponsorship': True},
        clearance={'held': 'none', 'will_obtain': False},
        degree={'held': 'none', 'equivalent_experience_ok': False},
    )
    decision = evaluate(JobFacts(), profile)
    assert decision.keep and decision.cut is None
    assert {r.rule for r in decision.reasons if r.action == 'rank'} == {*profile.ranking.order, 'years_fit'}


def test_stance_and_family_specific_level_are_resolved_together():
    profile = Profile(
        families={'wanted': ['data_engineer'], 'nearby': ['devops_sre'],
                  'excluded': ['ux_design'], 'unlisted_action': 'cut'},
        levels={'family_limits': [{'family': 'data_engineer', 'max_level': 'associate'}]},
    )
    mixed = JobFacts(families=('ux_design', 'data_engineer'), level='associate')
    wanted = evaluate(mixed, profile)
    nearby = evaluate(JobFacts(families=('devops_sre',)), profile)
    assert wanted.keep and nearby.keep and wanted.rank < nearby.rank < evaluate(JobFacts(), profile).rank
    assert evaluate(replace(mixed, level='director'), profile).cut.rule == 'levels'
    assert evaluate(JobFacts(families=('ux_design',)), profile).cut.rule == 'families'
    unlisted = evaluate(JobFacts(families=('legal_compliance',)), profile)
    assert unlisted.keep and nearby.rank < unlisted.rank
    assert Profile().families.unlisted_action == 'rank_lower'


def test_range_endpoints_and_soft_travel_preference():
    profile = Profile(years={'experience': 3.5, 'stretch': 1.5},
                      travel={'cut_above': 't41_60', 'rank_lower_above': 't11_25'})
    job = JobFacts(years=(5, 8), travel=(10, 60))
    assert evaluate(job, profile).keep
    assert evaluate(replace(job, years=(6, 6)), profile).cut.rule == 'years'
    assert evaluate(replace(job, travel=(10, 61)), profile).keep
    assert evaluate(replace(job, travel=(61, 80)), profile).cut.rule == 'travel'
    ranks = [evaluate(replace(job, travel=band), profile).rank
             for band in [(0, 10), (11, 25), None, (26, 40), (41, 60)]]
    assert ranks == sorted(set(ranks))
    profile.years.read_range_as = 'high_end'
    assert profile.travel.read_range_as == 'low_end'
    assert evaluate(job, profile).cut.rule == 'years'
    assert evaluate(replace(job, years=None, travel=(10, 61)), profile).keep


def test_rank_order_and_multiple_locations():
    profile = Profile(locations={'tiers': [['miami_fl'], ['boston_ma', 'austin_tx']]},
                      ranking={'order': ['location_tier', 'higher_pay']})
    local = JobFacts(places=('miami_fl', 'boston_ma'), pay=100000)
    other = JobFacts(places=('austin_tx',), pay=110000)
    assert evaluate(local, profile).rank < evaluate(other, profile).rank
    profile.ranking.order.reverse()
    assert evaluate(local, profile).rank > evaluate(other, profile).rank
    assert evaluate(replace(other, places=('boston_ma',)), profile).rank == evaluate(other, profile).rank
    assert evaluate(replace(local, places=('portland_or',)), profile).cut.rule == 'locations'


def test_clearance_degree_and_sponsorship_require_explicit_conflicts():
    profile = Profile(clearance={'held': 'secret', 'will_obtain': False},
                      degree={'held': 'associate', 'equivalent_experience_ok': True},
                      work_authorization={'status': 'us_permanent_resident', 'needs_sponsorship': False})
    job = JobFacts(clearance='secret', degree='bachelor', equivalent_experience=True,
                   citizen_required=True, permanent_resident_ok=True)
    assert evaluate(job, profile).keep
    assert evaluate(replace(job, permanent_resident_ok=False), profile).cut.rule == 'work_authorization'
    assert evaluate(replace(job, equivalent_experience=False), profile).cut.rule == 'degree'
    higher = replace(job, clearance='top_secret_sci')
    assert evaluate(higher, profile).cut.rule == 'clearance'
    profile.clearance.will_obtain = True
    assert evaluate(higher, profile).keep
    visa = Profile(work_authorization={'status': 'work_visa_holder', 'needs_sponsorship': True},
                   ranking={'order': ['sponsorship_offered']})
    assert evaluate(JobFacts(sponsorship=False), visa).cut.rule == 'work_authorization'
    assert evaluate(JobFacts(sponsorship=True), visa).rank < evaluate(JobFacts(), visa).rank


def test_per_job_history_and_explicit_exclusions_have_independent_reasons():
    profile = Profile(excluded_companies=['Example Works'], skip=['seen', 'saved', 'declined', 'applied'])
    job = JobFacts(company='Example Works Inc.', history=('applied',))
    decision = evaluate(job, profile)
    assert [reason.model_dump() for reason in decision.reasons if reason.action == 'cut'] == [
        {'rule': 'skip', 'fact': ['applied'], 'setting': ['declined', 'applied'], 'action': 'cut'},
        {'rule': 'excluded_companies', 'fact': job.company, 'setting': ['Example Works'], 'action': 'cut'},
    ]
    another = replace(job, history=('seen', 'saved'), company='Sample Works')
    assert evaluate(another, profile).keep
    assert evaluate(replace(another, history=('declined',)), profile).cut.rule == 'skip'


def test_saved_preferences_keep_low_travel_ranges_and_temporary_contracts():
    profile = Profile(travel={'cut_above': 't26_40', 'rank_lower_above': 't11_25',
                              'read_range_as': 'high_end'}, employment_types=['temporary'])
    job = JobFacts(travel=(25, 50), employment_type='contract')
    assert evaluate(job, profile).keep
    assert evaluate(replace(job, employment_type='part_time'), profile).cut.rule == 'employment_types'


def test_affinity_orders_keeps_without_overriding_an_explicit_exclusion():
    profile = Profile(families={'wanted': ['technical_account_manager'], 'nearby': ['customer_success']})
    jobs = [JobFacts(families=(family,)) for family in (
        'technical_account_manager', 'customer_success', 'customer_support', 'marketing')]
    decisions = [evaluate(job, profile) for job in jobs]
    assert all(d.keep for d in decisions)
    ranks = [d.rank for d in decisions]
    assert ranks == sorted(set(ranks))
    fact = next(r.fact for r in decisions[-1].reasons if r.rule == 'families')
    assert fact['stance'] == 'unlisted' and fact['affinity']['tier'] == 'far'
    profile.families.excluded.append('customer_support')
    assert evaluate(jobs[2], profile).cut.rule == 'families'


def test_location_then_travel_then_years_fit_before_final_recency():
    profile = Profile(locations={'tiers': [['chicago_il'], ['remote_us'], ['new_york_ny', 'san_francisco_bay_area']]},
                      travel={'rank_lower_above': 't11_25', 'cut_above': 't26_40'},
                      years={'experience': 4, 'stretch': 2})
    remote = JobFacts(places=('remote_us',), travel=(25, 50), years=(4, 7), age_days=7)
    jobs = [
        replace(remote, places=('chicago_il',), travel=(40, 40)),
        replace(remote, travel=(10, 10)),
        replace(remote, age_days=1), remote,
        replace(remote, years=None),
        replace(remote, years=(5, 5), age_days=1),
        replace(remote, years=(6, 6)),
        replace(remote, travel=None),
        replace(remote, travel=(26, 40)),
        replace(remote, places=('new_york_ny',)),
    ]
    decisions = [evaluate(job, profile) for job in jobs]
    assert all(d.keep for d in decisions)
    ranks = [d.rank for d in decisions]
    assert ranks == sorted(set(ranks))
    assert evaluate(replace(remote, places=('san_francisco_bay_area',)), profile).rank == ranks[-1]
    profile.ranking.order = ['newer_posting', 'location_tier']
    assert evaluate(jobs[5], profile).rank < evaluate(remote, profile).rank
    profile.ranking.order = ['newer_posting']
    assert evaluate(jobs[5], profile).rank < evaluate(remote, profile).rank


def test_unknown_travel_follows_every_preferred_bucket():
    profile = Profile(travel={'rank_lower_above': 't41_60', 'cut_above': 't61_100'})
    assert evaluate(JobFacts(travel=(60, 60)), profile).rank < evaluate(JobFacts(), profile).rank
    assert evaluate(JobFacts(), profile).rank < evaluate(JobFacts(travel=(61, 61)), profile).rank
