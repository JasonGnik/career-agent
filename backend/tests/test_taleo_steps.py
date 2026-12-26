"""Cook County wizard fixtures with all browser traffic fulfilled in memory."""
from pathlib import Path
import runpy
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest
from playwright.sync_api import sync_playwright

from career_agent import account_gate, taleo_steps as steps
from career_agent.ats_drafting import Answer, Draft
from career_agent.ats_schema import coverage


HOST = 'cookcountyil.taleo.net'
ORIGIN = 'https://' + HOST
FLOW = ORIGIN + '/careersection/careersection/candidateacquisition/flow.jsf'
JOB = ORIGIN + '/careersection/200/jobdetail.ftl?job=00000001'
HARNESS = runpy.run_path(str(Path(__file__).resolve().parents[2] / 'evals/readiness/gate_taleo.py'))
COMMAND = dict(jsfCmdId=steps.NEXT, action='', vmAction='', jsfCmdParams='', akAlertCmd='')
PERSONAL = {'x_personal_info_FirstName': 'A', 'x_personal_info_EmailAddress': 'a@example.invalid'}
EXTRA = {'x_basicprofile_UDFBasicProfile_PreviousCookCountyEmployee': 'n'}
QUALIFICATION = {'t-preq-test:questionNo': '1', 't-preq-test-qr': '2'}


def allowed(body):
    req = SimpleNamespace(url=FLOW, method='POST', headers={'content-type': 'application/x-www-form-urlencoded'},
                          frame=SimpleNamespace(parent_frame=None, url=FLOW), is_navigation_request=lambda: True,
                          post_data=urlencode(body, doseq=True))
    return HARNESS['write'](req, JOB)


@pytest.mark.parametrize('fields', [PERSONAL, EXTRA, QUALIFICATION])
def test_guard_requires_an_exact_nonfinal_command_and_expected_step(fields):
    assert allowed(COMMAND | fields)
    for change in [dict(action='submit'), dict(vmAction='finalize'), dict(jsfCmdParams='apply'),
                   dict(akAlertCmd='submit'), dict(jsfCmdId=[steps.NEXT, 'submit']),
                   dict(jsfCmdId='et-ef-content-ftf-submitCmd'), dict(sendMeJobs='1'), dict(submit='yes')]:
        assert not allowed(COMMAND | fields | change)
    assert not allowed(fields)
    assert not allowed(COMMAND)
    assert not allowed(COMMAND | {'t-preq-test:questionNo': '1'})


@pytest.fixture(scope='module')
def browser():
    with sync_playwright() as pw, pw.chromium.launch(headless=True) as browser:
        yield browser


def html(title, number, content, button='Save and Continue'):
    return f"""<title>{title}</title>
      <span class=flowstatus>Step {number} out of 11</span>
      <form id=et-ef>
      {content}
      <input type=button id="{steps.NEXT}" value="{button}"
       onclick="cmdSubmit('et-ef','{steps.NEXT}',null,null,true)">
      </form>
      <script>window.clicks=0; function cmdSubmit(){{window.clicks++}}</script>"""


def radio(name, prompt, options):
    controls = ''.join(f'<input type=radio name="{name}" id="{name}{i}" value="{i}">'
                       f'<label for="{name}{i}"> {o}</label>' for i, o in enumerate(options))
    return f'<fieldset><legend>{prompt}</legend>{controls}</fieldset>'


def select(name, prompt, options):
    return (f'<label for="{name}">{prompt}</label><select name="{name}" id="{name}">' +
            ''.join(f'<option value="{i}">{o}</option>' for i, o in enumerate(options)) + '</select>')


def personal():
    text = ''.join(f'<label for="x_personal_info_{s}">{s} . Required</label>'
                   f'<input id="x_personal_info_{s}" name="x_personal_info_{s}">' for s in
                   ['FirstName', 'LastName', 'Address', 'City', 'ZipCode', 'MobilePhone', 'EmailAddress'])
    return (text + '<input type=checkbox id=sendMeJobs name=sendMeJobs>'
            + radio('x_mbPrefix', 'Prefix', ['Not Specified', 'Ms.', 'Miss', 'Mr.', 'Dr.'])
            + select('x_ResidenceLocation-0', 'Country', ['Not Specified', 'United States'])
            + select('x_ResidenceLocation-1', 'State/Province', ['Not Specified', 'Illinois'])
            + select('x_ResidenceLocation-2', 'Region', ['Not Specified', 'Chicago'])
            + select('x_PreferredPhone', 'Primary Contact Number', ['Home Phone', 'Cellular Phone'])
            + select('x-recruitmentSourceType', 'Source Type', ['Referral', 'Job Posting Websites'])
            + select('x-recruitmentSourceDP', 'Source', ['Other', 'Internet Job Board']))


