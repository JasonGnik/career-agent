"""Selection catalog, migrations and the actual rules behind the Finder controls."""
from datetime import datetime, timezone
from pathlib import Path

import pytest
from pydantic import ValidationError

from career_agent.finder.criteria import Criteria, JobRecord, display_location, rejection, rule_checks
from career_agent.finder.options import LEVELS, Selections, derive, migrate, options
from career_agent.finder.queue import parse_settings
from career_agent.finder.rule_profile import FAMILIES, Profile

NOW = datetime(2026, 10, 2, 12, tzinfo=timezone.utc)


def selection(**changes):
    return Selections(**{'role_categories': ['Implementation Manager / Consultant'], 'custom_roles': ['Delivery Lead'], 'cities': ['Chicago, IL'],
                         'workplace': ['Hybrid', 'Remote'], 'remote_regions': ['US', 'Canada'],
                         'experience_levels': ['Entry', 'Associate'], 'salary_min': 120000,
                         'preferences': ['No heavy travel', 'Needs visa sponsorship'], **changes})


def posting(**changes):
    return JobRecord(**{'company': 'Synthetic Co', 'title': 'Implementation Consultant', 'location': 'Chicago',
                        'remote_status': 'hybrid', 'url': 'https://example.test/opening', 'posted_at': NOW.isoformat(),
                        'description': 'Implement dashboards.', 'route': 'ats_board_seed', 'board': 'sample', **changes})


def years_limit(experience, stretch=0):
    return derive(selection(rule_profile=Profile(years={'experience': experience, 'stretch': stretch})))


def test_selection_derives_discovery_titles_and_site_levels_independently_of_years():
    settings = selection(note='Prefer individual contributor work.')
    engine = derive(settings)
    assert derive(settings) == engine and settings.cities == ['Chicago, IL']
    assert engine.target_roles == ['Implementation Manager', 'Delivery Lead']
    assert engine.seed_titles == [*options()['roles']['Implementation Manager / Consultant'], 'Delivery Lead']
    assert engine.profile.years is None
    assert engine.profile.levels.keep == ['entry_level', 'associate']
    assert 'implementation_onboarding' in engine.profile.families.wanted
    assert engine.profile.pay.minimum_annual_usd == 120000
    assert rejection(posting(), engine, NOW) is None
    assert rejection(posting(site_seniority='Director'), engine, NOW) == 'levels'
    assert rejection(posting(description='At least 6 years of experience required.'), engine, NOW) is None
    assert rejection(posting(description='This role requires extensive travel.'), engine, NOW) is None
    assert rejection(posting(description='No travel or security clearance required.'), engine, NOW) is None


def test_search_queries_preserve_both_roles_in_grouped_families():
    profile = Profile(families={
        'wanted': ['implementation_onboarding', 'solutions_technical_consulting', 'forward_deployed_engineer'],
        'nearby': ['solutions_architect'], 'excluded': ['sales_engineer']})
    engine = derive(Selections(rule_profile=profile))
    assert engine.target_roles == engine.seed_titles == [
        'implementation', 'onboarding', 'solutions consultant', 'technical consultant',
        'forward deployed engineer', 'solutions architect']


def test_every_family_can_reach_the_search_worker_together():
    profile = Profile(families={'wanted': list(FAMILIES)})
    engine = derive(Selections(rule_profile=profile))
    queued = Criteria.model_validate_json(engine.model_dump_json())
    queued.validate_for_run()
    assert len(set(queued.seed_titles)) >= len(FAMILIES)


def test_legacy_manual_and_interview_families_stay_distinct_on_role_edits():
    old = dict(role_categories=['Data Analyst', 'Software Engineer'], rule_profile={
        'families': {'wanted': ['data_analyst'], 'nearby': ['software_engineer_fullstack']}})
    manual = parse_settings({'selections': old})
    assert manual.family_mode == 'manual'
    assert manual.rule_profile.families.nearby == ['software_engineer_fullstack']
    interview = parse_settings({'selections': old, 'from_interview': True})
    assert interview.family_mode == 'auto' and interview.nearby_roles == ['Software Engineer']
    assert interview.rule_profile.families.wanted == ['data_analyst']
    assert 'software_engineer_fullstack' in interview.rule_profile.families.nearby
    edited = Selections.model_validate({**interview.model_dump(), 'role_categories': ['Product Manager']})
    assert edited.nearby_roles == [] and edited.rule_profile.families.wanted == ['product_manager']


