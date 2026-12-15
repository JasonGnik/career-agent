"""Selection catalog, migrations and the actual rules behind the Finder controls."""
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import pytest
from pydantic import ValidationError

from career_agent.finder.criteria import Criteria, JobRecord, display_location, rejection, rule_checks
from career_agent.finder.decision import decide
from career_agent.finder.levels import posting_level
from career_agent.finder.options import LEVELS, Selections, derive, migrate, options
from career_agent.finder.preferences import FinderPreferences

NOW = datetime(2026, 10, 2, 12, tzinfo=timezone.utc)


def selection(**changes):
    return Selections(**{'role_categories': ['Implementation Manager / Consultant'], 'custom_roles': ['Delivery Lead'], 'cities': ['Chicago, IL'],
                         'workplace': ['Hybrid', 'Remote'], 'remote_regions': ['US', 'Canada'],
                         'experience_levels': ['Entry', 'Associate'], 'salary_min': 120000,
                         'preferences': ['No heavy travel', 'Needs visa sponsorship'], **changes})


def posting(**changes):
    return JobRecord(**{'company': 'Synthetic Co', 'title': 'Implementation Consultant', 'location': 'Chicago',
                        'remote_status': 'hybrid', 'url': 'https://example.test/opening', 'posted_at': NOW.isoformat(),
                        'description': 'Implement dashboards.', 'route': 'ashby_site_search', 'board': 'sample', **changes})


def test_selection_derives_titles_level_and_narrow_rules_and_supplies_readable_guidance():
    settings = selection(note='Prefer individual contributor work.')
    engine = derive(settings)
    assert derive(settings) == engine and settings.cities == ['Chicago, IL']
    assert engine.target_roles == ['Implementation Manager', 'Delivery Lead']
    assert engine.seed_titles == [*options()['roles']['Implementation Manager / Consultant'], 'Delivery Lead']
    assert engine.max_years_required == 3
    assert engine.must_have_keywords == []
    assert rejection(posting(), engine, NOW) is None
    assert rejection(posting(title='Director of Implementation Consulting'), engine, NOW)
    assert rejection(posting(description='At least 6 years of experience required.'), engine, NOW)
    assert rejection(posting(description='This role requires extensive travel.'), engine, NOW) is None
    assert rejection(posting(description='No travel or security clearance required.'), engine, NOW) is None
    assert engine.candidate_notes == '' and engine.preference_checks == []
    guidance = ' '.join(engine.selection_guidance)
    for phrase in ('Entry, Associate (maximum 3 years required)', '$120,000', 'Remote (US & Canada)',
                   'Chicago, IL (Hybrid)'):
        assert phrase in guidance
    assert 'travel' not in guidance and 'sponsorship' not in guidance


def test_local_decision_distinguishes_confirmed_uncertain_and_conflicting_evidence():
    engine = derive(selection(role_categories=[], custom_roles=['Implementation Consultant']))
    prefs = FinderPreferences()
    job = posting(site_seniority='Associate', salary='USD 140000–150000 year')
    match = decide(job, engine, NOW, prefs)
    assert match == decide(job, engine, NOW, prefs)
    assert match.decision == 'keep'
    assert 'site says Associate' in match.matches
    assert any('$120,000' in evidence for evidence in match.matches)
    uncertain = decide(posting(), engine, NOW, prefs)
    assert uncertain.decision == 'maybe' and 'level unstated' in uncertain.reason
    assert 'base maximum unclear' in uncertain.reason
    conflict = decide(posting(title='Recruiter'), engine, NOW, prefs)
    assert conflict.decision == 'cut' and 'Recruiting role' in conflict.reason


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
                   candidate_notes='Flexible start.', enabled_routes=['ashby_site_search'], salary_min=125000,
                   posted_within_days=9, target_count=2)
    saved = migrate(old)
    assert saved.role_categories == ['Data Analyst'] and saved.custom_roles == ['Insights Partner']
    assert saved.cities == ['Chicago, IL', 'Reno'] and saved.remote_regions == ['Brazil']
    assert (saved.salary_min, saved.posted_within_days) == (130000, 9)
    assert 'Insights Partner' in saved.role_list
    assert not {'note', 'preferences', 'target_count', 'individual_contributor_only'} & saved.model_dump().keys()


