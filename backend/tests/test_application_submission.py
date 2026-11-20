import pytest
from career_agent.application_submission import validate_submission,claim_attempt,confirmation,record_confirmed_submission
from test_applications import setup,SCOPE
from career_agent.applications import prepare_application,tracker_summary


def test_submit_requires_scoped_authorization_review_resume_follow_and_answers():
    job={'id':'j','url':'https://www.linkedin.com/jobs/view/123/','company':'Example'}
    profile={'email':'test@example.com','answers':{'Need sponsorship?':'No'}}
    controls=[{'index':0,'label':'Follow Example','type':'checkbox','checked':False,'required':False,'filled':False},
              {'index':1,'label':'Submit application','type':'button','required':False,'filled':False}]
    o={'url':job['url'],'text':'Example test@example.com original.pdf Need sponsorship?\nNo','controls':controls}
    steps=[{'action':'upload_resume'},{'action':'contact_step_observed'}]
    original={'storage_key':'original.pdf'}
    assert validate_submission(o,job,profile,original,steps,'j')['index']==1
    for auth in (None,'other'):
        with pytest.raises(ValueError):validate_submission(o,job,profile,original,steps,auth)
    controls[0]['checked']=True
    with pytest.raises(ValueError):validate_submission(o,job,profile,original,steps,'j')
    controls[0]['checked']=False
    with pytest.raises(ValueError):validate_submission(o,job,profile,original,[],'j')
    with pytest.raises(ValueError):validate_submission(dict(o,text=o['text'].replace('No','Yes')),job,profile,original,steps,'j')
    with pytest.raises(ValueError):validate_submission(dict(o,url=job['url'].replace('123','456')),job,profile,original,steps,'j')


def test_attempt_is_persistent_single_use_and_tracker_needs_confirmation(tmp_path):
    s=setup(tmp_path);app=prepare_application(s,SCOPE,'job1')
    claim_attempt(s,SCOPE,app['id'],'run')
    with pytest.raises(ValueError):claim_attempt(s,SCOPE,app['id'],'retry')
    with pytest.raises(ValueError):record_confirmed_submission(s,SCOPE,app['id'],'run','Submit application to Example','https://example.com','Example')
    assert tracker_summary(s,SCOPE)['totals']['submitted']==0
    record_confirmed_submission(s,SCOPE,app['id'],'run','Your application was sent to Example','https://example.com','Example')
    assert tracker_summary(s,SCOPE)['totals']['submitted']==1
    assert s.get(SCOPE,'application',app['id'])['events'][-1]['origin']=='browser_confirmation'
    record_confirmed_submission(s,SCOPE,app['id'],'run','Your application was sent to Example','https://example.com','Example')
    assert tracker_summary(s,SCOPE)['totals']['submitted']==1
    assert not confirmation('Ready to submit application to Example','Example')


def test_greenhouse_submission_uses_verified_handoff_and_live_values():
    job={'id':'j','url':'https://www.linkedin.com/jobs/view/123/','company':'Example'}
    dest='https://job-boards.greenhouse.io/example/jobs/123'
    p={'first_name':'Test','last_name':'Person','email':'test@example.com','linkedin_url':'https://www.linkedin.com/in/test','phone':'5551234567','phone_country_code':'+1','location':'Chicago, Illinois, United States','answers':{'Need sponsorship?':'No'}}
    values={'First Name*':'Test','Last Name*':'Person','Email*':p['email'],'LinkedIn Profile*':p['linkedin_url'],'Phone*':p['phone'],'Location (City)*':p['location'],'Need sponsorship?':'No'}
    o={'url':dest,'text':'Example original.pdf','controls':[{'index':1,'label':'Submit application','type':'submit','required':False,'filled':False}]}
    steps=[{'action':'upload_resume'},{'action':'contact_step_observed'}]
    steps.append({'action':'employer_handoff','job_id':'j','url':dest})
    assert validate_submission(o,job,p,{'storage_key':'original.pdf'},steps,'j',dest,values)['index']==1
    with pytest.raises(ValueError):validate_submission(o,job,p,{'storage_key':'original.pdf'},steps,'j',None,values)
    with pytest.raises(ValueError):validate_submission(o,job,p,{'storage_key':'original.pdf'},steps,'j',dest,dict(values,**{'Need sponsorship?':'Yes'}))
    with pytest.raises(ValueError):validate_submission(o,job,p,{'storage_key':'original.pdf'},steps,'j',dest,dict(values,**{'Email*':'wrong@example.com'}))
    assert confirmation('Thank you for applying!', 'Example','https://job-boards.greenhouse.io/example/thank_you',dest)
    assert not confirmation('Thank you for applying!', 'Example','https://job-boards.greenhouse.io/other/thank_you',dest)