def test_custom_title_variants_preserve_modifiers_and_only_expand_known_roles():
    roles = ['Senior AI implementation manager', 'Analytics Specialist', 'NEW implementation partner']
    selected = Selections(custom_roles=roles)
    assert selected.search_titles[roles[0]] == [roles[0], 'Senior AI strategy manager',
                                               'Senior AI deployment manager', 'Senior AI solutions manager']
    assert selected.search_titles[roles[1]] == [roles[1], 'Data Analyst', 'Business Intelligence Analyst']
    assert selected.search_titles[roles[2]] == [roles[2]]
    assert derive(selected).profile.families.wanted == ['implementation_onboarding', 'data_analyst']
    exact = Selections(custom_roles=roles, include_adjacent=False)
    assert derive(exact).seed_titles == roles and derive(exact).profile.families.nearby == []
    restored = migrate(derive(exact))
    assert not restored.include_adjacent and derive(restored).seed_titles == roles


def test_profile_round_trip_supersedes_old_selections_and_drives_discovery():
    profile = Profile(families={'wanted': ['technical_writer']},
                      locations={'tiers': [['boston_ma'], ['remote_us']]},
                      levels={'keep': ['associate']}, posting_age='d14')
    settings = Selections(rule_profile=profile)
    engine = derive(settings)
    engine.validate_for_run()
    assert engine.target_roles and 'Boston' in engine.locations and engine.remote_ok
    assert engine.posted_within_days == 14 and engine.target_count == 0
    assert derive(migrate(engine)).profile == profile
    assert rejection(posting(location='Chicago', title='Technical Writer'), engine, NOW) == 'locations'
    assert rejection(posting(location='Boston', title='Technical Writer'), engine, NOW) is None


@pytest.mark.parametrize('mode,location,accepted', [
    ('hybrid', 'Chicago, Illinois', True), ('unknown', 'Chicago (Hybrid)', True),
    ('onsite', 'Chicago, IL', False), ('unknown', 'Chicago, IL', True), ('hybrid', 'Denver, CO', False),
    ('remote', 'Remote, Canada', True), ('remote', 'Remote, Brazil', False)])
def test_workplace_city_and_remote_selection(mode, location, accepted):
    engine = derive(selection())
    assert (rejection(posting(remote_status=mode, location=location), engine, NOW) is None) is accepted


def test_empty_workplace_gates_and_remote_only_never_uses_a_stale_city():
    with pytest.raises(ValueError, match='location or remote'):
        derive(selection(workplace=[])).validate_for_run()
    remote = derive(selection(workplace=['Remote'], remote_regions=[]))
    assert remote.locations == [] and remote.remote_ok
    assert rejection(posting(remote_status='remote', location='Remote, Brazil'), remote, NOW) is None
    assert rejection(posting(), remote, NOW)
    assert rejection(posting(remote_status='unknown'), derive(selection(workplace=['On-site','Hybrid'])), NOW) is None


@pytest.mark.parametrize('stamp,accepted', [('2026-10-01T12:00:00Z', True), ('2026-10-01T11:59:59Z', False),
                                            ('2026-10-02T18:00:00+05:00', False), (None, True)])
def test_timestamp_and_checklist_agree_for_past_24_hours(stamp, accepted):
    engine = derive(selection(posted_within_days=1))
    job = posting(posted_at=stamp)
    assert (rejection(job, engine, NOW) is None) is accepted
    assert rule_checks(job, engine, NOW)[-1].met is (None if stamp is None else accepted)


