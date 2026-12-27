from career_agent.answer_validation import _eligibility
from career_agent.deck_answers import ApplyProfile, draft_answers
from career_agent import workday_fields
from test_apply_deck import SCOPE, field, store, store_axon_card


def test_same_sponsorship_fact_across_native_workday_and_validation(store):
    country = 'United States'
    profile = dict(visa_sponsorship={country: False}, work_authorization={country: True},
                   _posting_country=country, _work_status='us_citizen')
    native = field('Will you now or in the future require visa sponsorship?', 'boolean')
    job, form = store_axon_card(store, [native])
    form = form.model_copy(update={'locations': [country], 'ats': 'greenhouse'})
    answers, _ = draft_answers(store, SCOPE, form, job, profile, {}, ApplyProfile())
    prompt = field('Will you now or in the future require sponsorship to legally work in the country where this role is located?',
                   'single_select', options=[dict(label=v, value=v) for v in ('Yes', 'No')])
    prompt = prompt.model_copy(update={'raw_type': 'prompt'})
    workday = workday_fields.workday_eligibility(prompt, profile)
    assert answers[native.id].value == workday.value == 'No'
    cited = {'application.visa_sponsorship.United States': False}
    label = native.label.lower().rstrip('?')
    assert _eligibility(label, 'No', cited, country)
    assert not _eligibility(label, 'Yes', cited, country)
    assert not _eligibility(label, 'No', cited, 'Canada')
    assert workday_fields.workday_eligibility(prompt, {**profile, 'visa_sponsorship': {country: True}}) is None
    with store.db() as db:
        assert db.execute('SELECT count(*) FROM charges').fetchone()[0] == 0