def test_email_verification_is_not_submission_confirmation():
    from career_agent.application_submission import verification_required, confirmation
    text="A verification code was sent to your email. To submit your application, enter the 8-character code to confirm you're a human."
    assert verification_required(text)
    assert not confirmation(text,'OLIPOP')
    assert not verification_required('Thank you for applying to OLIPOP')


def test_greenhouse_job_confirmation_receipt():
    from career_agent.application_submission import confirmation
    text='Thanks for taking the time to apply! We appreciate your interest in OLIPOP.'
    base='https://job-boards.greenhouse.io/olipop/jobs/8013184003'
    assert confirmation(text,'OLIPOP PBC',base+'/confirmation?gh_src=example',base)
    assert not confirmation(text,'OLIPOP PBC',base.replace('8013184003','123')+'/confirmation',base)
    assert not confirmation('Track your application','OLIPOP PBC',base+'/confirmation',base)


def test_ashby_submission_checks_exact_job_and_contact():
    from career_agent.application_submission import validate_submission, confirmation
    job={'id':'j','url':'https://www.linkedin.com/jobs/view/123','company':'Scan.com'}
    url='https://jobs.ashbyhq.com/scan-com/job-id/application'
    p={'first_name':'Test','last_name':'Person','email':'test@example.com','answers':{}}
    obs={'url':url,'text':'Scan.com original.pdf','controls':[{'index':3,'label':'Submit Application','type':'submit','required':False,'filled':False}]}
    steps=[{'action':'contact_step_observed'},{'action':'upload_resume'}]
    values={'Name':'Test Person','Email':'test@example.com'}
    steps.append({'action':'employer_handoff','job_id':'j','url':url})
    assert validate_submission(obs,job,p,{'storage_key':'original.pdf'},steps,'j',url,values)
    with pytest.raises(ValueError): validate_submission(dict(obs,url=url.replace('job-id','other')),job,p,{'storage_key':'original.pdf'},steps,'j',url,values)
    with pytest.raises(ValueError): validate_submission(obs,job,p,{'storage_key':'original.pdf'},steps,'j',url,dict(values,Name='Other Person'))
    assert confirmation('Your application was submitted','Scan.com',url,url)


def test_ashby_successfully_submitted_receipt():
    url='https://jobs.ashbyhq.com/scan-com/job-id/application'
    assert confirmation("Your application was successfully submitted. We'll contact you if there are next steps.", 'Scan.com', url, url)
    assert not confirmation('Your application will be submitted after review.', 'Scan.com', url, url)


def test_greenhouse_can_submit_verified_reused_resume_without_city_field():
    job={'id':'j','url':'https://www.linkedin.com/jobs/view/123','company':'Example'}
    url='https://job-boards.greenhouse.io/example/jobs/1'
    profile={'first_name':'Test','last_name':'Person','email':'test@example.com','linkedin_url':'https://www.linkedin.com/in/test','answers':{}}
    values={'First Name*':'Test','Last Name*':'Person','Email*':profile['email'],'LinkedIn Profile':profile['linkedin_url']}
    obs={'url':url,'text':'Example original.pdf','controls':[{'index':1,'label':'Submit application','type':'submit','required':False,'filled':False}]}
    steps=[{'action':'contact_step_observed'},{'action':'reuse_resume'}]
    steps.append({'action':'employer_handoff','job_id':'j','url':url})
    assert validate_submission(obs,job,profile,{'storage_key':'original.pdf'},steps,'j',url,values)['index']==1
    with pytest.raises(ValueError):validate_submission(obs,job,profile,{'storage_key':'other.pdf'},steps,'j',url,values)