def test_migration_preserves_custom_titles_and_drops_retired_controls():
    old = Criteria(target_roles=['Data Analyst', 'Insights Partner'], seed_titles=['Analytics Specialist', ' insights partner '],
                   locations=['Chicago', 'Reno'], remote_regions=['Brazil'], max_years_required=4,
                   excluded_title_terms=['chief of staff'], must_have_keywords=['SQL'], dealbreakers=['overnight shift'],
                   candidate_notes='Flexible start.', enabled_routes=['ats_board_seed'], salary_min=125000,
                   posted_within_days=9, target_count=2)
    saved = migrate(old)
    assert saved.role_categories == ['Data Analyst'] and saved.custom_roles == ['Insights Partner']
    assert saved.cities == ['Chicago, IL', 'Reno'] and saved.remote_regions == ['Brazil']
    assert (saved.salary_min, saved.target_count, saved.posted_within_days) == (130000, 2, 9)
    assert 'Insights Partner' in saved.role_list
    assert not {'note', 'preferences'} & saved.model_dump().keys()


def test_previously_custom_role_that_is_now_a_preset_stays_selected():
    selected = Selections(custom_roles=['data ENGINEER', 'Example role'])
    assert selected.role_categories == ['Data Engineer'] and selected.custom_roles == ['Example role']
    assert selected.role_list.count('Data Engineer') == 1


def test_catalog_and_validation_and_cli_yaml(tmp_path):
    assert set(options()['routes']) == {'freehire_search', 'linkedin_guest_search',
                                        'ats_board_seed', 'public_boards'}
    assert len(options()['roles']) == 16
    for field in ('role_categories', 'workplace', 'experience_levels', 'routes'):
        with pytest.raises(ValidationError):
            Selections(**{field: ['unknown']})
    for invalid in [{'target_count': -1}, {'salary_min': 300001}, {'custom_roles': ['FDE', 'fde']}]:
        with pytest.raises(ValidationError):
            Selections(**invalid)
    path = tmp_path / 'criteria.yaml'
    path.write_text('role_categories: [Implementation Manager / Consultant]\nworkplace: [Remote]\nexperience_levels: [Entry, Associate]\n')
    config = Criteria.load(path)
    assert config.remote_ok and config.profile.years is None and 'Implementation Consultant' in config.seed_titles
    assert Criteria.load(Path(__file__).parents[1] / 'criteria.example.yaml').must_have_keywords == ['SQL']
    assert not derive(Selections()).target_roles and derive(Selections()).salary_min is None
    assert list(LEVELS) == options()['experience_levels']


def test_structured_cli_dry_run_offers_hybrid_jobs_with_no_external_transports(tmp_path, monkeypatch, capsys):
    from career_agent.finder.__main__ import main
    monkeypatch.setenv('CAREER_DATA_DIR', str(tmp_path / 'synthetic'))
    path = tmp_path / 'criteria.yaml'
    path.write_text('role_categories: [Solutions Engineer]\ncities: ["Chicago, IL"]\nworkplace: [Hybrid]\ntarget_count: 5\n')
    assert main(['run', '--dry-run', '--criteria', str(path)]) == 0
    assert '15 new jobs saved' in capsys.readouterr().out


def test_structured_cli_can_still_apply_legacy_file_settings(tmp_path):
    path = tmp_path / 'criteria.yaml'
    path.write_text('role_categories: [Data Analyst]\nworkplace: [Remote]\npreferences: [No on-call]\nnote: Example context\n'
                    'per_branch_search_budget: 2\nbacklog_cap: 3\nrecency_bonus: 1\n')
    engine = Criteria.load(path)
    assert engine.candidate_notes == 'Example context' and engine.preference_checks == ['No on-call']
    assert engine.dealbreakers and (engine.per_branch_search_budget, engine.backlog_cap) == (2, 3)
    assert engine.recency_bonus == 1


def test_default_routes_cap_and_large_target_migration():
    settings = Selections()
    assert settings.routes == ['freehire_search'] and settings.target_count == 20 and not settings.prefer_startups
    full = derive(Selections(target_count=100, prefer_startups=True))
    assert full.backlog_cap == 120 and full.target_count == 100
    assert migrate(full).target_count == 100 and migrate(full).prefer_startups
    assert migrate(full.model_copy(update={'target_count': 101})).target_count == 101
    with pytest.raises(ValidationError):
        Selections(target_count=-1)


