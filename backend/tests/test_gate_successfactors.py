from pathlib import Path
from runpy import run_path
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest

from career_agent import gate_successfactors as sap
from career_agent.generic_application import parse_deck_posting

GUARD = run_path(str(Path(__file__).parents[2] / 'evals' / 'readiness' / 'gate_successfactors.py'))
POSTING = parse_deck_posting('https://jobs.cargill.com/job/Engineer/1234567890/')
HOST = 'https://career2.successfactors.eu'
ENTRY = HOST + '/career?company=cargill&career_job_req_id=1290&career_ns=job_application&login_ns=register'


def signup(**changes):
    data = dict(career_company='cargill', company='cargill', career_job_req_id='1290',
                career_ns=['job_application', 'job_application'], login_ns='register', fbclc_createAccountButton='',
                fbclc_pwd='test', fbclc_pwdConf='test', fbclc_userName='candidate@example.test',
                fbclc_emailConf='candidate@example.test')
    data.update(changes)
    return SimpleNamespace(method='POST', frame=SimpleNamespace(url=ENTRY, parent_frame=None),
                           url=HOST + '/career?_s.crb=test', post_data=urlencode(data, doseq=True),
                           is_navigation_request=lambda: True, headers={'content-type': 'application/x-www-form-urlencoded'})


def check_both(request, expected):
    assert sap.allowed_write(request, POSTING) == expected
    assert GUARD['write'](request, POSTING.apply_url) == expected


def test_only_account_creation_is_allowed_on_the_shared_career_endpoint():
    check_both(signup(), True)
    for changes in (dict(submit='Apply'), dict(action='submit'), dict(career_job_req_id='19'),
                    dict(career_ns='job_application'), dict(login_ns=''), dict(fbclc_emailEnabled='true'),
                    dict(login_ns=['register', 'submit']), dict(company='other'), dict(jobAlertController_jobAlertName='x')):
        check_both(signup(**changes), False)
    req = signup()
    req.url += '&action=submit'
    check_both(req, False)
    req.url = req.url.replace('successfactors.eu', 'successfactors.eu.example.test')
    check_both(req, False)


def test_read_only_password_policy_cannot_batch_application_writes():
    req = signup()
    req.url = HOST + '/xi/ajax/remoting/call/plaincall/pwdPolicyControllerProxy.getPasswordPolicy.dwr'
    req.headers['content-type'] = 'text/plain'
    req.post_data = 'callCount=1\nc0-scriptName=pwdPolicyControllerProxy\nc0-methodName=getPasswordPolicy'
    check_both(req, True)
    req.post_data += '\nc1-methodName=submit'
    check_both(req, False)


def test_login_cannot_carry_registration_or_application_fields():
    req = signup()
    req.frame.url = ENTRY.split('&login_ns=')[0]
    req.post_data = urlencode({
        'company': 'cargill', 'career_company': 'cargill', 'career_job_req_id': '1290',
        'career_ns': ['job_application'] * 2, 'login_ns': '', 'loginFlowRequired': 'true',
        'career_os': '', 'username': 'candidate@example.test', 'password': 'test',
    }, doseq=True)
    check_both(req, True)
    original = req.post_data
    for field in ('login_ns=register', 'action=apply', 'career_ns=submit', 'fbclc_userName=candidate'):
        req.post_data = original + '&' + field
        check_both(req, False)
    req.post_data = original
    req.frame.parent_frame = object()
    check_both(req, False)


def test_displayed_requisition_must_match_the_sso_metadata_and_public_posting():
    class PublicPosting:
        url = POSTING.apply_url
        code = """jobID: 1234567890, "ssoCompanyId": "cargill", "ssoUrl": "https://career2.successfactors.eu",
                  "internalId": "1290-en_US" """

        def locator(self, selector):
            if selector == 'body':
                return SimpleNamespace(inner_text=lambda: 'Requisition ID: 1290')
            return SimpleNamespace(all_text_contents=lambda: [self.code])

    page = PublicPosting()
    job = sap.requisition(page, POSTING)
    assert job.matches(job.url)
    assert job.matches(ENTRY, registration=True)
    for token in ('1234567890', 'cargill', 'successfactors.eu', '1290'):
        page.code = PublicPosting.code.replace(token, 'other')
        with pytest.raises(ValueError, match='match'):
            sap.requisition(page, POSTING)
    for url in (ENTRY + '&career_job_req_id=111', ENTRY.replace('cargill', 'other'),
                ENTRY.replace('successfactors.eu', 'example.test'), ENTRY.replace('https:', 'http:')):
        assert not job.matches(url)


