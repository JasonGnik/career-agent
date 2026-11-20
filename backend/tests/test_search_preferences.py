"""Preference/dealbreaker contracts. Scripted tools only; no live accounts or credit."""
from urllib.parse import urlsplit, parse_qs
import pytest
from pydantic import ValidationError
from career_agent.models import Preferences
from career_agent.filters import apply_filters
from career_agent.browser_source import search_url
from career_agent.harness import discovery_checks
from career_agent.postings import inspect_posting
from career_agent.providers import BudgetStop
from support import discovery_item
from test_discovery import lead, run_agent, ScriptedModel


def job(**overrides):
    row = lead()
    return {**row, 'description': row['content'], 'remote_status': 'hybrid',
            'experience_level': 'mid_senior', 'employment_type': 'contract',
            'salary_min': 60000, 'salary_max': 80000, 'salary_currency': 'USD', 'salary_period': 'annual', **overrides}


def test_legacy_settings_preserve_requirements_and_new_settings_can_be_soft():
    old = Preferences(workplace_types=['remote']).model_dump()
    assert apply_filters([job()], old)[0] == []
    soft = Preferences(workplace_types=['remote'], must_have=[]).model_dump()
    rows, rejected = apply_filters([job()], soft)
    assert not rejected and rows[0]['match_label'] == 'worth_considering'
    assert rows[0]['preference_tradeoffs'] == ['workplace types']


@pytest.mark.parametrize('field,selection', [('workplace_types', ['remote']), ('experience_levels', ['entry']), ('employment_types', ['full_time']), ('posted_within_days', 1)])
def test_only_must_have_conflicts_exclude(field, selection):
    row = job(source_posted_at='2020-01-01')
    assert apply_filters([row], Preferences(**{field: selection}, must_have=[]).model_dump())[0]
    assert not apply_filters([row], Preferences(**{field: selection}, must_have=[field]).model_dump())[0]


def test_unknown_policy_applies_to_requirements_not_preferences():
    row = job(remote_status='unknown')
    soft = Preferences(location='', workplace_types=['remote'], must_have=[], unknown_policy='exclude').model_dump()
    rows, rejected = apply_filters([row], soft)
    assert not rejected and rows[0]['match_label'] == 'needs_checking'
    soft['must_have'] = ['workplace_types']
    assert not apply_filters([row], soft)[0]
    soft['unknown_policy'] = 'include_flagged'
    assert apply_filters([row], soft)[0]


def test_desired_pay_is_soft_but_minimum_and_exclusions_remain_hard():
    prefs = Preferences(salary_target=90000, must_have=[]).model_dump()
    assert apply_filters([job()], prefs)[0][0]['preference_tradeoffs'] == ['salary target']
    prefs['salary_min'] = 85000
    assert not apply_filters([job()], prefs)[0]
    prefs.update(salary_min=None, excluded_companies='Example')
    assert not apply_filters([job()], prefs)[0]
    with pytest.raises(ValidationError, match='minimum pay'):
        Preferences(salary_target=90000, salary_min=100000)
    with pytest.raises(ValidationError, match='kind of work'):
        Preferences(target_roles=' , ')


def test_remote_has_one_source_of_truth():
    assert Preferences(workplace_types=['remote'], must_have=[]).remote == 'preferred'
    assert Preferences(workplace_types=['remote'], must_have=['workplace_types']).remote == 'required'
    assert Preferences(remote='required', workplace_types=['hybrid'], must_have=['workplace_types']).remote == 'any'


def test_linkedin_native_filters_only_enforce_requirements():
    fields = dict(location='Chicago', radius_miles=25, workplace_types=['remote'], experience_levels=['entry'], employment_types=['full_time'], posted_within_days=7)
    soft = Preferences(**fields, must_have=[]).model_dump()
    assert parse_qs(urlsplit(search_url('project manager', soft)).query) == {'keywords': ['project manager']}
    hard = Preferences(**fields, must_have=list(fields.keys() - {'radius_miles'})).model_dump()
    query = parse_qs(urlsplit(search_url('project manager', hard)).query)
    assert query['f_WT'] == ['2'] and query['f_E'] == ['2'] and query['f_JT'] == ['F']
    assert query['location'] == ['Chicago'] and query['distance'] == ['25'] and query['f_TPR'] == ['r604800']


