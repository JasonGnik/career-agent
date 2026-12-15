from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from career_agent.api import create_app
from career_agent.interview_resume import _draft
from test_tracing import configure, response


@pytest.mark.parametrize('separator', ['   ', '\t', ' | '])
def test_consistent_job_columns_keep_dates_and_duties_with_each_employer(separator):
    text = '\n'.join([
        'Experience',
        separator.join(['New Workshop', 'Lab Technician', 'April 2022 to Present']),
        'Calibrated precision instruments.',
        separator.join(['Older Workshop', 'Machinist', 'July 2020 to March 2022']),
        'Operated a lathe.',
    ])
    values = _draft(text)
    assert values['current_start'] == 'April 2022'
    assert values['current_duties'] == 'Calibrated precision instruments.'
    assert values['previous_company'] == 'Older Workshop'
    assert values['previous_title'] == 'Machinist'
    assert values['previous_start'] == 'July 2020'
    assert values['previous_end'] == 'March 2022'
    assert values['previous_duties'] == 'Operated a lathe.'


def test_resume_suggestions_are_metered_once_and_never_set_preferences(tmp_path, monkeypatch):
    configure(monkeypatch, tmp_path)
    monkeypatch.setenv('CAREER_INTERVIEW_MODEL', 'test-intake')
    calls = []
    summary = 'I wrote 12 test suites in Python.'
    source = b'Alex Example\n2 years of experience\nSkills: Python\nExperience\nWrote 12 test suites.'
    files = {'file': ('example.txt', source)}

    def create(**request):
        calls.append(request)
        values = {
            'summary': 'Python testing', 'experience_summary': summary,
            'years.experience': 12, 'target_roles': ['QA Engineer'],
            'adjacent_roles': ['Test Engineer'], 'work_authorization.status': 'us_citizen', 'authorized': True,
            'email': 'invented@example.test', 'reference': 'Someone', 'eeo_gender': 'invented',
            'salary_expectation': 80000, 'current_title': 'QA Engineer', 'work_countries': 'United States',
        }
        return response([dict(type='tool_use', id='tool1', name='propose_profile', input={'values': values})])

    messages = SimpleNamespace(count_tokens=lambda **kw: SimpleNamespace(input_tokens=100), create=create)
    monkeypatch.setattr('anthropic.Anthropic', lambda **kw: SimpleNamespace(messages=messages))
    with TestClient(create_app(tmp_path)) as client:
        path = '/profile/intake'
        local = client.post(path + '/resume', files=files).raise_for_status().json()
        assert not calls and local['cost_usd'] == 0
        draft = client.post(path + '/resume?enrich=true', files=files).raise_for_status().json()
        assert draft['suggestions'] == ['Test Engineer']
        assert draft['values']['adjacent_roles'] == []
        assert draft['values']['experience_summary'] == summary
        assert draft['values']['years.experience'] == 2
        assert not set(draft['values']).intersection({
            'work_countries', 'email', 'reference', 'eeo_gender', 'current_title', 'salary_expectation',
            'work_authorization.status', 'authorized', 'target_roles',
        })
        answer = {'edits': {'target_roles': ['Tester'], 'adjacent_roles': draft['suggestions']}}
        client.post(path, json=answer).raise_for_status()
        saved = client.get(path).raise_for_status().json()
        assert saved['cost_usd'] == draft['cost_usd'] == pytest.approx(.00014)
        assert saved['values']['adjacent_roles'] == saved['suggestions']
        details = {
            'email': 'alex@example.test', 'phone': '3125550100', 'city': 'Chicago',
            'levels.keep': ['associate'], 'employment_types': ['full_time'], 'degree.held': 'bachelor',
            'work_modes': ['remote'], 'locations.tiers': [['remote_us']], 'pay.minimum_annual_usd': 75000,
            'travel.cut_above': 't11_25', 'travel.rank_lower_above': 't0_10', 'work_authorization.status': 'us_citizen',
            'work_authorization.needs_sponsorship': False, 'clearance.held': 'none', 'clearance.will_obtain': False,
            'start_date': '2030-06-01', 'notice_period': '2 weeks', 'willing_to_relocate': False,
            'period': 'week', 'picks': 5, 'eeo_gender': 'Female',
        }
        client.post(path, json={'edits': details}).raise_for_status()
        client.post(path, json={'confirm': True}).raise_for_status()
        confirmed = client.get(path).raise_for_status().json()
        assert confirmed['confirmed']
        assert confirmed['values']['summary'] == 'Python testing'
        assert confirmed['values']['eeo_gender'] == 'Female'
        client.post(path, json={'edits': {'eeo_gender': None}}).raise_for_status()
        assert 'eeo_gender' not in client.get(path).json()['values']
        client.post(path, json={'confirm': True}).raise_for_status()
        assert 'eeo_gender' not in client.get(path).json()['values']
        assert len(calls) == 1


def test_failed_analysis_keeps_local_resume_and_displays_metered_cost(tmp_path, monkeypatch):
    configure(monkeypatch, tmp_path)
    monkeypatch.setenv('CAREER_INTERVIEW_MODEL', 'test-intake')
    messages = SimpleNamespace(
        count_tokens=lambda **kw: SimpleNamespace(input_tokens=100),
        create=lambda **kw: response([{'type': 'text', 'text': 'invalid tool response'}]),
    )
    monkeypatch.setattr('anthropic.Anthropic', lambda **kw: SimpleNamespace(messages=messages))
    with TestClient(create_app(tmp_path)) as client:
        files = {'file': ('example.txt', b'Alex Example\nalex@example.test')}
        client.post('/profile/intake/resume?enrich=true', files=files).raise_for_status()
        draft = client.get('/profile/intake').raise_for_status().json()
        assert 'locally' in draft['resume_warning']
        assert draft['values']['email'] == 'alex@example.test'
        assert draft['cost_usd'] == pytest.approx(.00028)
