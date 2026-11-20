from fastapi.testclient import TestClient
from career_agent.api import create_app,LOCAL_SCOPE


def test_feedback_and_resume_packet_round_trip_without_models(tmp_path):
    app=create_app(tmp_path);c=TestClient(app);s=app.state.store
    s.put(LOCAL_SCOPE,'job','j',{'title':'Project Manager','company':'Example','url':'https://example.com/jobs/1','description':'10+ years of project management experience.','availability':'page_checked'})
    r=c.post('/jobs/j/feedback',json={'decision':'poor_fit','reason':'Too senior','reason_code':'too_senior','remember':True})
    assert r.status_code==200
    state=c.get('/state').json()
    assert state['jobs'][0]['fit']['label']=='poor_fit'
    assert state['learning_reviews'] and state['fit_replays'][0]['cost_usd']==0
    doc=c.post('/documents',files={'file':('base.txt',b'My truthful original resume content for a local test.','text/plain')}).json()
    original=c.get(f"/documents/{doc['id']}/original")
    assert original.content==b'My truthful original resume content for a local test.'
    assert c.put('/applications/profile',json={'first_name':'Test','last_name':'Candidate','email':'test@example.com'}).status_code==200
    packet=c.post('/applications/prepare',json={'job_id':'j','document_id':doc['id']}).json()
    assert packet['status']=='prepared' and packet['base_resume']['original_available']
    assert c.get('/state').json()['application_tracker']['totals']['submitted']==0
    assert c.post(f"/applications/{packet['id']}/fill-form",json={'expected_form_fingerprint':'x'*64,'employer_confirmed':False}).status_code==422
    assert c.post(f"/applications/{packet['id']}/inspect-form",json={'url':'http://localhost:1234/'}).status_code==409
    assert c.post(f"/applications/{packet['id']}/events",json={'status':'submitted','idempotency_key':'one'}).status_code==409
    response=c.post(f"/applications/{packet['id']}/events",json={'status':'submitted','idempotency_key':'two','evidence':{'kind':'user_report','text':'Test-only confirmation'}})
    assert response.status_code==200
    assert c.get('/state').json()['application_tracker']['totals']['submitted']==1
    assert not s.runs(LOCAL_SCOPE)


def test_upload_contacts_and_optional_letter(tmp_path):
    c = TestClient(create_app(tmp_path))
    resume = b'Alex\nExample\nalex@example.com | (312) 555-0100\nProject operations experience and education.'
    r = c.post('/documents', files={'file': ('resume.txt', resume, 'text/plain')})
    assert set(r.json()['autofilled_fields']) == {'first_name','last_name','email','phone'}
    profile = c.get('/state').json()['application_profile']
    assert profile['first_name'] == 'Alex' and profile['phone'] == '(312) 555-0100'
    profile['email'] = 'preferred@example.com'
    c.put('/applications/profile', json=profile)
    c.post('/documents', files={'file': ('resume.txt', resume, 'text/plain')})
    assert c.get('/state').json()['application_profile']['email'] == 'preferred@example.com'
    before = len(c.get('/state').json()['documents'])
    r = c.post('/documents?kind=cover_letter', files={'file': ('letter.txt', b'Dear team, I would like to bring my operations experience to this role.', 'text/plain')})
    assert r.status_code == 200
    state = c.get('/state').json()
    assert len(state['documents']) == before
    assert state['materials'][0]['kind'] == 'cover_letter'


def test_ambiguous_contacts_are_not_guessed(tmp_path):
    c = TestClient(create_app(tmp_path))
    resume = b'Professional Summary\na@example.com b@example.com\nExperience in project management.'
    c.post('/documents', files={'file': ('resume.txt', resume, 'text/plain')})
    profile = c.get('/state').json()['application_profile']
    assert not profile['first_name'] and not profile['email']