def test_explicit_seniority_evidence_obeys_importance():
    row = job(title='Senior Project Manager')
    page = inspect_posting(row, row['content'])
    checks = discovery_checks(row, page, Preferences(experience_levels=['entry'], must_have=[]).model_dump())
    assert all(c['importance'] == 'preferred' for c in checks if c['filter'] in ('experience_levels', 'source_seniority'))


@pytest.mark.parametrize('body', ['Requires 1–3 years of experience and up to 100% travel.', 'Requires citizenship, clearance and 3–5 years of experience.'])
def test_adoption_roles_cannot_be_silently_rejected_for_invented_requirements(tmp_path, body):
    row = lead(title='AI Adoption Specialist')
    row['content'] += body
    model = ScriptedModel([('search_jobs', {'query': 'AI implementation'}), ('read_postings', {'source_ids': ['one']}),
        ('submit_jobs', {'jobs': [], 'rejected': [{'source_id': 'one', 'category': 'off_target_role', 'reason': body}]}), BudgetStop('Offline endpoint')])
    _, run, events = run_agent(tmp_path, model, rows=[row], prefs={'experience_levels': ['entry', 'associate'], 'must_have': ['experience_levels']})
    assert not run['rejections'] and run['deferred'][0]['origin'] == 'role_review'
    assert run['deferred'][0]['url'] == row['url']
    assert not any(e['kind'] == 'candidate_rejected' for e in events)


def test_whole_harness_accepts_tradeoff_and_stops_at_target(tmp_path):
    row = lead(title='Senior Project Manager')
    model = ScriptedModel([('search_jobs', {'query': 'project manager'}), ('read_postings', {'source_ids': ['one']}),
        ('submit_jobs', {'jobs': [discovery_item(row)]})])
    _, run, events = run_agent(tmp_path, model, rows=[row], target=1, prefs={'experience_levels': ['entry'], 'must_have': []})
    assert run['status'] == 'completed' and run['stop_reason'] == 'target_reached'
    assert run['jobs'][0]['match_label'] == 'worth_considering'
    assert 'source seniority' in run['jobs'][0]['preference_tradeoffs']
    assert len([e for e in events if e['kind'] == 'search_started']) == 1


