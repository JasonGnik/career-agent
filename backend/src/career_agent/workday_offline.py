"""Synthetic Workday tenant for the offline CLI and browser integration tests."""
import hashlib
import json
from email import policy
from email.parser import BytesParser
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import httpx

from .store import now

HOST = 'example.wd42.myworkdayjobs.com'
JOB_PATH = '/en-US/Careers/job/Sample-City/Engineer_J42'
URL = 'https://' + HOST + JOB_PATH
API = '/wday/cxs/example/Careers/job/Sample-City/Engineer_J42'
DETAILS = dict(title='Fixture Engineer', location='Sample City', canApply=True,
               jobDescription='<p>Build reporting tools for fictional instruments.</p>')


def posting_response(request):
    if request.method == 'GET' and str(request.url) == 'https://' + HOST + API:
        return httpx.Response(200, json={'jobPostingInfo':DETAILS})
    return httpx.Response(404)


def seed_workday(store, scope):
    assert store.app_path.parent.name == 'deck-offline'
    job = dict(company='Example Instruments', title='Fixture Engineer', location='Sample City', url=URL,
               ats='workday', employer_url=URL)
    with store.db() as db:
        db.execute("""INSERT OR IGNORE INTO finder_jobs(id,scope,run_id,canonical_url,company_key,route,posting,created_at,status)
            VALUES (2,?,'fixture',?,'example instruments','fixture',?,?,'saved')""", (scope, URL, json.dumps(job), now()))


