"""Resume an existing authorized Greenhouse submission with a matching Gmail code."""
import re
import time
from datetime import datetime
from email.utils import parseaddr
from .google_tools import GoogleTools
from .browser_source import _locked, _connection
from .application_submission import same_job, verification_required, confirmation, record_confirmed_submission


def matching_code(messages, company, after_epoch):
    valid=[]
    for m in messages:
        sender=parseaddr(m.get('from',''))[1].lower()
        if sender!='no-reply@us.greenhouse-mail.io': continue
        if m.get('subject','').casefold()!=f'Security code for your application to {company}'.casefold(): continue
        if int(m.get('received_ms') or 0)<after_epoch*1000: continue
        codes=set(re.findall(r'(?<!\d)\d{8}(?!\d)',m.get('text','')+' '+m.get('snippet','')))
        if len(codes)==1:valid.append((int(m['received_ms']),m['id'],codes.pop()))
    return max(valid) if valid else None


def resume_email_verification(store,scope,run_id):
    from playwright.sync_api import sync_playwright
    run=next(r for r in store.runs(scope) if r['id']==run_id)
    app_id=run['snapshot']['application_id'];attempt=store.get(scope,'submission_attempt',app_id)
    if not attempt or attempt.get('run_id')!=run_id or attempt.get('status') not in ('uncertain','verification_pending','dispatching'):
        raise ValueError('No pending authorized submission for this run')
    url=attempt['application_url'];job=run['job']
    after=int(datetime.fromisoformat(run['created_at']).timestamp())
    with _locked(store) as (root,state),sync_playwright() as p:
        connection=_connection(root)
        if connection.get('mode')!='headless':raise ValueError('Background browser required')
        browser=p.chromium.connect_over_cdp(connection['endpoint'],no_defaults=True)
        page=next(t for t in browser.contexts[0].pages if same_job(t.url,url))
        observed=page.inner_text('body')
        if confirmation(observed,job['company'],page.url,url):
            record_confirmed_submission(store,scope,app_id,run_id,observed,page.url,job['company'])
            report={**run.get('report',{}),'status':'submitted','submitted':True,'reason':'Employer confirmation observed during read-only reconciliation','page_url':page.url}
            store.finish(scope,run_id,'completed',{'report':report,'summary':report['reason']})
            return {'confirmed':True,'url':page.url,'run_id':run_id}
        if not verification_required(observed):raise ValueError('No verification prompt on the pending form')
        client=GoogleTools(store.app_path.parent,store=store,scope=scope,run_id=run_id)
        match=None
        for poll in range(7):
            match=matching_code(client.application_messages('greenhouse-mail.io',after,limit=5),job['company'],after)
            if match:break
            if poll<6:time.sleep(5)
        if not match:raise ValueError('No unambiguous matching verification message')
        _,message_id,code=match
        prior_code=store.get(scope,'application_code_attempt',message_id)
        if prior_code and prior_code.get('status')!='not_clicked':raise ValueError('This verification code was already attempted')
        field=page.get_by_label('Security code',exact=True)
        if field.count()!=1:raise ValueError('Unique security code field not found')
        if field.get_attribute('maxlength')=='1':
            digits=page.locator('input[id^=security-input-][maxlength="1"]')
            if digits.count()!=len(code):raise ValueError('Unexpected security code input count')
            for i,char in enumerate(code):digits.nth(i).fill(char)
            if ''.join(digits.nth(i).input_value() for i in range(digits.count()))!=code:raise ValueError('Security code did not persist')
        else:
            field.fill(code)
        store.put(scope,'application_code_attempt',message_id,{'run_id':run_id,'application_id':app_id})
        store.event(scope,run_id,'email_verification_started',{'message_id':message_id,'job_id':job['id'],'code_logged':False})
        page.evaluate('window.__careerSubmitOnce=true')
        confirmed=False
        try:
            page.get_by_role('button',name='Submit application',exact=True).click(timeout=8000)
            for _ in range(30):
                text=page.inner_text('body')
                if confirmation(text,job['company'],page.url,url):
                    record_confirmed_submission(store,scope,app_id,run_id,text,page.url,job['company'])
                    confirmed=True
                    store.event(scope,run_id,'submission_confirmed',{'url':page.url,'text':text,'via':'gmail_verification'})
                    break
                time.sleep(1)
        finally:page.evaluate('window.__careerSubmitOnce=false')
        report={**run['report'],'status':'submitted' if confirmed else 'verification_required','submitted':confirmed,'reason':'Employer confirmed application after Gmail verification' if confirmed else 'Verification attempted; no confirmation. No automatic repeat.','page_url':page.url}
        store.finish(scope,run_id,'completed' if confirmed else 'partial',{'report':report,'summary':report['reason'],'evaluation':{'submission':'confirmed' if confirmed else 'unconfirmed','resume':'original','cover_letter':'job_scoped_writer_artifact'}})
        page.screenshot(path=str(store.app_path.parent/f'screenshots/{run_id}-verification-result.png'),full_page=True)
        return {'confirmed':confirmed,'url':page.url,'run_id':run_id}