@pytest.mark.parametrize('title', [
    'Senior Project Manager', 'Sr. Project Manager', 'Staff Project Manager', 'Lead Project Manager',
    'Principal Project Manager', 'Director of Project Management',
    'Head of Programs', 'VP of Programs', 'Chief of Programs', 'Project Manager Intern', 'Project Manager Internship',
])
def test_title_does_not_stand_in_for_missing_site_level(title):
    engine = derive(selection(custom_roles=[title]))
    assert rejection(posting(title=title), engine, NOW) is None
    assert rejection(posting(title=title, site_seniority='Executive'), engine, NOW) == 'levels'


@pytest.mark.parametrize('title', ['Project Manager', 'Technical Project Manager', 'Implementation Manager',
                                   'Program Manager', 'Leadership Program Manager', 'Internal Project Manager'])
def test_associate_manager_titles_pass(title):
    engine = derive(selection(custom_roles=[title]))
    assert rejection(posting(title=title), engine, NOW) is None


def test_year_ceiling_only_applies_to_required_experience():
    engine = years_limit(2, 1)
    assert rejection(posting(description='3 years required'), engine, NOW) is None
    assert rejection(posting(description='5+ years of experience preferred'), engine, NOW) is None
    assert rejection(posting(description='4 years of experience required'), engine, NOW) == 'years'
    assert rejection(posting(description='Requires 5+ years of experience.'), engine, NOW) == 'years'
    assert rejection(posting(description='Requires 5+ yrs. of experience.'), engine, NOW) == 'years'
    assert rejection(posting(experience_years_min=5), engine, NOW) == 'years'
    assert rejection(posting(experience_years_min=5, description='5 yrs preferred.'), engine, NOW) is None
    config = derive(selection(rule_profile=Profile(employment_types=['full_time'])))
    assert rejection(posting(employment_type='internship'), config, NOW) == 'employment_types'


@pytest.mark.parametrize('location', ['Greater Chicago Area', 'New York City Metropolitan Area',
                                      'San Francisco Bay Area', 'Austin, TX'])
def test_selected_metros_local_and_us_remote(location):
    cities = ['Chicago, IL', 'New York, NY', 'San Francisco Bay Area', 'Austin, TX']
    config = derive(selection(cities=cities, remote_regions=['US'], workplace=['On-site', 'Hybrid', 'Remote']))
    for mode in ('hybrid', 'onsite', 'remote'):
        assert rejection(posting(location=location, remote_status=mode), config, NOW) is None


def test_nyc_onsite_requires_selecting_nyc_even_when_remote_us_is_enabled():
    config = derive(selection(remote_regions=['US'], workplace=['Remote', 'Hybrid', 'On-site']))
    nyc = posting(location='New York City Metropolitan Area', remote_status='onsite')
    assert rejection(nyc, config, NOW) == 'locations'
    assert rejection(posting(location='Greater Chicago Area'), config, NOW) is None
    assert rejection(posting(location='Remote, US', remote_status='remote'), config, NOW) is None
    assert rejection(posting(location='Remote, Canada', remote_status='remote'), config, NOW)
    both = derive(selection(cities=['Chicago, IL', 'New York, NY'], workplace=['On-site', 'Hybrid', 'Remote']))
    assert rejection(nyc, both, NOW) is None


@pytest.mark.parametrize('text,dropped', [
    ('Build dashboards. The annual base salary for this role is USD 55,000–65,000.', True),
    ('Base pay: USD 60k–70k per year.', False), ('Annual base salary starts at USD 60,000.', False),
    ('Annual base salary USD 60k. Annual base salary USD 80k.', False),
    ('Annual bonus: USD 5,000.', False), ('Pay not listed.', False),
])
def test_unstructured_salary_floor_uses_only_definite_annual_base_pay(text, dropped):
    assert bool(rejection(posting(description=text), derive(selection(salary_min=70000)), NOW)) is dropped


@pytest.mark.parametrize('location', ['Remote - United States; US', 'United States (Remote), United States'])
def test_location_summary_keeps_workplace_and_one_country(location):
    assert display_location(location) == 'Remote; United States'


@pytest.mark.parametrize('location,regions,remote,accepted', [
    ('United States', ['US'], True, True), ('United States; United States', ['US'], True, True),
    ('Canada; Canada', ['Canada'], True, True), ('Canada', ['US'], True, False),
    ('United States', ['US'], False, True), ('Seattle; United States', ['US'], True, False)])