class Fixture:
    def __init__(self, browser, body):
        self.page = browser.new_page(service_workers='block')
        self.page.route('**/*', lambda route: route.fulfill(body=body, content_type='text/html'))
        self.page.goto(FLOW)
        self.posting = SimpleNamespace(host=HOST)
        self.profile = dict(first_name='A', last_name='B', city='Chicago', state='IL', postal_code='60601',
                            street_address='123 Example', country='United States', phone='+1 (312) 555-0100',
                            email='a@example.invalid')
        self.disclosures = {'gender': 'Male'}
        self.evidence = {}
        self.answers = {}
        self.rows = []
        self.fields = []

    def stop(self, message):
        raise account_gate.Handoff(message)

    def challenge(self):
        pass

    def draft(self, fields, title, *, prepare):
        self.fields = fields
        values = {f.id: self.answers.get(f.id, Answer()).model_dump() for f in fields}
        prepare(values)
        self.values = values
        if any(f.required and not values[f.id]['value'] for f in fields):
            self.stop('Needs review')
        return Draft(answers=values, **coverage(fields, set(values)))

    def report(self, fields, draft, rows):
        self.rows = rows
        assert all(r['status'] == 'filled' for r in rows)


def test_personal_does_not_opt_in_to_job_alerts(browser):
    flow = Fixture(browser, html(steps.PERSONAL, 2, personal()))
    steps._fill(flow, steps.PERSONAL)
    assert len(flow.rows) == 14
    assert not flow.page.locator('#sendMeJobs').is_checked()
    assert flow.values['x_mbPrefix']['value'] == 'Mr.'
    assert flow.values['x_mbPrefix']['needs_review']
    assert flow.values['x_ResidenceLocation-1']['value'] == 'Illinois'
    assert flow.values['x_personal_info_MobilePhone']['value'] == '3125550100'
    assert flow.values['x-recruitmentSourceDP']['needs_review']
    flow.page.close()


def test_missing_title_returns_for_review_and_never_guesses_or_subscribes(browser):
    flow = Fixture(browser, html(steps.PERSONAL, 2, personal()))
    flow.disclosures = {}
    with pytest.raises(account_gate.Handoff, match='Needs review'):
        steps.run_steps(flow)
    assert not flow.values['x_mbPrefix']['value']
    assert not flow.page.locator(':checked[type=radio]').count()
    assert not flow.page.evaluate('window.clicks')
    flow.page.locator('#sendMeJobs').check()
    with pytest.raises(account_gate.Handoff, match='job alert'):
        steps.run_steps(flow)
    flow.page.close()


def test_exact_label_not_option_position_for_prior_employment(browser):
    field = select('prior', 'Have you ever been employed by Cook County? . Required', ['Not Specified', 'Yes', 'No'])
    flow = Fixture(browser, html(steps.ADDITIONAL, 3, field))
    flow.answers['prior'] = Answer(value='No', source='review draft')
    steps._fill(flow, steps.ADDITIONAL)
    assert flow.rows[0]['value'] == 'No'
    flow.page.close()


def test_unmatched_experience_draft_stays_flagged_on_taleo(browser):
    field = radio('skill', '1. Are you familiar with textile processing? . Required', ['YES', 'NO'])
    flow = Fixture(browser, html(steps.QUALIFICATIONS, 4, field))
    flow.evidence = {'interview': {'degree.held': 'bachelor'}}
    flow.answers['skill'] = Answer(value='NO', source='review draft')
    with pytest.raises(account_gate.Handoff, match='Needs review'):
        steps._fill(flow, steps.QUALIFICATIONS)
    flow.profile['answer_preferences'] = {'draft_unverified': True}
    steps._fill(flow, steps.QUALIFICATIONS)
    assert flow.rows[0]['value'] == 'NO' and flow.values['skill']['needs_review']
    assert not flow.page.evaluate('window.clicks')
    flow.page.close()


