import pytest
from career_agent.applying import validate_action,destination


def obs(label,**kw):
    return {'controls':[{'index':0,'label':label,'tag':'button','type':'button',**kw}]}


@pytest.mark.parametrize('label',['Submit application','Send application','Create account','Agree and continue','Finish','Accept'])
def test_cannot_submit_or_create_accounts(label):
    with pytest.raises(ValueError): validate_action({'action':'click','target':0},obs(label),{})


def test_no_native_submit_and_no_arbitrary_answers():
    with pytest.raises(ValueError): validate_action({'action':'click','target':0},obs('Continue',type='submit'),{})
    with pytest.raises(ValueError): validate_action({'action':'fill','target':0,'profile_key':'email'},obs('Salary',tag='input',type='text'),{'email':'x@example.com'})
    assert validate_action({'action':'fill','target':0,'profile_key':'email'},obs('Email',tag='input',type='email'),{'email':'x@example.com'})


@pytest.mark.parametrize('url',['http://example.com','https://127.0.0.1','https://localhost','https://example.com:8000'])
def test_private_or_non_https_navigation_rejected(url):
    with pytest.raises(ValueError): destination(url)


def test_linkedin_easy_apply_entry_is_not_submission():
    assert validate_action({'action':'click','target':0},obs('Easy Apply to this job'),{})


def test_country_dropdown_disambiguates_shared_calling_code():
    from career_agent.applying import country_option
    field={'tag':'select','label':'Phone country code*','options':[{'label':'Canada (+1)','value':'CA'},{'label':'United States (+1)','value':'US'}]}
    assert country_option(field,{'phone_country':'United States','phone_country_code':'+1'})=='US'
    with pytest.raises(ValueError): country_option(field,{'phone_country_code':'+1'})


def test_follow_control_cannot_change_consent():
    assert validate_action({'action':'uncheck_follow','target':0},obs('Follow ZG Subpoena Solutions',tag='input',type='checkbox'),{})
    with pytest.raises(ValueError): validate_action({'action':'uncheck_follow','target':0},obs('I agree',tag='input',type='checkbox'),{})


def test_missing_target_resolves_only_unique_country_dropdown():
    c={'index':2,'tag':'select','type':'select-one','label':'Phone country code*','options':[{'label':'United States (+1)','value':'us'}]}
    action={'action':'select','profile_key':'phone_country_code'}
    p={'phone_country':'United States','phone_country_code':'+1'}
    assert validate_action(action,{'controls':[c]},p)['index']==2
    with pytest.raises(ValueError): validate_action(action,{'controls':[c,{**c,'index':3}]},p)


def test_confirmed_question_is_exact_and_scoped():
    profile={'answers':{'Years of technical implementation experience?':'2'}}
    action={'action':'answer_question','target':0}
    assert validate_action(action,obs('Years of technical implementation experience? *',tag='input',type='number'),profile)
    with pytest.raises(ValueError): validate_action(action,obs('Years of management experience?',tag='input',type='number'),profile)
    with pytest.raises(ValueError): validate_action(action,obs('Years of technical implementation experience?',tag='select',type='select-one'),profile)


def test_upload_button_is_narrowly_scoped():
    assert validate_action({'action':'upload_resume','target':0},obs('Upload resume'),{})
    with pytest.raises(ValueError): validate_action({'action':'upload_resume','target':0},obs('Upload other document'),{})


def test_radio_answer_must_match_both_question_and_option():
    p={'answers':{'Built integrations?':'No'}}
    action={'action':'answer_question','target':0}
    assert validate_action(action,obs('Built integrations?',tag='input',type='radio',option_label='No'),p)
    with pytest.raises(ValueError): validate_action(action,obs('Built integrations?',tag='input',type='radio',option_label='Yes'),p)
    with pytest.raises(ValueError): validate_action(action,obs('Built something else?',tag='input',type='radio',option_label='No'),p)


def test_unlabeled_file_uses_only_unique_resume_button():
    controls=obs('',tag='input',type='file')['controls']+[{'index':1,'tag':'button','type':'button','label':'Upload resume'}]
    assert validate_action({'action':'upload_resume','target':0},{'controls':controls},{})['index']==1
    with pytest.raises(ValueError):validate_action({'action':'upload_resume','target':0},{'controls':controls+[dict(controls[1],index=2)]},{})