class ObservedPage:
    def __init__(self):
        self.listeners = []

    def on(self, event, listener):
        assert event == 'response'
        self.listeners.append(listener)

    def remove_listener(self, event, listener):
        self.listeners.remove(listener)

    def respond(self, request, status=204, location=''):
        for listener in self.listeners[:]:
            listener(SimpleNamespace(request=request, status=status, headers={'location': location}))


def test_only_confirmed_modern_draft_can_receive_steps_and_edits():
    import json

    tenant = 'https://career4.successfactors.com'
    posting = parse_deck_posting('https://jobs.bostonscientific.com/job/Engineer/9876543210/')
    page = ObservedPage()
    frame = SimpleNamespace(url=tenant + '/portalcareer?_s.crb=test', parent_frame=None, page=page)

    def request(method, endpoint, data):
        return SimpleNamespace(method=method, frame=frame, url=tenant + endpoint, post_data=json.dumps(data, separators=(',', ':')),
                               headers={'content-type':'application/json'}, is_navigation_request=lambda: False)

    def allowed(req, result):
        assert sap.allowed_write(req, posting, 'candidate@example.test') == result
        assert GUARD['write'](req, posting.apply_url) == result

    start = request('POST', sap.APPLICATIONS + '/9', {'@draft':True})
    update = dict(candidateProfile={'contactEmail': 'candidate@example.test'}, resume={'id':3},
                  sysCandidateQuestions={}, sysStatusSetId=10, sysApplicationId=9,
                  applicationSysState='DRAFT', draftId=15, coverLetter=None, **{'@draft':True})
    route = '/rest/recruiting/careerservice/experience/v1/candidateApplicationState?jobApplicationId=9'
    step = request('PUT', route, {'wizardStep':3})
    edit = request('PATCH', sap.APPLICATIONS + '/9', update)
    allowed(step, False)
    allowed(edit, False)
    allowed(start, True)
    page.respond(start, status=403)
    allowed(step, False)
    allowed(start, True)
    page.respond(start)
    allowed(step, True)
    allowed(edit, True)
    allowed(request('PUT', route, {'wizardStep':3, 'action':'submit'}), False)
    allowed(request('PUT', route, {'wizardStep':99}), False)
    allowed(request('PUT', route.replace('=9','=8'), {'wizardStep':3}), False)
    for changes in ({'@draft':False}, {'@draft':1}, {'applicationSysState':'SUBMITTED'},
                    {'submit':True}, {'sysApplicationId':8}):
        allowed(request('PATCH', sap.APPLICATIONS + '/9', update | changes), False)
    replay = request('PATCH', sap.APPLICATIONS + '/9', update)
    replay.post_data = '{"@draft":false,' + replay.post_data[1:]
    allowed(replay, False)
    replay = request('POST', sap.APPLICATIONS + '/9', {'@draft':True,'submit':True})
    allowed(replay, False)
    edit.url = edit.url.replace(tenant, HOST)
    allowed(edit, False)
    edit.url = tenant + sap.APPLICATIONS + '/9'
    frame.url = tenant + '/portalcareer?_s.crb=different'
    allowed(step, False)
    allowed(edit, False)


def test_software_experience_counts_only_dated_related_roles_without_double_counting():
    def role(key, start, end, title):
        return [dict(key=f'experience.{key}.{field}',value=value) for field,value in
                [('start',start), ('end',end), ('title',title)]]
    rows = role('a','2021-01','2021-12','Software Developer')
    rows += role('b','2021-07','2022-06','Web Developer')
    rows += role('c','2020-01','2023-12','Administrator')
    assert sap.related_experience('Software Engineer', rows) == 1.5
    assert sap.related_experience('Industrial Engineer', rows) is None
    assert sap.related_experience('Software Engineer', []) is None
    assert sap.related_experience('Software Engineer', rows + role('d','','','Programmer')) is None


@pytest.mark.parametrize(('wording','negative'), [('third-party','No'), ('third party','No or Does Not Apply')])
def test_status_only_answers_the_visa_question_with_evidence(monkeypatch, wording, negative):
    from career_agent import apply_deck, deck_answers

    interview = {}
    monkeypatch.setattr(apply_deck, 'review_profile', lambda *args: ({}, None, {'interview':interview}))
    monkeypatch.setattr(deck_answers, 'us_work_without_sponsorship', lambda profile: True)
    label = ('If yes above, is your right to work based solely on your possession of a student visa '
             f'or a visa sponsored by a {wording} employer?')
    field = sap.FormField(id='visa', name='visa', type='single_select', label=label, required=True, raw_type='radio',
                          options=[sap.Option(value=v, label=v) for v in ('Yes',negative)])
    flow = SimpleNamespace(store=None, scope=None, profile={}, card={'job':{}})
    answers = {'visa':dict(value=None,source='')}
    sap.profile_values(flow, [field], answers)
    assert answers['visa']['value'] is None
    interview['work_authorization.status'] = 'us_citizen'
    sap.profile_values(flow, [field], answers)
    assert answers['visa']['value'] == negative
    answers['visa'].update(value='Yes',source='job_answer')
    sap.profile_values(flow, [field], answers)
    assert answers['visa']['value'] == 'Yes'