def test_typed_readback_keeps_radio_checkbox_and_duplicate_labels():
    from career_agent.application_submission import validated_field_values
    p={'answers':{'Eligible?':'No','Consent':'Yes'}}
    fields=[{'label':'Eligible?','type':'radio','name':'eligible','option_label':'Yes','checked':False},
            {'label':'Eligible?','type':'radio','name':'eligible','option_label':'No','checked':True},
            {'label':'Consent','type':'checkbox','checked':True}]
    assert validated_field_values(fields,p,[])=={'Eligible?':'No','Consent':'Yes'}
    fields[0]['checked']=True
    with pytest.raises(ValueError,match='ambiguous'): validated_field_values(fields,p,[])
    fields[0]['checked']=False;fields[2]['checked']=False
    with pytest.raises(ValueError,match='mismatch'): validated_field_values(fields,p,[])
    with pytest.raises(ValueError,match='Duplicate'): validated_field_values([{'label':'Email','type':'text','value':'a'}]*2,{},[])
    with pytest.raises(ValueError,match='missing'): validated_field_values([],{},[{'action':'answer_question','label':'Missing?'}])


def test_claim_and_dispatch_survive_and_reconcile_without_reclaim(tmp_path):
    from career_agent.application_submission import mark_submission_phase,reconcile_submission_observation
    s=setup(tmp_path);app=prepare_application(s,SCOPE,'job1');job=s.get(SCOPE,'job','job1')
    claim_attempt(s,SCOPE,app['id'],'run',job['url'])
    assert s.get(SCOPE,'submission_attempt',app['id'])['phase']=='claimed'
    mark_submission_phase(s,SCOPE,app['id'],'run','dispatching')
    assert reconcile_submission_observation(s,SCOPE,app['id'],'Ready to submit',job['url'])=='uncertain'
    with pytest.raises(ValueError): claim_attempt(s,SCOPE,app['id'],'another')
    assert reconcile_submission_observation(s,SCOPE,app['id'],'Your application was sent to '+job['company'],job['url'])=='confirmed'
    assert s.get(SCOPE,'submission_attempt',app['id'])['application_url']==job['url']


def test_unbound_same_company_other_job_cannot_submit():
    job={'id':'j','url':'https://jobs.ashbyhq.com/example/authorized','company':'Example'}
    other='https://jobs.ashbyhq.com/example/other'
    with pytest.raises(ValueError,match='bound'):
        validate_submission({'url':other,'text':'Example','controls':[]},job,{}, {}, [],'j',other,[])
    assert not confirmation('Application submitted to Example','Example',other,job['url'])


def test_existing_submission_needs_job_bound_dated_status(tmp_path):
 from career_agent.store import Store
 from career_agent.application_submission import record_existing_submission
 s=Store(tmp_path);s.put('c','application','a',{'status':'prepared','events':[]})
 job={'id':'j','url':'https://www.linkedin.com/jobs/view/123456/','company':'Example'}
 obs={'url':job['url'],'text':'Example Application submitted 2 days ago'}
 assert not record_existing_submission(s,'c','a','r',job,{**obs,'url':'https://www.linkedin.com/jobs/view/999999/'})
 assert not record_existing_submission(s,'c','a','r',job,{**obs,'text':'Example Submit application'})
 assert record_existing_submission(s,'c','a','r',job,obs)
 assert s.get('c','application','a')['existing_submission']
 assert not s.get('c','submission_attempt','a')


def test_linkedin_tracking_parameters_do_not_change_job_identity():
    from career_agent.application_submission import same_job
    assert same_job('https://www.linkedin.com/jobs/view/123/', 'https://www.linkedin.com/jobs/view/123/?trackingId=abc')
    assert not same_job('https://www.linkedin.com/jobs/view/123/', 'https://www.linkedin.com/jobs/view/124/?trackingId=abc')
    assert not same_job('https://www.linkedin.com/jobs/view/123/', 'https://evil.example/jobs/view/123/')


def test_workday_apply_suffix_stays_on_exact_job():
    from career_agent.application_submission import same_job
    root='https://workiva.wd503.myworkdayjobs.com/careers/job/USA/Role_R12168'
    assert same_job(root+'?source=LinkedIn', root+'/apply?source=LinkedIn')
    assert not same_job(root, root.replace('R12168','R99999')+'/apply')


def test_filled_contact_fields_must_match_profile_on_readback():
    import pytest
    from career_agent.application_submission import validated_field_values
    fields=[{'label':'Address*','type':'text','value':'Chicago','required':True}]
    steps=[{'action':'fill','label':'Address*','profile_key':'street_address'}]
    with pytest.raises(ValueError,match='answer mismatch'):
        validated_field_values(fields,{'street_address':'123 Example Street'},steps)


