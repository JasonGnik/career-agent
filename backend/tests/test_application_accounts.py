"""Synthetic HTTPS forms and fake vault: no real accounts, keys, or API calls."""
import json
import pytest
from playwright.sync_api import sync_playwright
from career_agent.application_accounts import ensure_account, account_reference, generate_password, AccountUnavailable
from career_agent.application_platforms import platform_for
from career_agent.store import Store


class Vault:
    def __init__(self): self.values = {}
    def get(self, key): return self.values.get(key)
    def set(self, key, value): self.values[key] = value


@pytest.fixture
def page():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.route('**/*', lambda route: route.fulfill(status=200, content_type='text/html', body='<html><body></body></html>'))
        page.goto('https://employer.example/jobs/1')
        yield page
        browser.close()


def form(page, button='Create account', extra='', action='/account'):
    page.set_content(f'''<form action="{action}" onsubmit="event.preventDefault();document.body.innerHTML='Check your inbox to verify your email'">
    <input type=email required name=email><input type=password required minlength=12>
    {extra}<button>{button}</button></form>''')


def execute(tmp_path, page, vault=None, **kwargs):
    store=Store(tmp_path)
    result=ensure_account(store,'candidate','run',page,employer_url='https://employer.example/jobs/1',
                          email='person@example.com',authorized=True,vault=vault or Vault(),**kwargs)
    return store,result


def test_registration_secret_only_in_vault_and_browser(tmp_path,page):
    form(page); vault=Vault();store,result=execute(tmp_path,page,vault)
    assert result['status']=='verification_required'
    password=next(iter(vault.values.values()))
    assert len(password)==24
    assert password not in json.dumps(store.all('candidate','employer_account'))
    assert password not in json.dumps(store.events('candidate','run'))
    form(page)
    _,retry=execute(tmp_path,page,vault)
    assert retry['status']=='blocked' and 'already attempted' in retry['reason']


def test_no_creation_when_vault_fails(tmp_path,page):
    class Broken(Vault):
        def set(self,*args): raise RuntimeError('could include a secret')
    form(page); store,result=execute(tmp_path,page,Broken())
    assert result['status']=='blocked'
    assert page.locator('input[type=password]').input_value()==''
    assert 'could include' not in json.dumps(result)
    assert not store.all('candidate','employer_account')


def test_login_does_not_invent_password(tmp_path,page):
    form(page,'Sign in');vault=Vault();_,result=execute(tmp_path,page,vault)
    assert result['status']=='blocked' and not vault.values


def test_existing_login_uses_reference_without_exposing_secret(tmp_path,page):
    form(page,'Sign in');vault=Vault()
    ref=account_reference('candidate','https://employer.example/jobs/1','person@example.com')
    vault.set(ref,'Secure-Example-123')
    _,result=execute(tmp_path,page,vault)
    assert result['status']=='verification_required'
    assert 'Secure-Example' not in json.dumps(result)


def test_required_consent_not_accepted_by_account_tool(tmp_path,page):
    form(page,extra='<label><input type=checkbox required name=terms>Terms</label>')
    vault=Vault();_,result=execute(tmp_path,page,vault)
    assert result['status']=='blocked' and result['missing_details']==['Terms']
    assert not page.locator('input[type=checkbox]').is_checked()
    assert not vault.values


def test_cross_origin_form_and_ambiguous_form_blocked(tmp_path,page):
    form(page,action='https://other.example/account')
    vault=Vault();_,result=execute(tmp_path,page,vault)
    assert result['status']=='blocked' and not vault.values
    form(page,extra='<button>Sign in</button>')
    _,result=execute(tmp_path,page,vault)
    assert result['status']=='blocked'


def test_account_permissions_do_not_follow_page_instructions(tmp_path,page):
    form(page)
    result=ensure_account(Store(tmp_path),'candidate','run',page,
       employer_url=page.url,email='person@example.com',authorized=False,vault=Vault())
    assert result['status']=='blocked'
    assert page.locator('input[type=password]').input_value()==''


def test_tenant_scoping_and_password_strength():
    ref=lambda url:account_reference('candidate',url,'person@example.com')
    assert ref('https://ats.rippling.com/employer/jobs/1')==ref('https://ats.rippling.com/employer/jobs/2')
    assert ref('https://ats.rippling.com/employer/jobs/1')!=ref('https://ats.rippling.com/other/jobs/1')
    assert ref('https://workforcenow.adp.com/recruitment?cid=a&jobId=1')!=ref('https://workforcenow.adp.com/recruitment?cid=b&jobId=1')
    with pytest.raises(AccountUnavailable): ref('http://employer.example/jobs/1')
    passwords={generate_password() for _ in range(20)}
    assert len(passwords)==20
    assert all(any(c.isupper() for c in p) and any(c.islower() for c in p) and any(c.isdigit() for c in p) for p in passwords)
    assert platform_for('https://jobs.ashbyhq.com.evil.example/acme')=='custom'


def test_shared_ats_host_cannot_release_other_tenant_credential(tmp_path,page):
    page.goto('https://ats.rippling.com/other/jobs/2')
    form(page,'Sign in')
    vault=Vault();ref=account_reference('candidate','https://ats.rippling.com/employer/jobs/1','person@example.com')
    vault.set(ref,'Secure-Example-123')
    result=ensure_account(Store(tmp_path),'candidate','run',page,
        employer_url='https://ats.rippling.com/employer/jobs/1',email='person@example.com',authorized=True,vault=vault)
    assert result['status']=='blocked' and 'tenant' in result['reason']
    assert page.locator('input[type=password]').input_value()==''


def test_shared_ats_form_action_cannot_receive_other_tenant_credential(tmp_path,page):
    page.goto('https://ats.rippling.com/employer/jobs/1')
    form(page,'Sign in',action='/other/login')
    vault=Vault();ref=account_reference('candidate',page.url,'person@example.com')
    vault.set(ref,'Secure-Example-123')
    result=ensure_account(Store(tmp_path),'candidate','run',page,
        employer_url=page.url,email='person@example.com',authorized=True,vault=vault)
    assert result['status']=='blocked' and 'tenant' in result['reason']
    assert page.locator('input[type=password]').input_value()==''