def test_preferences_save_round_trip_and_snapshot_are_consistent(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from career_agent.api import create_app
    monkeypatch.setenv('CAREER_ALLOW_LIVE', '0')
    monkeypatch.setenv('CAREER_DATA_DIR', str(tmp_path))
    client = TestClient(create_app(tmp_path))
    payload = Preferences(target_roles='Project Manager, Operations', workplace_types=['remote'], must_have=['location'], salary_target=90000, salary_min=70000, discovery_target=10, locations=['Chicago', 'New York'], industry_options=['Healthcare'], search_note='AI adoption work.').model_dump()
    result = client.put('/preferences', json=payload)
    assert result.status_code == 200, result.text
    saved = client.get('/state').json()['preferences']
    assert saved['locations'] == ['Chicago', 'New York'] and saved['industry_options'] == ['Healthcare']
    assert saved['search_note'] == 'AI adoption work.'
    assert saved['must_have'] == ['location'] and saved['remote'] == 'preferred'
    assert saved['salary_target'] == 90000 and saved['salary_min'] == 70000 and saved['discovery_target'] == 10
    invalid = client.put('/preferences', json={**payload, 'salary_min': 100000})
    assert invalid.status_code == 422
    assert client.get('/state').json()['preferences'] == saved


def test_multiple_locations_are_alternatives_and_legacy_city_is_preserved():
    assert Preferences().locations is None
    prefs = Preferences(locations=[' Chicago ', 'New York', 'chicago'], must_have=['location']).model_dump()
    assert prefs['locations'] == ['Chicago', 'New York'] and prefs['location'] == 'Chicago'
    rows, _ = apply_filters([job(location='New York, NY')], prefs)
    assert next(c for c in rows[0]['filter_checks'] if c['filter'] == 'location')['status'] == 'clear'
    assert Preferences(locations=[]).location == ''
    with pytest.raises(ValidationError): Preferences(locations=[' '])
    with pytest.raises(ValidationError): Preferences(locations=['x'*201])


def test_location_specific_urls_keep_shared_cache_scope():
    from career_agent.browser_source import criteria_key, _search_key
    prefs = Preferences(locations=['Chicago', 'San Francisco'], must_have=['location'], radius_miles=25).model_dump()
    other = {**prefs, 'location': 'San Francisco'}
    assert criteria_key(prefs) == criteria_key(other)
    assert _search_key('PM', prefs) != _search_key('PM', other)
    assert parse_qs(urlsplit(search_url('PM', other)).query)['location'] == ['San Francisco']
    assert parse_qs(urlsplit(search_url('PM', other)).query)['distance'] == ['25']


def test_industry_choices_and_note_round_trip():
    prefs = Preferences(industry_options=['Healthcare', 'Technology', 'healthcare'], search_note='Interested in AI adoption.')
    assert prefs.industry_options == ['Healthcare', 'Technology']
    assert prefs.industries == 'Healthcare, Technology'
    assert Preferences.model_validate(prefs.model_dump()).search_note == prefs.search_note


def test_search_location_is_passed_and_traced(tmp_path):
    from career_agent.store import Store
    from career_agent.harness import execute
    store = Store(tmp_path)
    store.put('one', 'settings', 'preferences', Preferences(locations=['Chicago', 'New York'], must_have=['location']).model_dump())
    store.enqueue('one', {'mode': 'anthropic', 'source': 'linkedin_browser', 'max_results': 1})
    row = {**lead(), 'location': 'New York'}
    observed = []
    def loader(query, prefs):
        observed.append((query, prefs['location'], prefs['locations']))
        return [row], []
    model = ScriptedModel([('search_jobs', {'query': 'PM', 'location': 'New York'}), ('read_postings', {'source_ids': ['one']}), ('submit_jobs', {'jobs': [discovery_item(row)]})])
    from support import read_test_pages
    execute(store, store.claim(), model, source_loader=loader, page_reader=read_test_pages)
    run = store.runs('one')[0]
    assert run['status'] == 'completed'
    assert observed == [('PM', 'New York', ['Chicago', 'New York'])]
    assert next(e for e in store.events('one', run['id']) if e['kind'] == 'search_started')['payload']['location'] == 'New York'


def test_invalid_search_location_never_reaches_source(tmp_path):
    model = ScriptedModel([('search_jobs', {'query': 'PM', 'location': 'London'}), BudgetStop('offline endpoint')])
    _, run, events = run_agent(tmp_path, model, prefs={'locations': ['Chicago', 'New York']})
    assert not any(e['kind'] == 'search_started' for e in events)
    assert not run['jobs']


def test_same_role_query_in_two_cities_is_not_a_duplicate_search(tmp_path):
    from career_agent.store import Store
    from career_agent.harness import execute
    from support import read_test_pages
    store = Store(tmp_path)
    store.put('one', 'settings', 'preferences', Preferences(locations=['Chicago', 'New York'], search_note='AI adoption roles.').model_dump())
    store.enqueue('one', {'mode': 'anthropic', 'source': 'web', 'max_results': 2})
    rows = {'Chicago': lead('chicago'), 'New York': {**lead('new-york'), 'location': 'New York'}}
    calls = []
    def loader(query, prefs):
        calls.append((query, prefs['location']))
        assert prefs['search_note'] == 'AI adoption roles.'
        return [rows[prefs['location']]], []
    model = ScriptedModel([('search_jobs', {'query': 'PM', 'location': 'Chicago'}),
        ('search_jobs', {'query': 'PM', 'location': 'New York'}),
        ('read_postings', {'source_ids': ['chicago', 'new-york']}),
        ('submit_jobs', {'jobs': [discovery_item(r) for r in rows.values()]})])
    execute(store, store.claim(), model, source_loader=loader, page_reader=read_test_pages)
    assert calls == [('PM Chicago', 'Chicago'), ('PM New York', 'New York')]
    assert len(store.runs('one')[0]['jobs']) == 2


def test_applied_linkedin_id_is_excluded_across_tracking_urls(tmp_path):
    from career_agent.store import Store
    from career_agent.harness import execute
    from support import BatchProvider, read_test_pages
    store = Store(tmp_path)
    store.put('one', 'application', 'a1', {'url': 'https://www.linkedin.com/jobs/view/project-manager-123456789/?trackingId=old', 'status': 'submitted'})
    applied = {**lead('new-source-id'), 'url': 'https://www.linkedin.com/jobs/view/123456789/'}
    other = {**lead('other'), 'url': 'https://www.linkedin.com/jobs/view/987654321/'}
    store.enqueue('one', {'mode': 'anthropic', 'source': 'web', 'max_results': 1})
    execute(store, store.claim(), BatchProvider(), source_loader=lambda *a: ([applied, other], []), page_reader=read_test_pages)
    run = store.runs('one')[0]
    assert [j['id'] for j in run['jobs']] == ['other']
    assert run['rejections'][0]['origin'] == 'application_record'
