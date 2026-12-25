from playwright.sync_api import sync_playwright

from career_agent.ats_drafting import Draft
from career_agent.ats_filler import fill_fields, readback
from career_agent.ats_forms import normalize_form
from career_agent.ats_schema import parse_posting
from test_deck_sensitive_review import URL, prepare, store


def form(**policy):
    return normalize_form(parse_posting(URL), dict(
        id=1, title='Developer', language='en', company_name='Example Studio',
        demographic_questions=dict(questions=[dict(id=7, label='Survey', type='multi_value_single_select',
                                                     required=False, answer_options=[])]),
        data_compliance=[dict(type='gdpr', **policy)]))


def test_demographic_consent_is_separate_from_data_retention():
    assert len(form(demographic_data_consent_applies=False).fields) == 1
    assert len(form(demographic_data_consent_applies='true').fields) == 1
    assert len(form(requires_consent=True, demographic_data_consent_applies=True).fields) == 1


def test_review_and_verify_demographic_consent(store):
    schema = form(demographic_data_consent_applies=True, requires_consent=False,
                  requires_processing_consent=False, requires_retention_consent=False)
    survey, consent = schema.fields
    assert consent.name == 'gdpr_demographic_data_consent_given' and consent.required
    card = prepare(store, URL, survey, consent)
    answer = card['answers'][consent.id]
    assert answer['needs_review'] and answer['value'] == ['1']
    assert consent.id in card['review_question_ids']
    draft = Draft(answers=card['answers'], required_fields=1, answered_required=1, field_coverage=1)
    markup = (f'<form><input type="checkbox" id="{consent.control_id}" name="{consent.name}" '
              f'value="1" required><label for="{consent.control_id}">{consent.label}*</label></form>')
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.route('**/*', lambda route: route.fulfill(body=markup, content_type='text/html'))
        page.goto(URL)
        assert consent.id in fill_fields(page, schema, draft, {})['filled_fields']
        assert readback(page, schema)[-1]['raw_value'] == ['1']
        page.set_content(markup.replace('demographic data', 'all future'))
        assert fill_fields(page, schema, draft, {})['missing_required'] == [[consent.id]]
        assert not page.locator('input').is_checked()
        browser.close()


def test_hosted_survey_can_disable_the_separate_consent_control():
    from career_agent.deck_greenhouse import supplement

    schema = form(demographic_data_consent_applies=True, requires_consent=False,
                  requires_processing_consent=False, requires_retention_consent=False)
    markup = '<script>{"demographic_data_consent_applies":true,"single_purpose_consent":false}</script>'
    assert len(supplement(schema, markup).fields) == 1
    assert len(supplement(schema, markup.replace(':false', ':true')).fields) == 2
    checkbox = f'<input type="checkbox" id="{schema.fields[-1].control_id}">'
    assert len(supplement(schema, markup + f'<form id="application-form">{checkbox}</form>').fields) == 2