def test_verified_long_answer_supports_native_textarea_type():
    from career_agent.applying import verified_answer
    target={'tag':'textarea','type':'textarea','label':'Why this company?*'}
    assert verified_answer(target,{'answers':{'Why this company?':'Relevant implementation work.'}})[1]=='Relevant implementation work.'


def test_application_memory_failure_does_not_change_confirmed_report(tmp_path,monkeypatch):
    from test_applications import setup,SCOPE
    from career_agent.applying import remember_application
    from career_agent import consolidation
    store=setup(tmp_path)
    report={'status':'submitted','reason':'Confirmed','submitted':True}
    def fail(*args,**kwargs): raise RuntimeError('Memory only failed')
    monkeypatch.setattr(consolidation,'record_run_memory',fail)
    remember_application(store,SCOPE,'run','job1',report)
    assert report['status']=='submitted' and report['submitted']
    assert any(e['kind']=='memory_compaction_error' for e in store.events(SCOPE,'run'))


def test_country_checkbox_is_scoped_to_gem_location_question():
    from career_agent.applying import validate_action
    import pytest
    control={'index':1,'label':'US','tag':'input','type':'checkbox','disabled':False}
    observation={'url':'https://jobs.gem.com/example/job','text':'Where are you based?','controls':[control]}
    action={'action':'select','target':1,'profile_key':'country'}
    assert validate_action(action,observation,{'country':'United States'})==control
    with pytest.raises(ValueError): validate_action(action,{**observation,'text':'Subscribe to US marketing'}, {'country':'United States'})
    with pytest.raises(ValueError): validate_action(action,observation,{'country':'Canada'})


def test_same_confirmed_answer_with_required_marker_is_not_ambiguous():
    from career_agent.applying import verified_answer
    import pytest
    t={'label':'Authorized?*','tag':'input','type':'radio','option_label':'Yes'}
    assert verified_answer(t,{'answers':{'Authorized?':'Yes','Authorized?*':'Yes'}})[1]=='Yes'
    with pytest.raises(ValueError): verified_answer(t,{'answers':{'Authorized?':'No','Authorized?*':'Yes'}})


def test_employer_handoff_uses_observed_apply_not_ats_allowlist():
    from career_agent.applying import employer_handoff
    job='https://www.linkedin.com/jobs/view/123/'
    target={'label':'Apply on company website'}
    assert employer_handoff({'url':job},target,'https://example.com/careers',job)=='https://example.com/careers'
    assert employer_handoff({'url':job},{'label':'Next'},'https://example.com/careers',job) is None
    assert employer_handoff({'url':job},target,job,job) is None
    with pytest.raises(ValueError):
        employer_handoff({'url':'https://unrelated.com'},target,'https://example.com/careers',job)
    with pytest.raises(ValueError):
        employer_handoff({'url':job},target,'https://127.0.0.1/private',job)


def test_careers_directory_allows_exact_role_not_other_jobs():
    from career_agent.applying import employer_handoff
    target={'label':'Explore Open Roles'}
    assert validate_action({'action':'click','target':0},obs(target['label']),{})
    assert validate_action({'action':'click','target':0},obs('AI Deployment Manager'),{},'AI Deployment Manager')
    with pytest.raises(ValueError):
        validate_action({'action':'click','target':0},obs('Sales Director'),{},'AI Deployment Manager')
    assert employer_handoff({'url':'https://example.com/careers'},target,'https://jobs.ashbyhq.com/example','https://www.linkedin.com/jobs/view/123/','https://example.com/careers')=='https://jobs.ashbyhq.com/example'


def test_required_statement_labels_reach_answer_judgment():
    from career_agent.applying import screening_questions
    fields=[{'tag':'input','type':'text','required':True,'label':label} for label in
            ['Name','Email','LinkedIn','Location','Current or most recent company','Desired compensation','Name of previous employer']]
    fields += [{'tag':'input','type':'file','required':True,'label':'Resume'},
               {'tag':'textarea','type':'textarea','required':False,'label':'Anything else?'}]
    assert screening_questions(fields)==['Current or most recent company','Desired compensation','Name of previous employer']