def test_legal_disclosures_are_not_inferred_from_a_current_noncompete_answer(monkeypatch):
    from career_agent import apply_deck

    monkeypatch.setattr(apply_deck, 'review_profile', lambda *args: None)
    flow = SimpleNamespace(store=None, scope=None, profile={'has_restrictive_agreement':False})
    for text in ['Self-Disclosure of OIG Exclusion and Federal Government Debarment',
                 'Have you signed a confidentiality, non-competition, non-solicitation, or other agreement?']:
        field = sap.FormField(id='obligations', name='legal', type='single_select', label=text, required=True,
                              raw_type='combobox', options=[sap.Option(value=v, label=v) for v in ('No','Yes')])
        answers = {field.id:dict(source='review draft', value='No')}
        sap.profile_values(flow, [field], answers)
        assert answers[field.id]['value'] is None
        assert answers[field.id]['needs_review']


def test_classic_browser_reads_back_the_named_radio_and_leaves_apply_untouched():
    from playwright.sync_api import sync_playwright
    from career_agent.ats_drafting import Answer

    with sync_playwright() as pw, pw.chromium.launch(headless=True) as browser:
        ctx = browser.new_context(service_workers='block', offline=True)
        page = ctx.new_page()
        page.set_content("""
            <form id="careerform">
                <div class="RCMFormField"><label>* First Name:</label><input id="4:_txtFld" name="firstName"></div>
                <div class="RCMFormField"><label>* Have you previously worked here?</label>
                  <div id="8:" role="radiogroup">
                    <span role="radio" aria-labelledby="9:_radioLabel" aria-checked="false">○</span>
                    <label class="radioLabel" id="9:_radioLabel">Yes</label>
                    <span role="radio" aria-labelledby="10:_radioLabel" aria-checked="false"
                          onclick="this.setAttribute('aria-checked','true')">○</span>
                    <label class="radioLabel" id="10:_radioLabel">No</label>
                  </div>
                </div>
                <span role="button" id="11:_submitBtn" onclick="window.clicked=true">Apply</span>
            </form>
        """)
        rows = []

        def draft(fields, title, **kwargs):
            assert [f.label for f in fields] == ['First Name', 'Have you previously worked here?']
            assert all(f.required for f in fields)
            assert [o.label for o in fields[1].options] == ['Yes','No']
            return SimpleNamespace(answers={fields[0].id:Answer(value='Example'),fields[1].id:Answer(value='No')})

        flow = SimpleNamespace(page=page, draft=draft, report=lambda fields, draft, observed: rows.extend(observed))
        sap.classic(flow)
        assert [r['value'] for r in rows] == ['Example','No']
        assert all(r['status'] == 'filled' for r in rows)
        assert page.evaluate("window.clicked") is None


def test_confirmed_new_draft_location_matches_only_that_application():
    import json

    posting = parse_deck_posting('https://jobs.bostonscientific.com/job/Engineer/9876543210/')
    tenant = 'https://career4.successfactors.com'
    page = ObservedPage()
    frame = SimpleNamespace(url=tenant + '/portalcareer?_s.crb=test', parent_frame=None, page=page)
    payload = dict(candidateProfile={'contactEmail':'candidate@example.test'}, resume={'id':3},
                   applicationSysState='DRAFT', **{'@draft':True})
    create = SimpleNamespace(method='POST', frame=frame,
                             url=tenant + sap.APPLICATIONS + '?jobRequisitionId=324&candidateId=86',
                             post_data=json.dumps(payload), headers={'content-type':'application/json'},
                             is_navigation_request=lambda:False)
    assert not sap.allowed_write(create,posting,'other@example.test')
    for location, expected in [('https://invalid.example/9',False),
                               ('/recruiting/careerservice/application/v1/candidateApplications/9',True)]:
        assert sap.allowed_write(create,posting,'candidate@example.test')
        assert GUARD['write'](create,posting.apply_url)
        page.respond(create,200,location)
        step = SimpleNamespace(method='PUT', frame=frame, headers=create.headers,
                               url=tenant + '/rest/recruiting/careerservice/experience/v1/candidateApplicationState?jobApplicationId=9',
                               post_data='{"wizardStep":2}', is_navigation_request=lambda:False)
        assert sap.allowed_write(step,posting) == expected
        assert GUARD['write'](step,posting.apply_url) == expected