def test_previously_custom_role_that_is_now_a_preset_stays_selected():
    selected = Selections(custom_roles=['data ENGINEER', 'Example role'])
    assert selected.role_categories == ['Data Engineer'] and selected.custom_roles == ['Example role']
    assert selected.role_list.count('Data Engineer') == 1


def test_catalog_and_validation_and_cli_yaml(tmp_path):
    assert set(options()['routes']) == {'greenhouse_site_search', 'ashby_site_search', 'freehire_search', 'linkedin_guest_search',
                                        'ats_board_seed', 'public_boards'}
    assert len(options()['roles']) == 16
    for field in ('role_categories', 'workplace', 'experience_levels', 'routes'):
        with pytest.raises(ValidationError):
            Selections(**{field: ['unknown']})
    for invalid in [{'experience_years': -1}, {'years_tolerance': -1}, {'salary_min': 300001}, {'custom_roles': ['FDE', 'fde']}]:
        with pytest.raises(ValidationError):
            Selections(**invalid)
    path = tmp_path / 'criteria.yaml'
    path.write_text('role_categories: [Implementation Manager / Consultant]\nworkplace: [Remote]\nexperience_levels: [Entry, Associate]\n')
    config = Criteria.load(path)
    assert config.remote_ok and config.max_years_required == 3 and 'Implementation Consultant' in config.seed_titles
    assert Criteria.load(Path(__file__).parents[1] / 'criteria.example.yaml').must_have_keywords == ['SQL']
    assert not derive(Selections()).target_roles and derive(Selections()).salary_min is None
    assert list(LEVELS) == options()['experience_levels']


def test_structured_cli_dry_run_offers_hybrid_jobs_with_no_external_transports(tmp_path, monkeypatch, capsys):
    from career_agent.finder.__main__ import main
    monkeypatch.setenv('CAREER_DATA_DIR', str(tmp_path / 'synthetic'))
    path = tmp_path / 'criteria.yaml'
    path.write_text('role_categories: [Solutions Engineer]\ncities: ["Chicago, IL"]\nworkplace: [Hybrid]\ntarget_count: 5\n')
    assert main(['run', '--dry-run', '--criteria', str(path)]) == 0
    output = capsys.readouterr().out
    assert '$0 spend' in output and '20 new jobs saved, 20 judged' in output


def test_structured_cli_can_still_apply_legacy_file_settings(tmp_path):
    path = tmp_path / 'criteria.yaml'
    path.write_text('role_categories: [Data Analyst]\nworkplace: [Remote]\npreferences: [No on-call]\nnote: Example context\n'
                    'per_branch_search_budget: 2\nbacklog_cap: 3\nrecency_bonus: 1\ntavily_credit_usd: 0.01\n')
    engine = Criteria.load(path)
    assert engine.candidate_notes == 'Example context' and engine.preference_checks == ['No on-call']
    assert engine.dealbreakers and (engine.per_branch_search_budget, engine.backlog_cap) == (2, 3)
    assert (engine.recency_bonus, engine.tavily_credit_usd) == (1, .01)


@pytest.mark.parametrize('legacy_target', [-1, 0, 5, 100, 101])
def test_default_routes_and_retired_target_do_not_limit_matches(legacy_target):
    settings = Selections()
    assert settings.routes == ['freehire_search'] and not settings.prefer_startups
    assert 'target_count' not in settings.model_dump()
    full = derive(Selections(target_count=legacy_target, prefer_startups=True))
    assert full == derive(Selections(prefer_startups=True))
    assert full.backlog_cap == 120
    saved = migrate(full.model_copy(update={'target_count': legacy_target}))
    assert saved.prefer_startups and 'target_count' not in saved.model_dump()


@pytest.mark.parametrize('title', [
    'Senior Project Manager', 'Sr. Project Manager', 'Staff Project Manager', 'Lead Project Manager',
    'Principal Project Manager', 'Director of Project Management',
    'Head of Programs', 'VP of Programs', 'Chief of Programs', 'Project Manager Intern', 'Project Manager Internship',
])
def test_above_associate_or_intern_title_is_excluded_without_years(title):
    engine = derive(selection(custom_roles=[title]))
    assert rejection(posting(title=title), engine, NOW)


@pytest.mark.parametrize('title', ['Project Manager', 'Technical Project Manager', 'Implementation Manager',
                                   'Program Manager', 'Leadership Program Manager', 'Internal Project Manager'])
def test_associate_manager_titles_pass(title):
    engine = derive(selection(custom_roles=[title]))
    assert rejection(posting(title=title), engine, NOW) is None


