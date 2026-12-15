import json
from types import SimpleNamespace

import pytest

from career_agent.interview_model import availability, extract
from career_agent.interview_schema import DEFAULTS, FIELDS
from career_agent.store import Store
from test_tracing import configure, response


@pytest.fixture
def interview_model(tmp_path, monkeypatch):
    configure(monkeypatch, tmp_path)
    monkeypatch.setenv('CAREER_INTERVIEW_MODEL', 'test-intake')
    store = Store(tmp_path)
    requests = []

    def run(data, answers, *, malformed=False):
        def create(**args):
            requests.append(args)
            if malformed:
                return response([{'type': 'text', 'text': 'unexpected'}])
            return response([dict(type='tool_use', id='tool1', name='propose_profile', input=data)])

        messages = SimpleNamespace(count_tokens=lambda **kw: SimpleNamespace(input_tokens=100), create=create)
        monkeypatch.setattr('anthropic.Anthropic', lambda **kw: SimpleNamespace(messages=messages))
        return extract(store, 'scope', 'interview-1', 'Synthetic document.', answers, DEFAULTS, FIELDS)

    return run, store, requests


def test_metered_round_keeps_private_input_and_output_out_of_trace(interview_model):
    run, store, requests = interview_model
    assert availability(store.app_path.parent) == 'test-intake'
    answers = [
        dict(prompt='Roles?', text='Shipwright', keys=['target_roles']),
        dict(prompt='Other skills?', text='TIG welding', keys=['skills']),
    ]
    result = run({'values': {'target_roles': ['Shipwright'], 'adjacent_roles': ['Shipfitter']}}, answers)
    [request] = requests
    assert request['model'] == result['model'] == 'test-intake'
    assert request['tool_choice']['name'] == 'propose_profile'
    context = json.loads(request['messages'][0]['content'])
    assert context['resume'] == 'Synthetic document.'
    assert [row['answer'] for row in context['answers']] == ['Shipwright', 'TIG welding']
    assert result['cost_usd'] == pytest.approx(.00014)
    run({'values': {}}, answers)
    assert store.run_cost('scope', 'interview-1')['estimated_usd'] == pytest.approx(.00028)
    events = json.dumps(store.events('scope', 'interview-1'))
    for private in ('Synthetic document.', 'Shipwright', 'Shipfitter', 'TIG welding'):
        assert private not in events


@pytest.mark.parametrize('answer,declined', [('Skip EEO, leave blank.', False), ('Decline all disclosures.', True)])
def test_disclosure_choice_and_history_rules_cannot_be_overridden_by_model(interview_model, answer, declined):
    run, _, _ = interview_model
    keys = [key for key in FIELDS if key.startswith('eeo_')]
    result = run({'values': {'eeo_race': 'invented', 'skip': ['seen'], 'company_history_tags': ['saved_before'],
                             'form_fake': 'yes', 'arbitrary': 1}}, [dict(prompt='Optional EEO?', text=answer, keys=keys)])
    if declined:
        assert result['values'] == dict.fromkeys(keys, 'Decline to answer')
    else:
        assert not result['values']
        assert result['skipped'] == keys


def test_proposals_keep_additional_rows_and_convert_units(interview_model):
    run, _, _ = interview_model
    result = run({
        'values': {'years.experience': 3, 'max_years_required': 6, 'preferred_travel_percent': 10,
                   'max_travel_percent': 38, 'city': 'Chicago', 'state': 'IL', 'country': 'US',
                   'phone': '312-555-0108', 'previous_company': 'Studio', 'school': 'Academy'},
        'other_jobs': [{'previous_company': 'Workshop', 'previous_start': '2021'}],
        'other_schools': [{'school': 'Institute'}],
        'issues': {'picks': 'How many?', 'previous_company': 'Duplicate confirmation?'},
    }, [dict(prompt='Travel?', text='10% preferred, 38% max. My phone is 312-555-0108.', keys=['travel.cut_above'])])
    assert result['issues'] == {'picks': 'How many?'}
    values = result['values']
    assert values['location'] == 'Chicago, IL'
    assert values['phone_country'] == 'United States' and values['phone_country_code'] == '+1'
    assert values['years.stretch'] == 3
    assert values['travel.cut_above'] == 't26_40' and values['travel.rank_lower_above'] == 't0_10'
    assert values['experience.interview2.company'] == 'Workshop'
    assert values['experience.interview2.start'] == '2021'
    assert values['education.interview2.school'] == 'Institute'


