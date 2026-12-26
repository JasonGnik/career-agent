import pytest
from playwright.sync_api import sync_playwright

from career_agent.apply_deck import deck, decide
from career_agent.ats_drafting import Answer
from career_agent.ats_schema import ApplicationForm
from career_agent.deck_answers import ApplyProfile
from career_agent.store import Store
from career_agent.workday_fields import fill_step
from career_agent.workday_offline import URL
from test_apply_deck import SCOPE, field, store, store_axon_card


def test_bulk_approval_cannot_accept_personal_choices(store):
    fields = [field('I certify my application is true and complete.', 'boolean'),
              field('I agree.', 'boolean', description='I authorize a background check.'),
              field('Fraud / identity verification', 'single_select', options=[
                  dict(value='yes', label='I consent to a biometric check.'), dict(value='no', label='No')])]
    store_axon_card(store, fields)
    card, = deck(store, SCOPE)['cards']
    assert card['status'] == 'needs_you'
    assert set(card['personal_choice_ids']) == {f.id for f in fields}
    approval = dict(action='accept', version=1, reviewed_snapshot=card['review_snapshot'],
                    reviewed_answers={k: card['answers'][k]['value'] for k in card['review_question_ids']})
    for edits in ({}, {fields[0].id: 'Yes', fields[1].id: 'Yes'}):
        with pytest.raises(ValueError, match='Choose'):
            decide(store, SCOPE, 1, **approval, edits=edits, anyway=True)
        assert not store.claim()
    saved = decide(store, SCOPE, 1, action='save', version=1, edits={fields[0].id: 'Yes'})
    next_card, = deck(store, SCOPE)['cards']
    assert fields[0].id not in next_card['personal_choice_ids']
    approved = decide(store, SCOPE, 1, action='accept', version=saved['version'],
                      edits={fields[1].id: 'No', fields[2].id: 'no'})
    assert [approved['answers'][f.id]['value'] for f in fields] == ['Yes', 'No', 'no']
    assert not store.all(SCOPE, 'apply_answer')


def test_optional_background_screening_is_never_assumed(store):
    question = field('I authorize background screening.', 'boolean', required=False)
    store_axon_card(store, [question])
    row = store.get(SCOPE, 'apply_card', 'finder-1')
    row['answers'][question.id] = Answer(source='standing rule', value='Yes').model_dump()
    store.put(SCOPE, 'apply_card', 'finder-1', row)
    result = decide(store, SCOPE, 1, action='accept', version=1)
    assert result['answers'][question.id]['value'] is None


def test_workday_stops_at_new_certification(tmp_path):
    form = ApplicationForm(ats='workday', board='Careers', job_id='Example', title='Engineer',
                           apply_url=URL, source_url=URL, fields=[])
    card = {'job': {'company': 'Example', 'title': 'Engineer', 'url': URL}}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.set_content('<div data-automation-id="formField-certify"><label for="cert">'
                         'I certify that my application is true and complete.*</label>'
                         '<input id="cert" type="checkbox" required data-automation-id="certify"></div>')
        _, gaps, _, _ = fill_step(page, form, 'Application Questions', Store(tmp_path), 'test', card,
                                  {}, ApplyProfile(), [], tmp_path, False, originals=True, written={})
        assert [f.id for f in gaps] == ['certify']
        assert not page.locator('#cert').is_checked()
        browser.close()