def test_associate_year_ceiling_only_applies_to_required_experience():
    engine = derive(selection())
    # Entry/Associate: a stated minimum of 4+ years is the senior veto, whatever the saved maximum.
    assert rejection(posting(description='3 years required'), engine, NOW) is None
    assert rejection(posting(description='5+ years of experience preferred'), engine, NOW) is None
    assert rejection(posting(description='4 years of experience required'), engine, NOW) == 'requires 4 years (maximum 3)'
    assert rejection(posting(description='Requires 5+ years of experience.'), engine, NOW) == 'requires 5 years (maximum 3)'
    assert rejection(posting(description='Requires 5+ yrs. of experience.'), engine, NOW) == 'requires 5 years (maximum 3)'
    assert rejection(posting(experience_years_min=5), engine, NOW) == 'requires 5 years (maximum 3)'
    assert rejection(posting(experience_years_min=5, description='5 yrs preferred.'), engine, NOW) is None
    assert rejection(posting(employment_type='internship'), engine, NOW) == 'excluded employment type: internship'
    lead = posting(title='Lead Implementation Consultant')
    assert rejection(lead, derive(selection(experience_levels=['Mid-Senior'])), NOW) is None
    for level in ('Director', 'Executive'):
        config = derive(selection(experience_levels=[level]))
        assert rejection(lead, config, NOW) is None
        assert rejection(replace(lead, site_seniority='Mid-Senior'), config, NOW) == 'Mid-Senior: site says Mid-Senior'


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
    assert rejection(nyc, config, NOW) == 'Workplace · onsite · New York City Metropolitan Area'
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


@pytest.mark.parametrize('location,regions,remote,decision,met', [
    ('United States', ['US'], True, 'maybe', True),
    ('United States; United States', ['US'], True, 'maybe', True),
    ('Canada; Canada', ['Canada'], True, 'maybe', True),
    ('Canada', ['US'], True, 'cut', False),
    ('United States', ['US'], False, 'maybe', None),
    ('Seattle; United States', ['US'], True, 'cut', False),
])
def test_unknown_workplace_retains_possible_city_or_remote_matches(location, regions, remote, decision, met):
    config = derive(selection(remote_regions=regions, workplace=['On-site', 'Hybrid', *(['Remote'] if remote else [])]))
    role = posting(location=location, remote_status='unknown')
    result = decide(role, config, NOW, FinderPreferences())
    assert result.decision == decision and 'Workplace' in result.reason
    assert rule_checks(role, config, NOW)[0].met is met


def test_remote_conflict_years_and_contract_types():
    remote = derive(selection(workplace=['Remote']))
    assert rejection(posting(location='United States', remote_status='remote',
                     description='This role is strictly on-site.'), remote, NOW)
    for description in ('Six years of experience.', 'Requires 6+ years of Python.'):
        assert rejection(posting(description=description), derive(selection()), NOW) == 'requires 6 years (maximum 3)'
    for kind in ('full-time','part-time','contract','temporary'):
        assert rejection(posting(employment_type=kind), derive(selection()), NOW) is None


def test_senior_veto_parser_and_pay_band():
    engine = derive(selection())
    assert rejection(posting(description='At least 5 years of experience building software.'), engine, NOW) \
        == 'requires 5 years (maximum 3)'
    said = posting(description='This is not an entry-level or rotational role. Ship software.')
    assert rejection(said, engine, NOW) == 'Mid-Senior: posting says not an entry-level'
    # A high pay floor is not a senior veto unless associate_pay_ceiling is set.
    rich = posting(salary='USD 215000–215000 year', location='Chicago, IL')
    assert rejection(rich, engine, NOW) is None
    capped = engine.model_copy(update={'associate_pay_ceiling': 175_000})
    assert rejection(rich, capped, NOW).startswith('senior veto: pay starts at $215,000')
    assert rejection(posting(salary='USD 160000–180000 year', location='Chicago, IL'), capped, NOW) is None
    assert rejection(posting(salary='USD up to 250000 year', location='Chicago, IL'), capped, NOW) is None
    # Higher levels keep their own limits.
    higher = derive(selection(experience_levels=['Mid-Senior']))
    assert rejection(said, higher, NOW) is None


