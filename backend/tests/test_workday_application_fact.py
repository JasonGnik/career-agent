from career_agent.ats_drafting import Answer
from career_agent.ats_schema import FormField, Option
from career_agent.deck_answers import ApplyProfile
from career_agent.workday_fields import field_answer


def draft(label, profile, *, text=False, description='', birth=''):
    field = FormField(id='field', name='formField-example', label=label, required=True,
                      type='textarea' if text else 'single_select', raw_type='textarea' if text else 'prompt',
                      description=description, section='Application Questions 1',
                      options=[] if text else [Option(label=s, value=str(i)) for i, s in enumerate(('No', 'Yes'))])
    return field_answer(field, Answer(), field.section, profile, ApplyProfile(date_of_birth=birth), []).value


def test_underage_work_permit_alternative_requires_confirmed_adulthood():
    q = 'Are you at least 18 years of age; or if under age 18, can you provide work permits?'
    adult = {'answer_preferences': {'over_18': True}}
    assert draft(q, adult) == '1'
    assert draft(q, {}) is None
    assert draft(q, adult, birth='2020-01-01') is None
    assert draft(q.replace('18', '21'), adult) is None


def test_us_state_requires_profile_residence():
    q = 'Which US state do you live in? Please answer "N/A" if not applicable.'
    assert draft(q, dict(country='United States', state='OR'), text=True) == 'Oregon'
    assert draft(q, dict(country='Canada', state='ON'), text=True) is None
    assert draft(q, dict(country='United States'), text=True) is None


def test_visa_extensions_are_covered_only_for_confirmed_unrestricted_citizen():
    q = ('Will you now or in the future require sponsorship to obtain a US Work authorization for employment '
         'with Example? This includes student visas and visa extensions.')
    facts = dict(_posting_country='United States', _work_status='us_citizen',
                 visa_sponsorship={'United States': False}, work_authorization={'United States': True})
    assert draft(q, facts) == '0'
    for k in facts:
        assert draft(q, {key: v for key, v in facts.items() if key != k}) is None
    assert draft(q, facts, description='Also confirm your license.') is None