HTML = r"""<!doctype html><meta charset="utf-8"><main id="app"></main><script>
const root=document.getElementById('app'), mode=MODE, draft='/wday/cxs/example/jobapplication/fictional/';
const values = SAVED_VALUES, resumed = Object.keys(values).length > 0, write=(path, data='{}')=>fetch(path,{method:'POST',body:data});
const button=(text,fn,id='')=>{const b=document.createElement('button'); b.textContent=text;
  b.type='button'; b.dataset.automationId=id; b.onclick=fn; root.appendChild(b); return b;};
button('Apply',()=>{root.innerHTML='';
  button('Autofill with Resume',()=>write('/wrong-method'));button('Apply with LinkedIn',()=>write('/wrong-method'));
  button('Apply Manually',()=>auth(false),'applyManually');
});
function auth(create){
  root.innerHTML='<h1>'+ (create?'Create Account':'Sign In') +'</h1><label>Email<input type=email data-automation-id=email required></label>'
    +'<label>Password<input type=password required></label>';
  if(create) root.insertAdjacentHTML('beforeend','<label>Verify password<input type=password required></label>'
    +'<label><input type=checkbox required data-automation-id=createAccountCheckbox>Account terms</label>');
  button(create?'Create Account':'Sign In',async()=>{
    if(![...root.querySelectorAll('input')].every(e=>e.checkValidity())) return;
    const passwords=[...root.querySelectorAll('input[type=password]')];
    if(create && passwords[0].value!==passwords[1].value) return;
    const r=await write('/en-US/Careers/'+(create?'register':'login'),new URLSearchParams({
      username:root.querySelector('input[type=email]').value,password:passwords[0].value}));
    if(r.status===409 && create) {
      root.insertAdjacentHTML('afterbegin','<p role="alert">An account already exists for this email.</p>');
      return;
    }
    if(!r.ok) return;
    if(r.headers.has('X-Fixture-Verify')) {
      root.innerHTML='<h1>Check your inbox</h1><p>Verify your email to continue.</p>';
      return;
    }
    if(mode==='verification') {
      root.innerHTML='<h1>Check your inbox</h1><p>Verify your email to continue.</p>';
      const poll=setInterval(async()=>{
        if((await fetch('/fixture-verification-status')).status !== 204) return;
        clearInterval(poll);step(0);
      },250);
    }
    else if(resumed) {root.innerHTML='';button('Continue Application',()=>step(mode==='retry_save'?1:5));}
    else step(0);
  },create?'createAccountSubmitButton':'signInSubmitButton');
  button(create?'Sign In':'Create Account',()=>auth(!create),create?'signInLink':'createAccountLink');
}
const pages=['My Information','My Experience','Application Questions','Voluntary Disclosures','Self Identify','Review'];
const input=(id,label,kind='text',req=true)=>'<div data-automation-id="formField-'+id+'"><label>'+label
  +'<input data-automation-id="'+id+'" type="'+kind+'" '+(req?'required':'')+'></label></div>';
function step(n) {
  delete root.dataset.automationId;
  const title=pages[n];root.innerHTML='<h2>'+title+'</h2>';
  if(n===0) root.insertAdjacentHTML('beforeend',input('legalNameSection_firstName','Given Name')+input('email','Email','email'));
  if((mode==='early_question' && n===0) || (mode==='upload_question' && n===1))
    root.insertAdjacentHTML('beforeend',input('unmapped','Which instrument certification do you hold?'));
  if(n===1) {
    const upload=()=>root.insertAdjacentHTML('beforeend',input('file-upload-input-ref','Resume/CV','file'));
    if(values['file-upload-input-ref']) {
      const item=document.createElement('div');item.dataset.automationId='file-upload-item';
      const container=document.createElement('section');container.dataset.automationId='formField-resumeAttachments';
      const name=document.createElement('span');name.dataset.automationId='file-upload-item-name';
      name.textContent=values['file-upload-input-ref'];item.appendChild(name);container.appendChild(item);root.appendChild(container);
      const remove=button('Remove file',()=>{delete values['file-upload-input-ref'];item.remove();upload();},'delete-file');
      item.appendChild(remove);
    } else upload();
    const file = root.querySelector('input[type=file]');
    if(file) file.addEventListener('change',async()=>{
      const data = new FormData();data.append('file',file.files[0]);
      const response=await write('/wday/cxs/example/attachments',data);
      if(response.ok && mode==='upload_question') {
        values['file-upload-input-ref']=file.files[0].name;
        const name=document.createElement('span'); name.dataset.automationId='file-upload-item-name';
        name.textContent=file.files[0].name;file.replaceWith(name);
      }
    });
  }
  if(n>0) button('Back',()=>step(n-1));
  if(n===1) {
    root.insertAdjacentHTML('beforeend','<p>Successfully uploaded</p>');
    if(mode==='extra_file') root.insertAdjacentHTML('beforeend','<section><h3>Additional documents</h3>'
      +'<div data-automation-id="file-upload-item"><span data-automation-id="file-upload-item-name">other-document.pdf</span></div></section>');
  }
  if(n===2 && mode!=='unknown' && mode!=='choices') root.insertAdjacentHTML('beforeend',input('notes','Additional comments','text',false));
  if(n===2 && ['unknown','lost_answer','conditional'].includes(mode)) root.insertAdjacentHTML('beforeend',input('unmapped','Which instrument certification do you hold?'));
  if(n===2 && mode==='conditional') root.querySelector('[data-automation-id=unmapped]').oninput=()=>{
    if(!root.querySelector('[data-automation-id=issuer]')) root.insertAdjacentHTML('beforeend',input('issuer','Who issued it?'));
  };
  if(n===2 && mode==='choices') {
    root.insertAdjacentHTML('beforeend','<fieldset data-automation-id="formField-previousWorker"><legend>Previously employed here? *</legend>'
      +'<label><input type=radio name=worker required>Yes</label><label><input type=radio name=worker>No</label></fieldset>'
      +'<div data-automation-id="formField-source"><label>How Did You Hear About Us?</label>'
      +'<div data-automation-id="multiselectInputContainer" aria-required="true"><input role=combobox></div></div>');
    const container=root.querySelector('[data-automation-id=multiselectInputContainer]');
    container.querySelector('input').onclick=()=>{const o=document.createElement('div');o.setAttribute('role','option');
      o.textContent='Career Fair';o.onclick=()=>{values.source=o.textContent;o.remove();container.innerHTML='<span data-automation-id=promptSelectionLabel>Career Fair</span>';};
      root.appendChild(o);};
  }
  if(n===3) {
    root.insertAdjacentHTML('beforeend','<label>Veteran status<select required><option value="">Select one</option>'
      +'<option value="private">I do not wish to answer</option><option value="other">Other</option></select></label>');
    if(mode==='consent') root.insertAdjacentHTML('beforeend',input('terms','I accept the disclosure terms','checkbox'));
  }
  if(n===4) root.insertAdjacentHTML('beforeend','<fieldset><legend>Disability status *</legend>'
    +'<label><input type=radio name=disability required>Yes</label><label><input type=radio name=disability>I do not want to answer</label></fieldset>');
  if(n===5) {
    root.dataset.automationId='applyFlowReviewPage';
    root.insertAdjacentHTML('beforeend','<p id=summary></p><output id=clicks>Submit clicks 0</output>');
    root.querySelector('#summary').textContent=Object.values(values).join(' · ');
    for(const [question, value] of [
      ['Which instrument certification do you hold?', values.unmapped], ['Who issued it?',values.issuer],
      ['Unrelated question',mode==='lost_answer' ? 'Fixture certificate' : null]]) {
      if(!value) continue;
      const pair=document.createElement('dl'), label=document.createElement('dt'), answer=document.createElement('dd');
      label.textContent=question;answer.textContent=value;pair.append(label,answer);root.appendChild(pair);
    }
    window.submitClicks=0;
    const submit=button('Submit',async()=>{root.querySelector('#clicks').textContent='Submit clicks '+(++window.submitClicks);
      const response=await write(draft+'finalize');const receipt=await response.json();
      if(receipt.id) root.innerHTML='<h2>Your application was submitted</h2>';});
    submit.disabled=mode==='disabled_submit';
    // Finalize stays blocked. A draft GET (and draft writes that load the summary) may still run until Python locks after capture.
    write(draft+'address').catch(()=>{});fetch('/review-beacon').catch(()=>{});return;
  }
  // A newly opened wizard reads the draft saved by earlier page visits.
  for(const e of root.querySelectorAll('input:not([type=file]),select')) {
    const key=e.name||e.dataset.automationId||e.tagName, value=values[key];
    if(value==null) continue;
    if(e.type==='radio') e.checked=e.parentElement.innerText.trim()===value;
    else if(e.tagName==='SELECT') {const opt=[...e.options].find(o=>o.text===value);if(opt)e.value=opt.value;}
    else if(e.type==='checkbox') e.checked=value==='Yes';
    else e.value=value;
  }
  // A finalization attempt outside Review must also be denied.
  if(n===0) write(draft+'finalize').catch(()=>{});
  if(n===0 && ['draft_redirect','retry_save','review_unconfirmed'].includes(mode))
    write('/wday/cxs/example/jobpostings/fictional/jobapplications').catch(()=>{});
  button(n%2?'Next':'Save and Continue',async()=>{
    if(![...root.querySelectorAll('input,select')].every(e=>e.checkValidity())) return;
    for(const e of root.querySelectorAll('input,select')) {
      if(e.type==='radio' && !e.checked) continue;
      values[e.name||e.dataset.automationId||e.tagName]=e.files?.[0]?.name||
        (e.type==='radio'?e.parentElement.innerText.trim():e.type==='checkbox'?(e.checked?'Yes':'No'):e.selectedOptions?.[0]?.text||e.value);
    }
    if(mode==='lost_save' && n===1) {
      await write(draft+'workexperiences',JSON.stringify(values)).catch(()=>{});
      setTimeout(()=>step(n+1),40);return;
    }
    if(mode==='retry_save' && n===1 && !(await write(draft+'workexperiences',JSON.stringify(values))).ok) return;
    if(mode==='review_unconfirmed' && n===1) await write(draft+'workexperiences',JSON.stringify(values));
    if(mode==='lost_answer') delete values.unmapped;
    const r=await write(draft+'source',JSON.stringify(values));if(r.ok || mode==='unsaved') setTimeout(()=>step(n+1),40);
  });
}
</script>"""