def test_country_only_postings_require_matching_remote_selection(location, regions, remote, accepted):
    config = derive(selection(remote_regions=regions, workplace=['On-site', 'Hybrid', *(['Remote'] if remote else [])]))
    role = posting(location=location, remote_status='unknown')
    assert (rejection(role, config, NOW) is None) is accepted
    assert next(c for c in rule_checks(role, config, NOW) if c.criterion == 'locations').met is accepted


def test_remote_conflict_years_and_contract_types():
    remote = derive(selection(workplace=['Remote']))
    assert rejection(posting(location='United States', remote_status='remote',
                     description='This role is strictly on-site.'), remote, NOW)
    for description in ('Six years of experience.', 'Requires 6+ years of Python.'):
        assert rejection(posting(description=description), years_limit(5), NOW) == 'years'
    for kind in ('full-time','part-time','contract','temporary'):
        assert rejection(posting(employment_type=kind), derive(selection()), NOW) is None


def test_pay_is_not_a_level_tag():
    engine = derive(selection())
    for pay in ('USD 215000–215000 year', 'USD 160000–180000 year', 'USD up to 250000 year'):
        assert rejection(posting(salary=pay), engine, NOW) is None


def test_description_office_days_outrank_remote_flag_and_country_only_labels():
    from dataclasses import replace
    engine = derive(selection())
    flagged = posting(location='Detroit, MI; United States', remote_status='remote',
                      description='This is a hybrid role based in Detroit; three days a week in the office.')
    assert rejection(flagged, engine, NOW) == 'locations'
    plain = replace(flagged, description='Work from anywhere in the US.')
    assert rejection(plain, engine, NOW) is None
    # "United States; United States" names no site: a configured city in the text decides.
    country_only = posting(location='United States; United States', remote_status='hybrid',
                           description='Hybrid in our Chicago office, 3 days a week.')
    assert rejection(country_only, engine, NOW) is None
    elsewhere = replace(country_only, description='Hybrid in our Denver office, 3 days a week.')
    assert rejection(elsewhere, engine, NOW) == 'locations'


def test_posted_within_keeps_jobs_without_a_date():
    engine = derive(selection(posted_within_days=30))
    assert engine.posted_within_days == 30
    fresh = posting(posted_at=NOW.isoformat())
    assert rejection(fresh, engine, NOW) is None
    assert rejection(posting(posted_at=None), engine, NOW) is None
    old = posting(posted_at='2020-01-01T00:00:00+00:00')
    assert rejection(old, engine, NOW) == 'out-of-window or future posting date'


@pytest.mark.parametrize('text', [
    '3-5 years', '5–7 years', '6-10+ years', '3 to 5 years', 'At least 5 years', 'Minimum of 4 years',
    'Three to five years of implementation experience, ideally in retail.',
    '3 – 5 yrs. required', '5 years of experience, industry experience preferred',
    'You have direct reports.', 'Manage a team of five.', 'Responsible for managing engineers.',
    'People management experience required.', 'Team-management skills required.',
    'This is a senior individual contributor role.', 'You supervise a small technical team.',
])
def test_level_requires_a_selected_site_tag(text):
    engine = derive(selection())
    job = posting(title='Implementation Manager', description=text)
    assert rejection(job, engine, NOW) is None
    tagged = posting(title='Implementation Manager', description=text, site_seniority='Mid-Senior level')
    assert rejection(tagged, engine, NOW) == 'levels'
    assert rejection(tagged, derive(selection(experience_levels=['Mid-Senior'])), NOW) is None


@pytest.mark.parametrize('title', [
    'Group Product Manager', 'Manager of Managers', 'Engineering Manager', 'Product Manager II',
    'Implementation Manager III', 'Regional Manager', 'General Manager', 'Manager of Product',
    'Head of Sales', 'Director of Operations', 'Vice President of Engineering',
])
def test_management_titles_alone_do_not_cut(title):
    engine = derive(selection(custom_roles=[title], experience_levels=['Associate']))
    assert rejection(posting(title=title), engine, NOW) is None


