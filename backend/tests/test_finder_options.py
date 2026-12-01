"""Selection catalog, migrations and the actual rules behind the Finder controls."""
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from pydantic import ValidationError

from career_agent.finder.criteria import Criteria, JobRecord, display_location, rejection, rule_checks
from career_agent.finder.model import judge, rewrite
from career_agent.finder.options import LEVELS, Selections, derive, migrate, options
from career_agent.providers import ModelReply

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


def test_selection_derives_titles_level_and_narrow_rules_and_supplies_readable_judge_context():
    settings = selection(note='Prefer individual contributor work.')
    engine = derive(settings)
    assert derive(settings) == engine and settings.cities == ['Chicago, IL']
    assert engine.target_roles == ['Implementation Manager', 'Delivery Lead']
    assert engine.seed_titles == [*options()['roles']['Implementation Manager / Consultant'], 'Delivery Lead']
    assert engine.max_years_required == 4 and set(engine.excluded_title_terms) >= {'staff', 'principal', 'director', 'vp', 'head of'}
    assert engine.must_have_keywords == []
    assert rejection(posting(), engine, NOW) is None
    assert rejection(posting(title='Director of Implementation Consulting'), engine, NOW)
    assert rejection(posting(description='At least 6 years of experience required.'), engine, NOW)
    assert rejection(posting(description='This role requires extensive travel.'), engine, NOW) is None
    assert rejection(posting(description='No travel or security clearance required.'), engine, NOW) is None
    calls = {}

    class Capture:
        def generate(self, messages, tools, system, *, stage, output_limit):
            calls[stage] = json.loads(messages[0]['content'])
            return ModelReply([])

    rewrite(Capture(), engine)
    judge(Capture(), posting(), engine, [])
    assert calls['finder_rewrite'] == {'target_roles': engine.target_roles, 'seed_titles': engine.seed_titles}
    context = calls['finder_judge/ashby_site_search']
    assert context['criteria']['candidate_notes'] == ''
    guidance = ' '.join(context['criteria']['selection_guidance'])
    for phrase in ('Entry, Associate (maximum 4 years required)', '$120,000', 'Remote (US & Canada)',
                   'Chicago, IL (Hybrid)'):
        assert phrase in guidance
    assert context['requested_checks'] == ['Role match', 'Minimum annual salary USD 120,000']
    assert 'travel' not in guidance and 'sponsorship' not in guidance


@pytest.mark.parametrize('mode,location,accepted', [
    ('hybrid', 'Chicago, Illinois', True), ('unknown', 'Chicago (Hybrid)', True),
    ('onsite', 'Chicago, IL', False), ('unknown', 'Chicago, IL', False), ('hybrid', 'Denver, CO', False),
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
                                            ('2026-10-02T18:00:00+05:00', False), (None, False)])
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
    assert (saved.salary_min, saved.target_count, saved.posted_within_days) == (130000, 5, 9)
    assert 'Insights Partner' in saved.role_list
    assert not {'note', 'preferences'} & saved.model_dump().keys()


def test_previously_custom_role_that_is_now_a_preset_stays_selected():
    selected = Selections(custom_roles=['data ENGINEER', 'Example role'])
    assert selected.role_categories == ['Data Engineer'] and selected.custom_roles == ['Example role']
    assert selected.role_list.count('Data Engineer') == 1


def test_catalog_and_validation_and_cli_yaml(tmp_path):
    assert set(options()['routes']) == {'greenhouse_site_search', 'ashby_site_search', 'freehire_search', 'linkedin_guest_search'}
    assert len(options()['roles']) == 13
    for field in ('role_categories', 'workplace', 'experience_levels', 'routes'):
        with pytest.raises(ValidationError):
            Selections(**{field: ['unknown']})
    for invalid in [{'target_count': 4}, {'salary_min': 11001}, {'custom_roles': ['FDE', 'fde']}]:
        with pytest.raises(ValidationError):
            Selections(**invalid)
    path = tmp_path / 'criteria.yaml'
    path.write_text('role_categories: [Implementation Manager / Consultant]\nworkplace: [Remote]\nexperience_levels: [Entry, Associate]\n')
    config = Criteria.load(path)
    assert config.remote_ok and config.max_years_required == 4 and 'Implementation Consultant' in config.seed_titles
    assert Criteria.load(Path(__file__).parents[1] / 'criteria.example.yaml').must_have_keywords == ['SQL']
    assert not derive(Selections()).target_roles and derive(Selections()).salary_min is None
    assert list(LEVELS) == options()['experience_levels']