def test_application_entry_ignores_visual_decoration_not_role_seniority():
    from career_agent.applying import application_entry
    assert application_entry('Explore Open Roles\n→')
    assert application_entry('AI Deployment Manager\nRemote · Full time','AI Deployment Manager')
    assert not application_entry('Senior AI Deployment Manager\nRemote','AI Deployment Manager')


def test_application_tab_is_navigation_not_submission():
    assert validate_action({'action':'click','target':0},obs('Application'),{})
    with pytest.raises(ValueError):
        validate_action({'action':'click','target':0},obs('Submit Application'),{})


def test_resume_button_is_upload_step_and_saved_files_are_not_questions():
    from career_agent.applying import resume_upload_available,screening_questions
    controls=[{'label':'saved-resume.pdf','type':'radio','tag':'input','required':True},
              {'label':'Upload resume','type':'button','tag':'button','required':False}]
    assert resume_upload_available(controls)
    assert screening_questions(controls)==[]
    assert not resume_upload_available([{'label':'Back','type':'button','tag':'button'}])


def test_navigation_cycle_stops_before_spending_full_turn_budget():
    from career_agent.applying import guard_navigation_cycle
    from career_agent.browser_source import BrowserStop
    visits={};page={**obs('Next'),'url':'https://example.com/job','text':'Contact'}
    action={'action':'click','target':0}
    guard_navigation_cycle(visits,page,action)
    guard_navigation_cycle(visits,page,action)
    with pytest.raises(BrowserStop,match='navigation cycle'):
        guard_navigation_cycle(visits,page,action)
    guard_navigation_cycle(visits,{**page,'text':'Resume'},action)


def test_submission_api_summary_keeps_out_applicant_content_and_tokens():
    from career_agent.applying import submission_api_summary
    body={'data':{'applicationFormSubmit':{'__typename':'ApplicationFormSubmitError','success':False,
           'email':'private@example.com','token':'secret','application':{'name':'Private Name'}}}}
    result=submission_api_summary(body)
    assert result==[{'path':'response.data.applicationFormSubmit','__typename':'ApplicationFormSubmitError','success':False}]
    assert 'private' not in str(result).lower() and 'secret' not in str(result)


def test_native_country_selection_requires_exact_verified_country():
    from career_agent.applying import country_profile_option
    import pytest
    control={'tag':'select','label':'Country*','options':[{'label':'United States','value':'US'},{'label':'Canada','value':'CA'}]}
    assert country_profile_option(control,{'country':'United States'})=='US'
    with pytest.raises(ValueError): country_profile_option(control,{'country':'France'})
    with pytest.raises(ValueError): country_profile_option({**control,'label':'Citizenship'},{'country':'United States'})


def test_continue_applying_is_an_entry_not_a_submit_action():
    from career_agent.applying import application_entry
    assert application_entry('Continue applying')
    assert not application_entry('Continue and submit application')


def test_cookie_dialog_close_does_not_allow_arbitrary_close():
    from career_agent.applying import validate_action
    c={'index':1,'label':'Close','tag':'button','type':'button'}
    o={'url':'https://example.com','text':'We use cookies.','dialog_active':True,'controls':[c]}
    assert validate_action({'action':'click','target':1},o,{})==c
    with pytest.raises(ValueError):validate_action({'action':'click','target':1},{**o,'dialog_active':False},{})


def test_document_upload_priority_uses_unique_fields_and_verified_steps():
    from career_agent.applying import pending_document_action,screening_questions
    controls=[{'index':1,'label':'Resume','type':'file','tag':'input','required':True},{'index':2,'label':'Cover Letter','type':'file','tag':'input','required':False}]
    assert pending_document_action(controls,[],True)['action']=='upload_resume'
    assert pending_document_action(controls,[{'action':'upload_resume'}],True)['action']=='upload_cover_letter'
    assert pending_document_action(controls,[{'action':'upload_resume'},{'action':'upload_cover_letter'}],True) is None
    assert screening_questions([{'tag':'input','type':'radio','required':False,'label':'Gender'}])==[]