def test_description_office_days_outrank_remote_flag_and_country_only_labels():
    from career_agent.finder.criteria import is_remote, location_match
    engine = derive(selection())
    flagged = posting(location='Detroit, MI; United States', remote_status='remote',
                      description='This is a hybrid role based in Detroit; three days a week in the office.')
    assert not is_remote(flagged)
    assert rejection(flagged, engine, NOW) == 'Workplace · hybrid · Detroit, MI; United States'
    plain = replace(flagged, description='Work from anywhere in the US.')
    assert is_remote(plain)
    # "United States; United States" names no site: a configured city in the text decides.
    country_only = posting(location='United States; United States', remote_status='hybrid',
                           description='Hybrid in our Chicago office, 3 days a week.')
    assert location_match(country_only, engine)
    elsewhere = replace(country_only, description='Hybrid in our Denver office, 3 days a week.')
    assert not location_match(elsewhere, engine)


def test_posted_within_keeps_jobs_without_a_date():
    engine = derive(selection(posted_within_days=30))
    assert engine.posted_within_days == 30
    fresh = posting(posted_at=NOW.isoformat())
    assert rejection(fresh, engine, NOW) is None
    assert rejection(posting(posted_at=None), engine, NOW) is None
    old = posting(posted_at='2020-01-01T00:00:00+00:00')
    assert rejection(old, engine, NOW) == 'out-of-window or future posting date'


@pytest.mark.parametrize('text,minimum', [
    ('3-5 years', 3), ('5–7 years', 5), ('6-10+ years', 6), ('3 to 5 years', 3),
    ('At least 5 years', 5), ('Minimum of 4 years', 4),
    ('Three to five years of implementation experience, ideally in retail.', 3),
    ('3 – 5 yrs. required', 3), ('5 years of experience, industry experience preferred', 5),
])
def test_required_minimum_controls_level_and_experience_window(text, minimum):
    job = posting(title='Implementation Manager', description=text)
    assert posting_level(job).years == minimum
    for levels, limit in [(['Entry'], 2), (['Associate'], 3), (['Entry', 'Associate'], 3)]:
        expected = f'requires {minimum} years (maximum {limit})' if minimum > limit else None
        assert rejection(job, derive(selection(experience_levels=levels)), NOW) == expected
    for levels in (['Mid-Senior'], ['Director'], ['Executive'], []):
        assert rejection(job, derive(selection(experience_levels=levels)), NOW) is None
    exact = derive(selection(experience_years=minimum - 2, years_tolerance=2))
    assert rejection(job, exact, NOW) is None
    tighter = derive(selection(experience_years=minimum - 2, years_tolerance=1))
    assert rejection(job, tighter, NOW) == f'requires {minimum} years (maximum {minimum - 1})'


@pytest.mark.parametrize('title', [
    'Group Product Manager', 'Manager of Managers', 'Engineering Manager', 'Product Manager II',
    'Regional Manager', 'General Manager', 'Manager of Product',
])
def test_management_titles_alone_do_not_establish_level(title):
    job = posting(title=title)
    for level in ('Associate', 'Executive'):
        engine = derive(selection(custom_roles=[title], experience_levels=[level], individual_contributor_only=True))
        assert 'individual_contributor_only' not in engine.model_dump()
        assert decide(job, engine, NOW, FinderPreferences()).decision == 'maybe'


@pytest.mark.parametrize('title,level', [
    ('Implementation Manager III', 'Mid-Senior'), ('Head of Sales', 'Director'),
    ('Director of Operations', 'Director'), ('Vice President of Engineering', 'Executive'),
])
def test_explicit_tiers_still_apply_to_management_titles(title, level):
    job = replace(posting(title=title), site_seniority=level)
    for selected in ('Associate', 'Mid-Senior', 'Director', 'Executive'):
        engine = derive(selection(custom_roles=[title], experience_levels=[selected], individual_contributor_only=True))
        assert (rejection(job, engine, NOW) is None) is (selected == level)


def test_site_seniority_precedes_title_and_description_but_does_not_erase_required_years():
    engine = derive(selection())
    junior = posting(title='Senior Implementation Consultant', site_seniority='Entry',
                     description='Seniority level: Director')
    assert rejection(junior, engine, NOW) is None
    senior = posting(title='Junior Implementation Consultant', site_seniority='Director',
                     description='Seniority level: Entry')
    assert rejection(senior, engine, NOW) is None
    assert rejection(senior, derive(selection(strict_seniority=True)), NOW)
    experienced = posting(site_seniority='Associate', description='Requires 5–8 years of experience.')
    assert rejection(experienced, engine, NOW) is None
    explicit = derive(selection(experience_years=1, years_tolerance=2))
    assert rejection(experienced, explicit, NOW) == 'requires 5 years (maximum 3)'