def test_structured_cli_dry_run_offers_hybrid_jobs_with_no_external_transports(tmp_path, monkeypatch, capsys):
    from career_agent.finder.__main__ import main
    monkeypatch.setenv('CAREER_DATA_DIR', str(tmp_path / 'synthetic'))
    path = tmp_path / 'criteria.yaml'
    path.write_text('role_categories: [Solutions Engineer]\ncities: ["Chicago, IL"]\nworkplace: [Hybrid]\ntarget_count: 5\n')
    assert main(['run', '--dry-run', '--criteria', str(path)]) == 0
    assert '5/5 new jobs saved' in capsys.readouterr().out


def test_structured_cli_can_still_apply_legacy_file_settings(tmp_path):
    path = tmp_path / 'criteria.yaml'
    path.write_text('role_categories: [Data Analyst]\nworkplace: [Remote]\npreferences: [No on-call]\nnote: Example context\n'
                    'per_branch_search_budget: 2\nbacklog_cap: 3\nrecency_bonus: 1\ntavily_credit_usd: 0.01\n')
    engine = Criteria.load(path)
    assert engine.candidate_notes == 'Example context' and engine.preference_checks == ['No on-call']
    assert engine.dealbreakers and (engine.per_branch_search_budget, engine.backlog_cap) == (2, 3)
    assert (engine.recency_bonus, engine.tavily_credit_usd) == (1, .01)


def test_default_routes_cap_and_large_target_migration():
    settings = Selections()
    assert settings.routes == ['freehire_search'] and settings.target_count == 20 and not settings.prefer_startups
    full = derive(Selections(target_count=100, prefer_startups=True))
    assert full.backlog_cap == 120 and full.target_count == 100
    assert migrate(full).target_count == 100 and migrate(full).prefer_startups
    assert migrate(full.model_copy(update={'target_count': 101})).target_count == 100
    with pytest.raises(ValidationError):
        Selections(target_count=101)


@pytest.mark.parametrize('title', [
    'Senior Project Manager', 'Sr. Project Manager', 'Staff Project Manager', 'Lead Project Manager',
    'Principal Project Manager', 'Director of Project Management', 'Engineering Manager', 'Manager of Managers',
    'Head of Programs', 'VP of Programs', 'Chief of Programs', 'Project Manager Intern', 'Project Manager Internship',
])
def test_above_associate_or_intern_title_is_excluded_without_years(title):
    engine = derive(selection(custom_roles=[title]))
    assert rejection(posting(title=title), engine, NOW).startswith('excluded title term:')


@pytest.mark.parametrize('title', ['Project Manager', 'Technical Project Manager', 'Implementation Manager',
                                   'Program Manager', 'Leadership Program Manager', 'Internal Project Manager'])
def test_associate_manager_titles_pass(title):
    engine = derive(selection(custom_roles=[title]))
    assert rejection(posting(title=title), engine, NOW) is None


def test_associate_year_ceiling_only_applies_to_required_experience():
    engine = derive(selection())
    for years in ('4 years required', '5+ years of experience preferred'):
        assert rejection(posting(description=years), engine, NOW) is None
    assert rejection(posting(description='Requires 5+ years of experience.'), engine, NOW) == 'requires 5 years (maximum 4)'
    assert rejection(posting(description='Requires 5+ yrs. of experience.'), engine, NOW) == 'requires 5 years (maximum 4)'
    assert rejection(posting(experience_years_min=5), engine, NOW) == 'requires 5 years (maximum 4)'
    assert rejection(posting(experience_years_min=5, description='5 yrs preferred.'), engine, NOW) is None
    assert rejection(posting(employment_type='internship'), engine, NOW) == 'excluded employment type: internship'
    for level in ('Mid-Senior', 'Director', 'Executive'):
        higher = derive(selection(experience_levels=[level]))
        assert rejection(posting(title='Lead Implementation Consultant'), higher, NOW) is None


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
    assert rejection(nyc, config, NOW) == 'location outside configured locations'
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
    ('United States', ['US'], False, False), ('Seattle; United States', ['US'], True, False)])
def test_country_only_postings_require_matching_remote_selection(location, regions, remote, accepted):
    config = derive(selection(remote_regions=regions, workplace=['On-site', 'Hybrid', *(['Remote'] if remote else [])]))
    role = posting(location=location, remote_status='unknown')
    assert (rejection(role, config, NOW) is None) is accepted
    assert rule_checks(role, config, NOW)[0].met is accepted


def test_remote_conflict_years_and_contract_types():
    remote = derive(selection(workplace=['Remote']))
    assert rejection(posting(location='United States', remote_status='remote',
                     description='This role is strictly on-site.'), remote, NOW)
    for description in ('Six years of experience.', 'Requires 6+ years of Python.'):
        assert 'requires 6 years' in rejection(posting(description=description), derive(selection()), NOW)
    for kind in ('full-time','part-time','contract','temporary'):
        assert rejection(posting(employment_type=kind), derive(selection()), NOW) is None