def test_accepted_range_is_not_the_number_of_extra_years(interview_model):
    run, _, _ = interview_model
    result = run({'values': {'years.experience': 2, 'extra_years': 4}}, [
        dict(prompt='Extra years?', text='2 years but could apply to 4-5.', keys=['years.stretch'])])
    assert result['values']['years.stretch'] == 3


def test_incomplete_reply_is_still_metered(interview_model):
    run, store, _ = interview_model
    with pytest.raises(ValueError, match='Incomplete interview'):
        run({}, [], malformed=True)
    assert store.run_cost('scope', 'interview-1')['estimated_usd'] > 0


def test_city_does_not_authorize_guessing_or_skipping_postal_code(interview_model):
    run, _, _ = interview_model
    result = run({'values': {'postal_code': '60601'}, 'skipped': ['postal_code']}, [
        dict(prompt='Address and links?', text='Chicago. No GitHub or portfolio.',
             keys=['postal_code', 'github_url', 'portfolio_url'])])
    assert 'postal_code' not in result['values']
    assert result['skipped'] == ['github_url', 'portfolio_url']


def test_numeric_answers_do_not_override_corrections(interview_model):
    run, _, _ = interview_model
    expected = {'start_date': '2030-12-18', 'picks': 5, 'period': 'week'}
    result = run({'values': expected}, [
        dict(prompt='Start?', text='I can start two weeks from now. Correction, December 18 2030.', keys=['start_date']),
        dict(prompt='Pace?', text='5 jobs per day. Actually make that weekly.', keys=['picks', 'period'])])
    assert result['values'] == expected


def test_unmapped_roles_are_still_searchable(interview_model):
    run, _, _ = interview_model
    result = run({'values': {'target_roles': ['Shipwright'], 'families.wanted': ['made_up'],
                             'adjacent_roles': ['Shipfitter']}}, [])
    assert result['values']['target_roles'] == ['Shipwright']
    assert result['values']['adjacent_roles'] == ['Shipfitter']
    assert 'families.wanted' not in result['values']


def test_travel_is_a_separate_decision_from_work_location(interview_model):
    run, _, _ = interview_model
    result = run({'values': {'max_travel_percent': 0, 'preferred_travel_percent': 0}}, [
        dict(prompt='Location and travel?', text='Remote only.', keys=['locations.tiers', 'travel.cut_above'])])
    assert 'travel.cut_above' not in result['values']
    assert 'travel.rank_lower_above' not in result['values']


def test_preserving_interview_columns_keeps_document_validation():
    from career_agent.profile_import import read_document

    source = b'Shipwright    Example Boat Yard    June 2020 to Present'
    assert read_document(source, 'job.txt', 'resume', preserve_layout=True) == source.decode()
    assert read_document(source, 'job.txt', 'resume') == 'Shipwright Example Boat Yard June 2020 to Present'
    with pytest.raises(ValueError, match='readable'):
        read_document(b' ' * 300, 'blank.txt', 'resume', preserve_layout=True)


def test_skill_is_not_a_certification_or_a_source_for_an_invented_phone(interview_model):
    run, _, _ = interview_model
    answer = dict(prompt='Anything else?', keys=['skills'], text='I use Epic and ACLS.')
    data = {'experience_summary': 'I use Epic. I hold ACLS certification.', 'phone': '3125550100'}
    values = run(dict(values=data), [answer])['values']
    assert values['experience_summary'] == 'I use Epic.'
    assert 'phone' not in values
