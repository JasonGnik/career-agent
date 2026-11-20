from contextlib import contextmanager
import copy
import hashlib
import pytest
from career_agent.store import Store
from career_agent.applications import prepare_application, save_application_profile, refresh_application
from career_agent import application_browser as b
from career_agent.browser_source import BrowserStop

URL = 'https://job-boards.greenhouse.io/example/jobs/123456'
SCOPE = 'local-candidate'


def field(index,name,type='text',required=True,**overrides):
    return {'index':index,'id':name,'name':name,'type':type,'label':name.replace('_',' '),
            'required':required,'disabled':False,'visible':True,'accept':'','options':[],**overrides}


class FakeField:
    def __init__(self,page,index): self.page,self.index=page,index
    def count(self): return 1
    def fill(self,value,**kw): self.page.actions.append(('fill',self.index,value))
    def set_input_files(self,value,**kw): self.page.actions.append(('upload',self.index,value['name'],value['buffer']))


class FakePage:
    def __init__(self):
        self.url=URL; self.actions=[]
        self.snapshot={'title':'Example — Project Coordinator','challenge':False,'closed':False,'form_count':1,
            'fields':[field(0,'first_name'),field(1,'last_name'),field(2,'email','email'),
                      field(3,'phone','tel',required=False),field(4,'resume','file',accept='.pdf'),
                      field(5,'work_authorization','select'),field(6,'gender','select',required=False)]}
    def evaluate(self,script): return copy.deepcopy(self.snapshot)
    def locator(self,selector):
        import json
        field = next(f for f in self.snapshot['fields'] if selector == ':is(input,textarea,select)[id='+json.dumps(f['id'])+']')
        return FakeField(self, field['index'])


@pytest.fixture
def prepared(tmp_path,monkeypatch):
    store=Store(tmp_path)
    store.put(SCOPE,'job','job',{'url':'https://www.linkedin.com/jobs/view/123456789/','title':'Project Coordinator','company':'Example'})
    data=b'%PDF-1.4 base resume test bytes'
    path=tmp_path/'uploads'/'resume.pdf'; path.parent.mkdir(); path.write_bytes(data)
    store.put(SCOPE,'document','resume',{'name':'Candidate Resume.pdf','text':'Coordinated work and projects.',
        'original_file':{'storage_key':'resume.pdf','sha256':hashlib.sha256(data).hexdigest(),'size':len(data),'media_type':'application/pdf'}})
    save_application_profile(store,SCOPE,{'first_name':'Test','last_name':'Candidate','email':'test@example.com','phone':'5550100'})
    app=prepare_application(store,SCOPE,'job')
    page=FakePage()
    monkeypatch.setattr(b,'_connection',lambda root:{'endpoint':'fake-offline'})
    calls=[]
    @contextmanager
    def session(connection,url,navigate):
        calls.append({'url':url,'navigate':navigate})
        yield page
    return store,app,page,session,calls


def test_inspection_has_no_fill_and_only_contact_pdf_fills_after_confirmation(prepared):
    store,app,page,session,calls=prepared
    preview=b.inspect_application_form(store,SCOPE,app['id'],URL,session_factory=session)
    assert not page.actions and preview['url_provenance']=='user_supplied'
    assert preview['missing_fields'][0]['label']=='work authorization'
    with pytest.raises(ValueError,match='Confirm'):
        b.fill_application_form(store,SCOPE,app['id'],preview['fingerprint'],session_factory=session)
    result=b.fill_application_form(store,SCOPE,app['id'],preview['fingerprint'],employer_confirmed=True,session_factory=session)
    assert result['status']=='needs_input' and result['submitted'] is False
    assert result['filled_fields']==['first_name','last_name','email','phone','resume']
    assert len(page.actions)==5 and page.actions[-1][2]=='Candidate Resume.pdf'
    assert calls==[{'url':URL,'navigate':True},{'url':URL,'navigate':False}]
    assert store.get(SCOPE,'application',app['id'])['status']=='prepared'
    events=store.events(SCOPE,app['id'])
    assert any(e['kind']=='application_browser_finished' for e in events)
    assert 'test@example.com' not in str(events)


@pytest.mark.parametrize('url',['http://job-boards.greenhouse.io/example/jobs/123456',
    'https://job-boards.greenhouse.io.evil.test/example/jobs/123456','https://localhost/jobs/12345',
    'https://job-boards.greenhouse.io@example.com/example/jobs/123456',
    'https://job-boards.greenhouse.io/example/jobs/123456/../../anything',
    'https://job-boards.greenhouse.io:8443/example/jobs/123456'])
def test_only_fixed_public_greenhouse_job_urls_accepted(prepared,url):
    store,app,page,session,calls=prepared
    with pytest.raises(ValueError): b.inspect_application_form(store,SCOPE,app['id'],url,session_factory=session)
    assert not calls and not page.actions


