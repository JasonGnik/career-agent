from playwright.sync_api import sync_playwright

from career_agent.ats_schema import ApplicationForm, FormField
from career_agent.deck_answers import ApplyProfile
from career_agent.store import Store, now
from career_agent.workday_dom import SCAN
from career_agent.workday_fields import disability_answer, fill_step, observed, write_control
from career_agent.workday_offline import URL


def test_self_identify_matches_one_interview_choice_and_reads_signature(tmp_path):
    store = Store(tmp_path)
    with store.db() as db:
        db.execute("""INSERT INTO profile_facts VALUES ('example', 'candidate', 'application',
            'application.eeo.disability', '"Yes"', 'interview', 'fixture', 'Yes', 1, 'active', ?, ?)""",
                   (now(), now()))
    form = ApplicationForm(ats='workday', board='Careers', job_id='J42', title='Engineer',
                           apply_url=URL, source_url=URL, fields=[])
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
        # The default survey decline is not a candidate-supplied answer.
        rows, gaps, _, _ = fill_step(page, form, 'Self Identify', store, 'candidate',
                                     {'job': {'company': 'Example', 'title': 'Engineer', 'url': URL}},
                                     {'first_name': 'Example', 'last_name': 'Candidate'}, ApplyProfile(), [],
                                     tmp_path, False, originals=True, written={})
        assert not gaps
        status = next(row for row in rows if row['id'] == question.id)
        assert status['source'] == 'profile.interview.eeo.disability'
        assert status['value'] == question.options[0].label
        control = page.locator('[data-career-field="formField-name"]')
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


def test_interview_disclosure_requires_one_observed_choice():
    from career_agent.ats_schema import Option
    from career_agent.workday_fields import interview_disclosure

    field = FormField(id='q', name='formField-ethnicity', raw_type='prompt', type='single_select',
                      label='Please select your race', survey=True, required=True,
                      options=[Option(value='a', label='Asian (United States of America)'),
                               Option(value='b', label='I do not wish to answer.')])
    row = dict(key='application.eeo.ethnicity', value='Asian', source_kind='interview',
               confidence=1, status='active')
    assert interview_disclosure(field, [row]).value == 'a'
    assert not interview_disclosure(field, [row, row])
    assert not interview_disclosure(field, [dict(row, source_kind='resume')])
    assert not interview_disclosure(field, [dict(row, value='Other')])
    field.options.append(Option(value='c', label='Asian'))
    assert not interview_disclosure(field, [row])
