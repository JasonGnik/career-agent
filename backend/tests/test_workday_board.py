import pytest
from playwright.sync_api import sync_playwright

from career_agent.ats_drafting import Answer
from career_agent.ats_schema import FormField
from career_agent.deck_answers import ApplyProfile
from career_agent.workday_fields import choose_prompt, field_answer


def test_source_drafts_leaf_then_replays_only_that_board():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        for saved, choice in [(None, 'Monster'), ('Monster', 'Monster'), ('Monster', 'Indeed'),
                              (None, 'Security Clearance')]:
            page.set_content(f"""
                <button id="source" onclick="menu.hidden=false">Select One</button>
                <div id="menu" hidden>
                    <button role="option" onclick="document.title='bad'">Job Sites</button>
                    <button role="option" onclick="this.hidden=true;boards.hidden=false">Job Boards</button>
                    <div id="boards" hidden>
                        <button role="option" onclick="document.title='bad'">Other</button>
                        <button role="option" onclick="document.title=this.textContent">{choice}</button>
                    </div>
                </div>
            """)
            field = FormField(id='source', name='formField-source', label='How did you hear about us?',
                              type='single_select', raw_type='prompt', required=True)
            answer = choose_prompt(page, page.locator('#source'), field, lambda _: Answer(
                value=saved, needs_review=not saved, source='job_answer' if saved else ''), draft_board=True)
            assert page.title() == (saved if saved == choice else '')
            if choice == 'Monster':
                assert answer.value == choice and answer.needs_review == (not saved)
                assert [o.label for o in field.options] == ['Other', choice]
            else:
                assert not answer.value
        browser.close()


@pytest.mark.parametrize('details', [
    "manager's name and if applicable what property/project you worked at.",
    "manager’s name, your former work email address, and if applicable what property you worked at.",
])
def test_previous_worker_with_conditional_manager_instructions(details):
    field = FormField(id='prior', name='formField-candidateIsPreviousWorker', raw_type='radio',
                      type='single_select', required=True, options=[dict(label=s, value=s) for s in ('Yes', 'No')],
                      label="Have you previously worked for our organization? If so, please provide your last " + details)
    profile = dict(_employer='Example', answer_preferences=dict(draft_unverified=True))
    for companies, expected in [([], None), (['Other'], 'No'), (['Example'], 'Yes')]:
        cfg = ApplyProfile(previous_employers=companies, use_example_answers=False)
        answer = field_answer(field, Answer(), 'My Information', profile, cfg, [])
        assert answer.value == expected
        if expected:
            assert answer.needs_review and answer.evidence


def test_sponsored_listing_is_only_exempt_in_a_source_menu():
    from career_agent.application_judgment import eligibility_question

    field = FormField(id='source', name='formField-source', label='How did you hear about us?',
                      type='single_select', raw_type='prompt', required=True,
                      options=[dict(value='1', label='Indeed Sponsored Job')])
    assert not eligibility_question(field)
    assert eligibility_question(field.model_copy(update={'name': 'other'}))
    assert eligibility_question(field.model_copy(update={'label': 'Will you require sponsorship?'}))
    assert eligibility_question(field.model_copy(update={'description': 'Security clearance'}))
    field.options[0].label = 'Visa sponsorship'
    assert eligibility_question(field)


def test_flat_board_is_only_proposed_for_a_known_source_list():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        for extra, expected in [('ACCA (Association of Chartered Certified Accountants)', 'Built In'),
                                ('Security clearance', None), ('Built In', None)]:
            page.set_content(f"""
                <button id="source" onclick="menu.hidden=false">Select One</button>
                <div id="menu" hidden>
                    <button role="option">{extra}</button>
                    <button role="option" onclick="document.title='clicked'">Built In</button>
                </div>
            """)
            field = FormField(id='source', name='formField-source', label='How did you hear about us?',
                              type='single_select', raw_type='prompt', required=True)
            answer = choose_prompt(page, page.locator('#source'), field, lambda _: Answer(), draft_board=True)
            assert answer.value == expected and not page.title()
            if expected:
                assert answer.needs_review
        browser.close()