@pytest.mark.parametrize('title', [
    'Product Manager', 'Project Manager', 'Program Manager', 'Customer Success Manager',
    'Technical Account Manager', 'Implementation Manager', 'Engineering Program Manager',
])
def test_unknown_level_is_kept_and_labeled(title):
    job = posting(title=title, description='No direct reports. Lead cross-functional projects. '
                  'Report to the Director. 5+ years preferred.')
    assert posting_level(job).level == 'Unknown'
    assert rejection(job, derive(selection(custom_roles=[title], individual_contributor_only=True)), NOW) is None


def test_year_limits_and_optional_or_unrelated_experience():
    entry = derive(selection(experience_levels=['Entry']))
    job = posting(description='2–3 years in implementation')
    assert posting_level(job).years == 2
    assert rejection(job, entry, NOW) is None
    assert rejection(job, derive(selection()), NOW) is None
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
    assert rejection(posting(description=description), derive(selection()), NOW) is None


@pytest.mark.parametrize('description', [
    '5 years of data engineering experience', '5 years of service delivery experience',
    'Minimum of 5 years of experience, degree preferred.', 'This is a senior individual contributor role.',
    'Seniority level: Mid-Senior',
    'This is a director-level position.', 'This role is open at Senior, Staff, or Principal level.',
])
def test_description_can_establish_seniority_without_a_senior_title(description):
    assert rejection(posting(description=description), derive(selection()), NOW)


@pytest.mark.parametrize('description', [
    'You have direct reports.', 'Manage a team of five.', 'Responsible for managing engineers.',
    'People management experience required.', 'Team-management skills required.',
    'You supervise a small technical team.', 'Manage a cross-functional team of 10 staff.',
    'Lead a remote team of 5 engineers.', 'You will manage five people.', 'You will manage five engineers.',
])
def test_people_management_alone_never_excludes(description):
    job = posting(title='Implementation Manager', description=description)
    assert posting_level(job).level == 'Unknown'
    for levels in (['Entry'], ['Associate'], ['Entry', 'Associate'], ['Mid-Senior'], ['Director'], ['Executive'], []):
        engine = derive(selection(experience_levels=levels, individual_contributor_only=True))
        assert rejection(job, engine, NOW) is None


def test_retired_management_setting_does_not_block_senior_contributors():
    criteria = derive(selection(experience_levels=['Mid-Senior'], individual_contributor_only=True))
    assert rejection(posting(title='Senior Implementation Manager'), criteria, NOW) is None
    assert rejection(posting(description='This is not a senior role.'), derive(selection()), NOW) is None


@pytest.mark.parametrize('description', [
    '5 years of experience in operations (retail experience is a plus).',
    '5 years of experience required, preferably in retail.',
    '5 years of experience required or more.',
])
def test_a_preferred_specialty_does_not_make_the_experience_optional(description):
    job = posting(description=description)
    assert rejection(job, derive(selection()), NOW) == 'requires 5 years (maximum 3)'
    for level in ('Mid-Senior', 'Director'):
        assert rejection(job, derive(selection(experience_levels=[level])), NOW) is None


@pytest.mark.parametrize('description', [
    ("Minimum Qualifications\n5+ years' project management, operations management or equivalent "
     "combination of education and related experience"),
    '4+ years of relevant product management experience or equivalent, preferably in retail.',
    'At least 3-5 years of project management experience or equivalent combination of education and work.',
    '**Necessary Qualifications:**\n* 5+ years of experience in logistics, manufacturing, or retail preferred',
    'Requires 4 years of experience\nOR equivalent experience.',
    'Requirements:\n2–5 years of experience as a consultant or equivalent.',
    'Minimum Qualifications:\n5+ years or equivalent education.',
])
def test_unquantified_alternatives_and_ambiguous_preferences_stay_eligible(description):
    job = posting(title='Implementation Manager', description=description)
    for level in ('Associate', 'Mid-Senior', 'Director'):
        engine = derive(selection(experience_levels=[level], salary_min=0))
        result = decide(job, engine, NOW, FinderPreferences())
        assert result.decision == 'maybe' and 'level unstated' in result.reason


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
    assert rejection(posting(description=description), derive(selection()), NOW) is None
