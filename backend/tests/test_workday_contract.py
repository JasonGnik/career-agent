from career_agent.ats_drafting import Answer
from career_agent.ats_schema import FormField
from career_agent.deck_answers import ApplyProfile
from career_agent.workday_fields import workday_contract_draft

TERM = 'Are you open to a short-term contract role? If yes, what duration of contract are you comfortable with?'
PAY = 'What is your desired gross (before tax) annual salary or hourly/monthly rate, as applicable in your country?'


def proposal(label, title, *, review=True):
    field = FormField(id='question', name='question', raw_type='textarea', type='textarea', required=True,
                      section='Application Questions 2', label=label)
    job = dict(title=title, location='United States', description='')
    profile = dict(answer_preferences=dict(draft_unverified=review, accept_compensation=True))
    return workday_contract_draft(field, job, profile, ApplyProfile())


def test_term_is_taken_from_a_unique_advertised_contract_length():
    draft = proposal(TERM, 'Coordinator (6 month contract)')
    assert draft.needs_review and '6-month' in draft.value
    assert not proposal(TERM, 'Coordinator')
    assert not proposal(TERM, '6-month contract or 12-month contract')
    assert not proposal(TERM, '6-month contract', review=False)


def test_mixed_rate_prompt_gets_a_labeled_annual_proposal():
    draft = proposal(PAY, 'Coordinator')
    assert draft.needs_review and draft.value.startswith('USD ') and draft.value.endswith('gross per year')
    assert not proposal(PAY.replace('annual salary or ', ''), 'Coordinator')
    assert not proposal(PAY, 'Coordinator', review=False)

def test_empty_optional_skill_search_stays_closed():
    from playwright.sync_api import sync_playwright
    from career_agent.workday_fields import choose_prompt

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.set_content('<div><input onclick="document.title=\'opened\'"></div>')
        field = FormField(id='skills', name='formField-skills', label='Type to Add Skills', required=False,
                          raw_type='prompt', type='single_select', section='My Experience')
        answer = choose_prompt(page, page.locator('div'), field, lambda _: Answer())
        assert not answer.value and not page.title()
        browser.close()