def test_workday_locale_and_manual_application_keep_requisition_identity():
    from career_agent.application_submission import same_job
    root='https://workiva.wd503.myworkdayjobs.com/careers/job/USA/Role_R12168'
    assert same_job(root+'?source=one',root.replace('/careers/','/en-US/careers/')+'/apply/applyManually?source=two')
    assert not same_job(root,root.replace('R12168','R99999')+'/apply/applyManually')


def test_gem_submits_without_opting_into_saved_profile():
    dest='https://jobs.gem.com/example/job1';job={'id':'j','company':'Example','url':dest}
    profile={'first_name':'Test','last_name':'Person','email':'test@example.com','answers':{}}
    fields={'First name *':'Test','Last name *':'Person','Email *':'test@example.com'}
    controls=[{'index':i,'label':label,'type':'button','required':False,'filled':False} for i,label in enumerate(['Apply and save','Apply without saving'])]
    observation={'url':dest,'text':'Example original.pdf','controls':controls}
    steps=[{'action':'upload_resume'},{'action':'contact_step_observed'}]
    assert validate_submission(observation,job,profile,{'storage_key':'original.pdf'},steps,'j',dest,fields)['index']==1


def test_gem_receipt_includes_role_between_application_and_received():
    url='https://jobs.gem.com/motion/job1'
    assert confirmation('Congratulations! Your application for AI Deployment Strategist has been received!', 'Motion',url,url)
    assert not confirmation('Your application for AI Deployment Strategist has not been received.', 'Motion',url,url)


def test_ashby_company_can_be_identified_in_page_title():
    dest='https://jobs.ashbyhq.com/example/job/application';job={'id':'j','company':'Example','url':dest}
    o={'url':dest,'title':'Implementation Manager @ Example','text':'original.pdf','controls':[{'index':1,'label':'Submit Application','type':'button','required':False,'filled':False}]}
    p={'full_name':'Test Person','email':'test@example.com','answers':{}}
    steps=[{'action':'upload_resume'},{'action':'contact_step_observed'}]
    assert validate_submission(o,job,p,{'storage_key':'original.pdf'},steps,'j',dest,{'Name':'Test Person','Email':'test@example.com'})
    with pytest.raises(ValueError,match='employer'):
        validate_submission({**o,'title':'Implementation Manager @ Different'},job,p,{'storage_key':'original.pdf'},steps,'j',dest,{'Name':'Test Person','Email':'test@example.com'})


def test_linkedin_static_review_answers_are_checked_against_confirmed_values():
    job={'id':'j','url':'https://www.linkedin.com/jobs/view/123/','company':'Example'}
    p={'email':'test@example.com','answers':{'Experience?*':'Yes'}}
    controls=[{'index':0,'label':'Follow Example','type':'checkbox','checked':False,'required':False,'filled':False},{'index':1,'label':'Submit application','type':'button','required':False,'filled':False}]
    o={'url':job['url'],'text':'Example test@example.com original.pdf\nExperience?\n\nYes','controls':controls}
    steps=[{'action':'upload_resume'},{'action':'contact_step_observed'},{'action':'answer_question','label':'Experience?*'}]
    assert validate_submission(o,job,p,{'storage_key':'original.pdf'},steps,'j',field_values=[])['index']==1
    with pytest.raises(ValueError):validate_submission({**o,'text':o['text'].replace('\nYes','\nNo')},job,p,{'storage_key':'original.pdf'},steps,'j',field_values=[])


def test_rippling_submit_requires_bound_job_and_identity():
    job={'id':'j','url':'https://www.linkedin.com/jobs/view/123/','company':'Example'}
    dest='https://ats.rippling.com/example/jobs/123/apply?step=application'
    profile={'first_name':'Test','last_name':'Person','email':'test@example.com','answers':{}}
    fields={'First name':'Test','Last name':'Person','Email':'test@example.com'}
    steps=[{'action':'contact_step_observed'},{'action':'upload_resume'},{'action':'employer_handoff','job_id':'j','url':dest}]
    obs={'url':dest,'text':'Example original.pdf','controls':[{'index':1,'label':'Apply','type':'submit','required':False,'filled':False}]}
    assert validate_submission(obs,job,profile,{'storage_key':'original.pdf'},steps,'j',dest,fields)['index']==1
    with pytest.raises(ValueError):validate_submission(obs,job,profile,{'storage_key':'original.pdf'},steps[:-1],'j',dest,fields)
    with pytest.raises(ValueError):validate_submission(obs,job,profile,{'storage_key':'original.pdf'},steps,'j',dest,{**fields,'Email':'other@example.com'})
