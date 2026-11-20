"""Independent QA regressions for planner/tool integration; no live services."""
import pytest
from playwright.sync_api import sync_playwright
from career_agent.store import Store
from career_agent.journeys import _refresh_submission_states, SCOPE
from career_agent.application_tools import inspect_application
from career_agent.applying import OBSERVE, required_handoff


@pytest.mark.parametrize('status', ['submitted', 'interview', 'offer', 'accepted', 'rejected'])
def test_confirmed_receipt_remains_confirmed_after_tracker_advances(tmp_path,status):
    store=Store(tmp_path)
    store.put(SCOPE,'application','a',{'job_id':'job','status':status})
    store.put(SCOPE,'submission_attempt','a',{'status':'confirmed','run_id':'run'})
    row={'run_ids':[],'jobs':[{'job_id':'job','status':'needs_attention','submission_uncertain':True}]}
    _refresh_submission_states(store,row)
    assert row['jobs'][0]['status']=='completed'
    assert row['jobs'][0]['submission_uncertain'] is False


def test_signup_registration_requires_a_user_handoff():
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True);page=browser.new_page()
        page.set_content('<form><input type=email aria-label=Email><input type=password aria-label=Password><button>Sign up</button></form>')
        observed=inspect_application(page,OBSERVE)
        assert observed['account_required']
        assert required_handoff(observed)['blocker_code'] == 'account_required'
        browser.close()
