from fastapi.testclient import TestClient

from career_agent.api import LOCAL_SCOPE, create_app
from career_agent.ats_schema import ApplicationForm, FormField
from career_agent.deck_answers import draft_answers, load_profile
from career_agent.deck_intake import QUESTIONS, manual_materials


def test_confirmed_answers_reach_review_and_matching_application_questions(tmp_path):
    answers = {
        'target_roles': ['Engineer'], 'levels.keep': ['associate'], 'employment_types': ['full_time'],
        'work_modes': ['remote'], 'locations.tiers': [['remote_us']], 'willing_to_relocate': False,
        'travel.cut_above': 't0_0', 'travel.rank_lower_above': 't0_0', 'pay.minimum_annual_usd': 90000,
        'salary_depends': True, 'start_date': '2030-02-01', 'notice_period': 'Two weeks',
        'work_authorization.status': 'us_permanent_resident', 'authorized': True,
        'work_authorization.needs_sponsorship': False, 'clearance.held': 'none', 'clearance.will_obtain': True,
        'has_restrictive_agreement': False, 'legal_name': 'Sample Candidate', 'email': 'sample@example.test',
        'phone': '3125550100', 'phone_country': 'United States', 'phone_country_code': '+1',
        'street_address': '1 Example Road', 'city': 'Chicago', 'state': 'IL', 'postal_code': '60601',
        'country': 'United States', 'work_countries': 'United States', 'years.experience': 2,
        'management_experience': 'managed_1_4', 'experience_summary': 'Tested tools.',
        'degree.held': 'bachelor', 'school': 'Sample College', 'credential': 'BS in Testing',
        'school_dates': 'May 2020', 'posting_age': 'd7', 'picks': 20, 'period': 'day',
        'cover_letters': False, 'cover_letter_voice': 'Plain', 'eeo_gender': 'Decline to answer',
        'eeo_race': 'Two or more races', 'eeo_ethnicity': 'Not Hispanic or Latino',
        'eeo_hispanic_or_latino': 'No', 'eeo_veteran': 'Not a protected veteran',
        'eeo_disability': 'Decline to answer',
    }
    with TestClient(create_app(tmp_path)) as client:
        store = client.app.state.store
        client.post('/profile/intake', json={'edits': answers}).raise_for_status()
        assert client.get('/apply-deck/intake').json()['interview'] == []
        client.post('/profile/intake', json={'confirm': True}).raise_for_status()
        result = client.get('/apply-deck/intake').raise_for_status().json()
        review = {r['id']: r['value'] for r in result['interview']}
        assert not answers.keys() - review.keys()
        assert review['work_authorization.status'] == 'US permanent resident'
        assert review['willing_to_relocate'] == 'No'
        assert review['pay.minimum_annual_usd'] == '$90,000'
        assert review['travel.cut_above'] == '0%'
        assert review['eeo_gender'] == 'Decline to answer'
        assert review['cover_letters'] == 'No'
        rows = {r['id']: r['value'] for r in result['answers']}
        expected = dict(school='Sample College', degree='Bachelor’s', major='Testing', graduation='May 2020',
                        clearance_held='No', citizen='No', travel='No', travel_amount='0%')
        assert {key: rows['rule:' + key] for key in expected} == expected
        assert not rows['rule:clearance_eligible'] and not rows['rule:office']
        assert not rows['salary_estimate_low'] and not rows['salary_estimate_high']

        profile, files, cfg = load_profile(store, LOCAL_SCOPE)
        assert not profile['eeo']
        manual = manual_materials(store, LOCAL_SCOPE, {'job': {}})
        assert not {r['label'] for r in result['interview'] if r['id'].startswith('eeo_')} & manual['answers'].keys()
        fields = [FormField(id=k, name=k, label=QUESTIONS[k], type='text', raw_type='text', required=True)
                  for k in expected]
        form = ApplicationForm(ats='greenhouse', board='test', job_id='1', title='Role', apply_url='',
                               source_url='', fields=fields)
        drafts, _ = draft_answers(store, LOCAL_SCOPE, form, {'company': 'Example'}, profile, files, cfg)
        assert {key: draft.value for key, draft in drafts.items()} == expected
        assert drafts['travel'].needs_review

        changes = {'eeo_gender': None, 'clearance.held': 'secret', 'salary_depends': False, 'salary_expectation': 123456}
        client.post('/profile/intake', json={'edits': changes}).raise_for_status()
        before_confirm = client.get('/apply-deck/intake').json()
        assert before_confirm == result
        client.post('/profile/intake', json={'confirm': True}).raise_for_status()
        result = client.get('/apply-deck/intake').json()
        review = {r['id']: r['value'] for r in result['interview']}
        assert 'eeo_gender' not in review
        assert review['salary_expectation'] == '$123,456' and review['salary_depends'] == 'No'
        assert next(r['value'] for r in result['answers'] if r['id'] == 'rule:clearance_held') == 'Yes'
        client.post('/apply-deck/intake', json={'id': 'rule:travel_amount', 'value': '10%'}).raise_for_status()
        rows = client.get('/apply-deck/intake').json()['answers']
        assert next(r['value'] for r in rows if r['id'] == 'rule:travel_amount') == '10%'