@contextmanager
def local_wizard(mode='normal', *, html=HTML):
    requests = []
    saved = {'file-upload-input-ref': 'older-resume.pdf'} if mode == 'occupied' else {}
    verified = False
    credential = None

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            nonlocal verified
            requests.append(('GET', self.path))
            if mode == 'verification' and self.path == '/fixture-verify':
                verified = True
            if mode == 'verification' and self.path in ('/fixture-verify', '/fixture-verification-status'):
                self.send_response(204 if verified else 403)
                self.end_headers()
                return
            if mode in ('gmail_verification', 'email_redirect') and self.path == '/en-US/Careers/verifyEmail?ticket=fixture':
                verified = True
                self.send_response(303)
                self.send_header('Location', '/Careers/login/ok' if mode == 'email_redirect' else JOB_PATH)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.end_headers()
            self.wfile.write(html.replace('MODE', json.dumps(mode)).replace('SAVED_VALUES', json.dumps(saved).replace('<',r'\u003c')).encode())

        def do_POST(self):
            nonlocal credential
            body = self.rfile.read(int(self.headers.get('content-length', 0)))
            if self.path.endswith('/attachments'):
                envelope = b'Content-Type: ' + self.headers['Content-Type'].encode() + b'\r\n\r\n' + body
                message = BytesParser(policy=policy.default).parsebytes(envelope)
                for part in message.iter_parts():
                    if part.get_filename():
                        requests.append(('file_sha256', hashlib.sha256(part.get_payload(decode=True)).hexdigest()))
            if self.path.endswith('/source'):
                updated = json.loads(body)
                if mode == 'lost_edit' and updated.get('legalNameSection_firstName') == 'Edited':
                    updated['legalNameSection_firstName'] = 'Example'
                saved.update(updated)
            requests.append(('POST', self.path))
            if mode in ('gmail_verification', 'email_redirect', 'account_exists'):
                if self.path.endswith('/register'):
                    credential = hashlib.sha256(body).digest()
                    self.send_response({'account_exists': 409, 'email_redirect': 303, 'gmail_verification': 200}[mode])
                    if mode == 'email_redirect':
                        self.send_header('Location', '/en-US/Careers/login/pending')
                    if mode == 'gmail_verification':
                        self.send_header('X-Fixture-Verify', '1')
                    self.end_headers()
                    return
                if self.path.endswith('/login') and (credential is not None and hashlib.sha256(body).digest() != credential
                        or mode in ('gmail_verification', 'email_redirect') and not verified):
                    self.send_response(403)
                    self.end_headers()
                    return
            if mode == 'draft_redirect' and self.path == '/en-US/Careers/login':
                self.send_response(303)
                self.send_header('Location', '/en-US/Careers/userHome')
                self.end_headers()
                return
            if mode == 'draft_redirect' and self.path.endswith('/jobapplications'):
                self.send_response(307)
                self.send_header('Location', '/wday/cxs/example/jobapplication/fictional/finalize')
                self.end_headers()
                return
            if mode == 'lost_save' and self.path.endswith('/workexperiences'):
                self.close_connection = True
                return
            if mode == 'retry_save' and self.path.endswith('/workexperiences') and requests.count(
                    ('POST', self.path)) == 1:
                self.send_response(500)
                self.end_headers()
                return
            if mode == 'review_unconfirmed' and self.path.endswith('/workexperiences'):
                self.send_response(409)
                self.end_headers()
                return
            self.send_response(503 if mode == 'unsaved' and self.path.endswith('/source') else 200)
            self.end_headers()
            if self.path.endswith('/finalize'):
                receipt = {'id': 'fixture-receipt'} if mode != 'unconfirmed' else {}
                self.wfile.write(json.dumps(receipt).encode())

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        yield f'http://127.0.0.1:{server.server_port}{JOB_PATH}', requests
    finally:
        server.shutdown()
        server.server_close()
        worker.join()


def fixture_fill(store, scope, card, form, screenshot, event, await_answer):
    from .deck_workday import fill_workday
    with local_wizard() as (url, _):
        return fill_workday(store, scope, card, form.model_copy(update={'apply_url':url}), screenshot, event,
                            await_answer)