@pytest.mark.parametrize('title', [
    'Product Manager', 'Project Manager', 'Program Manager', 'Customer Success Manager',
    'Technical Account Manager', 'Implementation Manager', 'Engineering Program Manager',
])
def test_unknown_level_is_kept(title):
    job = posting(title=title, description='No direct reports. Lead cross-functional projects. '
                  'Report to the Director. 5+ years preferred.')
    assert rejection(job, derive(selection(custom_roles=[title])), NOW) is None


def test_year_limits_and_optional_or_unrelated_experience():
    entry = years_limit(1)
    job = posting(description='2–3 years in implementation')
    assert rejection(job, entry, NOW) == 'years'
    assert rejection(job, years_limit(2), NOW) is None
    for text in ('We were founded 20 years ago.', 'Celebrating over 10 years of experience.',
                 'Preferred qualifications:\n7 years of experience.', 'Report to a manager with 8 years of experience.',
                 'No people management required.', 'Manage projects with the engineering team.'):
        assert rejection(posting(description=text), entry, NOW) is None


@pytest.mark.parametrize('description', [
    'Work under the supervision of the project manager.', 'Supervisory responsibilities: None.',
    'Direct reports: 0', 'Managed by our internal team.', 'We are seeking a Product Manager to lead delivery.',
    'Get a sabbatical after four years of service.', 'The ideal candidate will collaborate with senior managers.',
])
def test_other_peoples_levels_and_tenure_are_not_job_requirements(description):
    assert rejection(posting(description=description), years_limit(3), NOW) is None


@pytest.mark.parametrize('description', [
    '5 years of data engineering experience', '5 years of service delivery experience',
    'Minimum of 5 years of experience, degree preferred.',
])
def test_required_experience_is_compared_to_the_requested_limit(description):
    assert rejection(posting(description=description), years_limit(4), NOW) == 'years'
    assert rejection(posting(description=description), years_limit(5), NOW) is None


def test_a_preferred_specialty_does_not_make_the_experience_optional():
    job = posting(description='5 years of experience in operations (retail experience is a plus).')
    assert rejection(job, years_limit(4), NOW) == 'years'


@pytest.mark.parametrize('description, band', [
    ("Minimum Qualifications\n5+ years' project management, operations management or equivalent "
     "combination of education and related experience", '5'),
    ('4+ years of relevant product management experience or equivalent, preferably in retail.', '4'),
    ('At least 3-5 years of project management experience or equivalent combination of education and work.', '3–5'),
    ('**Necessary Qualifications:**\n* 5+ years of experience in logistics, manufacturing, or retail preferred', '5'),
    ('Requires 4 years of experience\nOR equivalent experience.', '4'),
    ('Requirements:\n2–5 years of experience as a consultant or equivalent.', '2–5'),
    ('Minimum Qualifications:\n5+ years or equivalent education.', '5'),
])
def test_equivalent_experience_and_preferred_specialties_preserve_the_required_band(description, band):
    job = posting(title='Implementation Manager', description=description)
    low = int(band.split('–')[0])
    assert rejection(job, years_limit(low - 1), NOW) == 'years'
    assert rejection(job, years_limit(low), NOW) is None


@pytest.mark.parametrize('description', [
    'Preferred Qualifications:\n5+ years of experience in logistics or equivalent',
    'Bonus Qualifications\n5+ years of experience in retail',
    'Necessary Qualifications:\n5+ years of experience preferred',
    'Necessary Qualifications:\n5 years of experience in retail is preferred.',
    'Necessary Qualifications:\n5+ years of experience in retail (preferred)',
    'Necessary Qualifications:\nPreferred Qualifications:\n5 years of experience in logistics or retail preferred',
    '5 years of experience preferred or equivalent.',
    '5 years of experience or equivalent preferred.',
    '5+ years of experience OR 2 years of hands-on training.',
    '4 years of experience or an equivalent 2 years in operations.',
    'A 4 year degree or equivalent work experience required.',
    '3 years of operations experience or equivalent',
    'Experience with scheduling or equivalent training.',
])
def test_preferred_years_and_lower_alternatives_stay_eligible(description):
    assert rejection(posting(description=description), years_limit(3), NOW) is None
