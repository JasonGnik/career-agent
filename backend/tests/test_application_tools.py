"""Regression fixtures model observed ATS failures without employer network calls."""
import pytest
from playwright.sync_api import sync_playwright
from career_agent.applying import OBSERVE, TOOL, element_at, assert_no_upload_error
from career_agent.application_tools import (
    inspect_application, post_action_result, model_tools, checked_tool_action,
    classify_report, state_signature, wait_for_upload_acceptance,
)


@pytest.fixture
def page():
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True)
        page=browser.new_page()
        yield page
        browser.close()


def test_paycom_apply_click_is_not_reported_as_progress(page):
    page.set_content('<h1>AI Implementation Associate</h1><button>Apply</button>')
    before=inspect_application(page,OBSERVE)
    page.get_by_text('Apply',exact=True).click()
    result=post_action_result(before,inspect_application(page,OBSERVE),'click')
    assert not result['ok'] and result['blocker_code']=='navigation_no_progress'
    assert result['retryable'] and result['next_action']=='observe_and_recover'


def test_adp_cookie_close_and_delayed_form_are_observable(page):
    page.set_content('''<div role="dialog">Cookies<button onclick="this.parentElement.remove();setTimeout(()=>document.body.insertAdjacentHTML('beforeend','<input aria-label=Email>'),100)">Close</button></div>''')
    before=inspect_application(page,OBSERVE)
    page.get_by_text('Close',exact=True).click()
    page.get_by_label('Email').wait_for()
    after=inspect_application(page,OBSERVE)
    assert post_action_result(before,after,'click')['progress']
    assert not after['dialog_active']


def test_rippling_sms_group_is_required_and_post_validation_is_visible(page):
    page.set_content('''<div data-testid="field" id="sms" aria-required="true">
    <div id="sms-label">Receive text updates? *</div>
    <input id="yes" type="radio" name="sms"><label for="yes">Yes - I consent</label>
    <input id="no" type="radio" name="sms"><label for="no">No - I do not consent</label>
    <div role="alert">This field is required</div></div>''')
    observed=inspect_application(page,OBSERVE)
    assert len(observed['missing_required'])==1
    assert observed['missing_required'][0]['label']=='Receive text updates? *'
    assert observed['controls'][0]['option_label']=='Yes - I consent'
    assert observed['controls'][1]['option_label']=='No - I do not consent'
    result=post_action_result(observed,observed,'click')
    assert result['blocker_code']=='validation_error'
    assert result['validation_errors']==['This field is required']


def test_ashby_upload_filename_is_not_completion_while_pending(page):
    page.set_content('''<div role="group" data-state="pending"><input type="file" aria-label="Resume">resume.pdf</div>''')
    observed=inspect_application(page,OBSERVE)
    assert observed['pending_uploads']==1
    locator=element_at(page,observed['controls'][0]['index'])
    page.evaluate("setTimeout(()=>document.querySelector('[data-state]').setAttribute('data-state','complete'),150)")
    wait_for_upload_acceptance(page,locator,'resume.pdf',timeout=2000)
    assert not inspect_application(page,OBSERVE)['pending_uploads']


def test_brainverse_challenge_and_upload_failure_are_handoffs(page):
    page.set_content('''<div role="group" data-state="failed"><input type="file" aria-label="Resume">The upload didn't finish</div><p>Please complete the check above and try again.</p>''')
    observed=inspect_application(page,OBSERVE)
    assert observed['human_verification']
    assert post_action_result(observed,observed,'upload_resume')['blocker_code']=='human_verification'
    with pytest.raises(ValueError):assert_no_upload_error(page)


def test_semantic_tool_contracts_cannot_escape_their_action_scope():
    tools=model_tools(TOOL)
    names={t['name'] for t in tools}
    assert {'fill_fields','resolve_answers','attach_materials','advance_step','report_blocker'}<=names
    assert 'submit_application' not in names
    with pytest.raises(ValueError):checked_tool_action({'name':'attach_materials','input':{'action':'submit_application'}})
    assert checked_tool_action({'name':'advance_step','input':{'action':'click'}})['action']=='click'


def test_form_signature_ignores_index_churn_not_answer_changes():
    before={'url':'https://jobs.example/job','controls':[{'index':1,'label':'Email','filled':False}]}
    assert state_signature(before)==state_signature({**before,'controls':[{**before['controls'][0],'index':7}]})
    assert state_signature(before)!=state_signature({**before,'controls':[{**before['controls'][0],'filled':True}]})


def test_submission_uncertainty_always_wins_over_validation_recovery():
    result=classify_report({'submission_attempted':True,'blocker_code':'validation_error','status':'submission_uncertain'})
    assert result=={'blocker_code':'submission_uncertain','planner_action':'reconcile_only'}
    assert classify_report({'status':'blocked','answer_assessments':[{'status':'ask_user'}]})['planner_action']=='continue_other_jobs'


def test_sms_decline_is_policy_not_invented_personal_fact():
    from career_agent.application_tools import optional_updates_answers
    controls=[{'type':'radio','label':'Receive text message updates?','option_label':'No - I do not consent'},
              {'type':'radio','label':'Do you require sponsorship?','option_label':'No'},
              {'type':'radio','label':'SMS administration experience?','option_label':'No'}]
    assert optional_updates_answers({'controls':controls})=={'Receive text message updates?':'No - I do not consent'}


def test_account_verification_is_not_an_application_submission_attempt():
    result=classify_report({'status':'verification_required','blocker_code':'account_verification','submission_attempted':False})
    assert result=={'blocker_code':'account_verification','planner_action':'continue_other_jobs'}


def test_model_cannot_call_unoffered_or_legacy_capability():
    tools=[t for t in model_tools(TOOL) if t['name']=='attach_materials']
    with pytest.raises(ValueError,match='not offered'):
        checked_tool_action({'name':'advance_step','input':{'action':'click'}},tools)
    with pytest.raises(ValueError,match='does not match'):
        checked_tool_action({'name':'browser_action','input':{'action':'click'}},tools)


def test_profile_fill_and_select_verify_actual_persisted_value(page):
    from career_agent.application_tools import fill_verified_field,select_verified_option
    page.set_content('''<input id="email" oninput="this.value=''">
      <select id="country" onchange="this.value='CA'"><option value="CA">Canada +1</option><option value="US">United States +1</option></select>''')
    with pytest.raises(ValueError,match='did not persist'):fill_verified_field(page.locator('#email'),'user@example.com')
    with pytest.raises(ValueError,match='did not persist'):select_verified_option(page.locator('#country'),'US')


def test_signup_account_form_is_not_hidden_as_newsletter(page):
    page.set_content('''<form><input type="email" aria-label="Account email"><input type="password" aria-label="Password"><button>Sign up</button></form>
    <form><input type="email" aria-label="Newsletter email"><button>Subscribe</button></form>''')
    observed=inspect_application(page,OBSERVE)
    assert observed['account_required']
    assert [c['label'] for c in observed['controls']]==['Account email','Password','Sign up']


def test_linkedin_description_reaches_judgment_context():
    from career_agent.application_tools import application_job_context
    job={'title':'AI implementation','description':'Remote within US. Requires two years of implementation.','salary_min':70000}
    context=application_job_context(job)
    assert context['posting_text']==job['description']
    assert context['salary_min']==70000
    assert application_job_context({**job,'posting_text':'  '})['posting_text']==job['description']
    assert application_job_context({**job,'posting_text':'Verified employer posting'})['posting_text']=='Verified employer posting'