@pytest.mark.parametrize('change',['title','fields','url','version'])
def test_fingerprint_and_preparation_version_prevent_stale_fill(prepared,change):
    store,app,page,session,calls=prepared
    preview=b.inspect_application_form(store,SCOPE,app['id'],URL,session_factory=session)
    if change=='title': page.snapshot['title']='Different employer role'
    elif change=='fields': page.snapshot['fields'][0]['name']='other'
    elif change=='url': page.url='https://job-boards.greenhouse.io/other/jobs/99999'
    else: refresh_application(store,SCOPE,app['id'],expected_version=1)
    with pytest.raises((BrowserStop,ValueError)):
        b.fill_application_form(store,SCOPE,app['id'],preview['fingerprint'],employer_confirmed=True,session_factory=session)
    assert not page.actions


def test_tampered_resume_stops_before_contact_fields_are_filled(prepared):
    store,app,page,session,calls=prepared
    preview=b.inspect_application_form(store,SCOPE,app['id'],URL,session_factory=session)
    (store.app_path.parent/'uploads/resume.pdf').write_bytes(b'%PDF changed')
    with pytest.raises(ValueError,match='changed'):
        b.fill_application_form(store,SCOPE,app['id'],preview['fingerprint'],employer_confirmed=True,session_factory=session)
    assert not page.actions


def test_challenge_stops_without_navigation_to_any_other_page(prepared):
    store,app,page,session,calls=prepared; page.snapshot['challenge']=True
    with pytest.raises(BrowserStop,match='verification'):
        b.inspect_application_form(store,SCOPE,app['id'],URL,session_factory=session)
    assert len(calls)==1 and not page.actions


def test_shared_browser_lock_blocks_concurrent_employer_actions(prepared):
    store,app,page,session,calls=prepared
    with b._locked(store):
        with pytest.raises(BrowserStop,match='busy'):
            b.inspect_application_form(store,SCOPE,app['id'],URL,session_factory=session)
    assert not calls


def test_closed_job_and_redirects_stop_inspection(prepared):
    store,app,page,session,calls=prepared; page.snapshot['closed']=True
    with pytest.raises(BrowserStop,match='closed'): b.inspect_application_form(store,SCOPE,app['id'],URL,session_factory=session)
    page.snapshot['closed']=False; page.url='http://127.0.0.1:8000/private'
    with pytest.raises(BrowserStop,match='changed'): b.inspect_application_form(store,SCOPE,app['id'],URL,session_factory=session)
    assert not page.actions


def test_ambiguous_fields_and_voluntary_demographics_are_never_filled(prepared):
    store,app,page,session,calls=prepared
    page.snapshot['fields'].append(field(7,'first_name'))
    page.snapshot['fields'].append(field(8,'gender','text',label='Gender identity'))
    preview=b.inspect_application_form(store,SCOPE,app['id'],URL,session_factory=session)
    result=b.fill_application_form(store,SCOPE,app['id'],preview['fingerprint'],employer_confirmed=True,session_factory=session)
    assert 'first_name' not in result['filled_fields']
    assert all(action[1] not in (0,7,8) for action in page.actions)


def test_no_resume_original_never_invents_upload(prepared):
    store,app,page,session,calls=prepared
    current=store.get(SCOPE,'application',app['id']); current['base_resume']=None
    store.put(SCOPE,'application',app['id'],{k:v for k,v in current.items() if k not in ('id','created_at')})
    preview=b.inspect_application_form(store,SCOPE,app['id'],URL,session_factory=session)
    result=b.fill_application_form(store,SCOPE,app['id'],preview['fingerprint'],employer_confirmed=True,session_factory=session)
    assert 'resume' not in result['filled_fields'] and result['status']=='needs_input'
    assert all(action[0]!='upload' for action in page.actions)


def test_lever_full_name_uses_saved_profile_without_a_model(prepared):
    store,app,page,session,calls=prepared
    url='https://jobs.lever.co/example/1234-abcd/apply'
    page.url=url
    page.snapshot['fields']=[field(0,'name'),field(1,'email','email'),field(2,'resume','file',accept='.pdf')]
    preview=b.inspect_application_form(store,SCOPE,app['id'],url,session_factory=session)
    assert [x['field'] for x in preview['fill_plan']]==['full_name','email','resume']
    result=b.fill_application_form(store,SCOPE,app['id'],preview['fingerprint'],employer_confirmed=True,session_factory=session)
    assert page.actions[0]==('fill',0,'Test Candidate')
    assert result['submitted'] is False


@pytest.mark.parametrize('url',['https://jobs.lever.co.evil.test/a/b/apply','https://jobs.lever.co/a/b','https://jobs.lever.co/a/../apply','https://jobs.lever.co@localhost/a/b/apply'])
def test_application_url_rejects_unsupported_or_ambiguous_pages(url):
    with pytest.raises(ValueError): b.application_url(url)
