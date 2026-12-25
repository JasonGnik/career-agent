from playwright.sync_api import sync_playwright

from career_agent.ats_schema import FormField
from career_agent.workday_dom import SCAN
from career_agent.workday_fields import disability_answer, observed, self_identify_metadata, write_control


def test_self_identify_matches_one_interview_choice_and_reads_signature():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.set_content("""
            <div data-automation-id="applyFlowSelfIdentifyPage">
              <div data-automation-id="formField-name">
                <label>Name<input required onkeydown="this.dataset.typed=1"
                  onblur="if(!this.dataset.typed) this.value='';
                    window.saving=true; setTimeout(() => window.saving=false, 500)"></label>
              </div>
              <div data-automation-id="formField-disabilityStatus" aria-required="true"
                   onchange="if (window.saving) event.target.checked=false">
                <label><input type="checkbox">Yes, I have a disability, or have had one in the past</label>
                <label><input type="checkbox">No, I do not have a disability and have not had one in the past</label>
                <label><input type="checkbox">I do not want to answer</label>
              </div>
              <label><input type="checkbox">Other consent</label>
            </div>""")
        name, question, other = [FormField(**row, section='Self Identify', survey=True) for row in page.evaluate(SCAN)]
        assert other.type == 'boolean'
        assert question.type == 'single_select' and question.required
        assert question.label == 'Disability status'
        signature = self_identify_metadata(name, {'first_name': 'Example', 'last_name': 'Candidate'})
        control = page.locator('[data-career-field="formField-name"]')
        write_control(control, name, signature, {}, {}, originals=False)
        assert observed(control, name) == 'Example Candidate'

        choices = page.locator('[data-career-field="formField-disabilityStatus"]')
        fact = dict(key='application.eeo.disability', source_kind='interview', confidence=1, status='active')
        for index, value in enumerate(('Yes', 'No', 'Decline to answer')):
            answer = disability_answer(question, [dict(fact, value=value)])
            assert answer.value == str(index)
            write_control(choices, question, answer, {}, {}, originals=False)
            assert observed(choices, question) == answer.value
            choices.nth(index).uncheck()
        choices.nth(0).check()
        choices.nth(1).check()
        assert observed(choices, question) is None
        for rows in ([], [dict(fact, value='Unknown')], [dict(fact, value='No', source_kind='resume')],
                     [dict(fact, value='No'), dict(fact, value='Yes')]):
            unresolved = disability_answer(question, rows)
            assert unresolved.value is None and unresolved.needs_review
        browser.close()