def test_resumed_qualifications_surface_the_complete_unanswered_list(browser):
    prompt = 'Do you have a current license to practice in this state?'
    options = ['Full license', 'Restricted license', 'Expired license', 'Pending', 'No']
    field = radio('license', '1. ' + prompt + ' . Required', options)
    content = '<span class=flowstatus>Page 1 out of 2</span>' + field
    flow = Fixture(browser, html(steps.QUALIFICATIONS, 4, content))
    for source in ['model draft', 'review draft', 'eligibility proposal', 'choice proposal']:
        flow.answers['license'] = Answer(value='Full license', source=source)
        with pytest.raises(account_gate.Handoff, match='Needs review'):
            steps.run_steps(flow)
        assert flow.fields[0].label == prompt
        assert [o.label for o in flow.fields[0].options] == options
        assert flow.values['license']['needs_review']
        assert not flow.values['license']['value']
        assert flow.page.locator(':checked').count() == 0
        assert not flow.page.evaluate('window.clicks')
    flow.answers['license'] = Answer(value='No', source='job_answer')
    steps._fill(flow, steps.QUALIFICATIONS)
    assert flow.rows[0]['value'] == 'No'
    flow.page.close()


@pytest.mark.parametrize('title,number', [('Review and Submit', 11), (steps.QUALIFICATIONS, 11), (steps.QUALIFICATIONS, 4)])
def test_no_submit_even_with_reused_control_id(browser, title, number):
    flow = Fixture(browser, html(title, number, radio('prior', 'Current employee? . Required', ['Yes', 'No']), 'Submit'))
    flow.answers['prior'] = Answer(value='No', source='job_answer')
    with pytest.raises(account_gate.Handoff):
        steps.run_steps(flow)
    assert not flow.page.evaluate('window.clicks')
    flow.page.close()


@pytest.mark.parametrize('needs,expected', [(True, 'YES'), (False, 'NO'), (None, None)])
def test_us_visa_and_current_staff_bind_to_exact_questions(browser, needs, expected):
    questions = [
        'Will you now or in the future require sponsorship for employment visa status (e.g., H-1B visa status)?',
        'Are you currently working as an agency staff contractor, contingent worker, intern or extern at Cook County Health?',
        'Are you a current member of AFSCME 1111?',
    ]
    content = ''.join(radio(f'q{i}', f'{i+1}. {question} . Required', ['YES', 'NO'])
                      for i, question in enumerate(questions))
    flow = Fixture(browser, html(steps.QUALIFICATIONS, 4, content))
    flow.profile.update(visa_sponsorship={'United States': needs}, answer_preferences={'draft_unverified': True})
    with pytest.raises(account_gate.Handoff, match='Needs review'):
        steps.run_steps(flow)
    assert flow.values['q0']['value'] == expected
    assert flow.values['q1']['value'] == 'NO'
    assert flow.values['q1']['needs_review']
    assert not flow.values['q2']['value']
    assert not flow.page.evaluate('window.clicks')
    flow.page.close()


def test_mass_no_filling_or_clicking_mandatory_electronic_signature(browser):
    from career_agent import gate_taleo
    controls = '<input id=x_esignature_FullName required><button type=submit>Submit</button>'
    flow = Fixture(browser, html('Electronic Signature', 8, controls))
    flow.posting.host = gate_taleo.MASS
    flow.page.goto(FLOW.replace(HOST, gate_taleo.MASS))
    with pytest.raises(account_gate.Handoff, match='signature.*background investigation'):
        steps.run_steps(flow)
    assert not flow.page.locator('#x_esignature_FullName').input_value()
    assert not flow.page.evaluate('window.clicks')
    flow.page.close()


def test_profile_role_matches_by_start_month_not_row_order(browser, monkeypatch):
    from career_agent import apply_deck
    prefix = 'f-frm-dv_cs_experience_'
    fields = (f'<input id={prefix}Employer value="Example">'
              f'<input id={prefix}JobFunction value="Analyst">'
              f'<input type=checkbox id=f-frm:dv_cs_experience_CurrentEmployer>'
              + select(prefix + 'BeginDate.month', 'Month', ['Sep', 'Jan'])
              + select(prefix + 'BeginDate.year', 'Year', ['2022', '2020']))
    flow = Fixture(browser, html('Employment History', 6, fields))
    flow.store, flow.scope = None, None
    rows = [dict(key=f'experience.{n}.{key}', value=value)
            for n, start in [('one', 'Jan. 2020'), ('two', 'Sep. 2022')]
            for key, value in dict(start=start, company='Example', title='Analyst', end='Present',
                                   **{'bullet.0':n}).items()]
    monkeypatch.setattr(apply_deck, 'review_profile', lambda *args: (None, None, {'rule_rows':rows}))
    actual = steps._employment(flow)
    assert actual[prefix + 'Responsibility'][0] == 'two'
    assert flow.page.locator('input[type=checkbox]').is_checked()
    rows[0]['value'] = 'Sep. 2022'
    with pytest.raises(account_gate.Handoff, match='employer and start date'):
        steps._employment(flow)
    flow.page.close()
