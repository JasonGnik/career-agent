"""Single-worker application executor with verified tool effects and authorized submission."""
import json
import copy
import hashlib
from datetime import datetime
import re
import time
from pathlib import Path
from urllib.parse import urlsplit
from .store import ident, now
from .review_receipt import save_review_receipt
from .providers import create_provider
from .letter_policy import get_policy
from .applications import prepare_application, refresh_application, _original
from .browser_source import _locked, _connection, BrowserStop
from .search_policy import linkedin_host
from .application_approvals import save_review, current_draft, approval_for, claim_approved_attempt
from .discovery import public_url
from .application_judgment import assess_questions, normalize, confirmed_equivalent, answers_for_job
from .application_materials import cover_letter_artifact, selected_pdf, writing_attachments
from .ats_schema import parse_posting
from .ats_forms import read_form
from .ats_preparation import inspect_ats_review, prepare_ats_page
from .application_privacy import approved_privacy_answer
from .application_tools import inspect_application, model_tools, checked_tool_action, tool_name, post_action_result, classify_report, wait_for_upload_acceptance, optional_updates_answers, fill_verified_field, select_verified_option, application_job_context
from .application_submission import review_submit_target, confirmation, record_confirmed_submission, verification_required, same_job, mark_submission_phase, reconcile_submission_observation

ROOT = Path(__file__).resolve().parents[3]
SYSTEM = (ROOT/'agents/applying/system.md').read_text(encoding='utf-8')+'\n'+(ROOT/'agents/applying/skills/SKILL.md').read_text(encoding='utf-8')+'\nYou may close a cookie notice or reject optional cookies to reveal the application. Do not accept optional tracking.'
TOOL = {'name':'browser_action','description':'One action against the current observed page, or finish with a report. No submission action exists.', 'input_schema':{'type':'object','properties':{
 'action':{'type':'string','enum':['open','click','fill','upload_resume','upload_cover_letter','select','uncheck_follow','answer_question','finish']},
 'target':{'type':'integer'},'profile_key':{'type':'string','enum':['first_name','last_name','full_name','email','phone','phone_country_code','location','linkedin_url','country','street_address','city','state','postal_code']},
 'status':{'type':'string','enum':['blocked','ready_for_review']},
 'reason':{'type':'string'},'missing_details':{'type':'array','items':{'type':'string'}},
 'lesson':{'type':'string'}},'required':['action','reason','target'],'additionalProperties':False}}
SELECTOR='a[href],button,input,select,textarea,[role="button"]'
OBSERVE=r'''() => {
 const visible=e=>e.getClientRects().length && getComputedStyle(e).visibility!=='hidden';
 const auxiliaryForm=e=>{const f=e.closest('form');return f&&!f.querySelector('input[type=password]')&&[...f.querySelectorAll('button,input[type=submit]')].some(b=>/^(?:send me jobs|sign up|subscribe)$/i.test((b.innerText||b.value||'').trim()));};
 const ariaText=e=>(e.getAttribute('aria-labelledby')||'').split(/\s+/).map(id=>document.getElementById(id)?.innerText||'').filter(Boolean).join(' ');
 const nearbyLabel=e=>{ if(location.hostname!=='jobs.gem.com')return ''; let p=e.parentElement; for(let n=0;p&&n<5;n++,p=p.parentElement){if(p.querySelectorAll('input,textarea,select').length!==1)continue; const label=p.querySelector('span[class*=bodyImportant]'); if(label)return label.innerText;} return ''; };
 const dialog=[...document.querySelectorAll('dialog[open], [role=dialog]')].find(e=>visible(e)&&!e.querySelector('[role=listbox]'));
 const collect=root=>{let found=[...root.querySelectorAll('a[href],button,input,select,textarea,[role="button"]')];for(const e of root.querySelectorAll('*'))if(e.shadowRoot)found.push(...collect(e.shadowRoot));return found;};
 const elements=collect(document);
 window.__careerObservedElements=elements;
 return {url:location.href,title:document.title,dialog_active:!!dialog,text:((dialog||document.body).innerText||'').slice(0,10000),
 controls:elements.map((e,index)=>({index,tag:e.tagName.toLowerCase(),type:e.type||'',
 name:e.name||'',id:e.id||'',autocomplete:e.autocomplete||'',role:e.getAttribute('role')||(e.getAttribute('aria-haspopup')==='listbox'?'combobox':''),selected_text:e.closest('.select__control')?.querySelector('.select__single-value')?.textContent||'',
 label:(e.tagName==='BUTTON'&&/^(?:Attach|Upload(?: resume| cover letter| file)?)$/i.test(e.innerText.trim())&&e.parentElement?.querySelector('input#resume[type=file]')?'Upload resume':e.tagName==='BUTTON'&&/^(?:Attach|Upload(?: resume| cover letter| file)?)$/i.test(e.innerText.trim())&&e.parentElement?.querySelector('input#cover_letter[type=file]')?'Upload cover letter':e.type==='file'&&e.id==='resume'?'Resume':e.type==='file'&&e.id==='cover_letter'?'Cover letter':ariaText(e)||[...e.labels||[]].map(x=>ariaText(x)||x.innerText).join(' ')||e.getAttribute('aria-label')||e.innerText||e.placeholder||e.name||e.getRootNode().host?.innerText||nearbyLabel(e)||(e.type==='file' && dialog && /Resume\*/i.test(dialog.innerText) && document.querySelectorAll('input[type=file]').length===1 ? 'Resume upload' : '')).trim().slice(0,2000),
 option_label:e.type==='radio'?(e.parentElement?.parentElement?.innerText||'').trim():'',
 href:e.href||null,form_associated:!!e.form,required:!!e.required||e.getAttribute('aria-required')==='true',disabled:!!e.disabled,filled:e.getAttribute('role')==='combobox'?!!e.closest('.select__control')?.querySelector('.select__single-value'):e.type==='checkbox'||e.type==='radio'?e.checked:!!e.value,checked:!!e.checked,
 options:e.tagName==='SELECT'?[...e.options].map(o=>({label:o.label,value:o.value})):[]}))
 .map(x=>{const e=elements[x.index],group=e.closest('.ashby-application-form-field-entry');if(location.hostname==='jobs.ashbyhq.com'&&group){const label=group.querySelector('.ashby-application-form-question-title');if(label&&e.matches('button[data-option],input[role=combobox]')){x.label=label.innerText.trim();x.required=label.className.includes('_required_');if(e.matches('button[data-option]')){x.type='radio';x.name=group.getAttribute('data-field-entry-id')||group.getAttribute('data-field-path');x.option_label=e.innerText.trim();x.checked=e.getAttribute('aria-pressed')==='true';x.filled=x.checked;}else{x.selected_text=e.value||'';x.filled=!!e.value;}}}return x;})
 .map(x=>{const e=elements[x.index];if(location.hostname==='ats.rippling.com'){if(e.closest('[data-testid=phone_number-code]'))x.label='Phone country code';if(x.role==='combobox'){x.selected_text=e.value||'';x.filled=!!e.value;}}return x;})
 .map(x=>{const e=elements[x.index];if(e.type==='radio'&&!e.closest('fieldset')){const f=e.closest('[role=radiogroup], [data-testid=field]');if(f){const q=f.querySelector('[id$="-label"],legend,[data-testid=field-label]');if(q){x.label=q.innerText.trim();x.name=e.name||f.id||q.id;x.option_label=[...e.labels||[]].map(l=>l.innerText.trim()).join(' ');x.required=x.required||f.getAttribute('aria-required')==='true'||q.innerText.trim().endsWith('*');}}}return x;})
 .map(x=>{const e=elements[x.index];if(e.type==='file'){const heading=e.closest('[data-testid=field]')?.querySelector('[id$=\"-label\"]');if(heading)x.label=heading.innerText.normalize('NFD').replace(/[\u0300-\u036f]/g,'');}return x;})
 .map(x=>{const e=elements[x.index];if(e.closest('.employment-form')&&/^(?:start|end) date (?:month|year)/i.test(x.label))x.label='Employment history: '+x.label;return x;})
 .map(x=>{const e=elements[x.index],f=e.closest('fieldset');if(e.type==='radio'&&f){const q=f.querySelector(':scope > legend, :scope > .ashby-application-form-question-title');if(q){x.label=q.innerText.trim();x.option_label=[...e.labels||[]].filter(l=>l!==q).map(l=>l.innerText.trim()).join(' ');x.required=x.required||q.className.includes('_required_')||x.label.endsWith('*');x.selection_mode='single';}}return x;})
 .filter(x=>!auxiliaryForm(elements[x.index])&&(!dialog||dialog.contains(elements[x.index])||x.type==='file'&&x.label==='Resume upload')&&(visible(elements[x.index])||x.type==='file'||[...elements[x.index].labels||[]].some(visible))).slice(0,160)};
}'''

def element_at(page,index):
    # Match OBSERVE's light-DOM indexing. Playwright CSS locators pierce shadow roots.
    element=page.evaluate_handle('(args) => { const e=window.__careerObservedElements ? window.__careerObservedElements[args.index] : document.querySelectorAll(args.selector)[args.index]; return e?.isConnected ? e : null; }',{'selector':SELECTOR,'index':index}).as_element()
    if element is None: raise ValueError('Observed element no longer exists')
    return element


def read_field_values(page,observation):
    fields=[]
    for c in observation['controls']:
        if (c['tag'] not in ('input','textarea','select') and c['type']!='radio') or not c['label'] or c['type'] in ('file','submit','button','hidden'): continue
        field={k:c.get(k) for k in ('index','id','name','label','type','required','checked','option_label')}
        element=element_at(page,c['index'])
        if c['type'] in ('radio','checkbox'): field['checked']=element.get_attribute('aria-pressed')=='true' if c['tag']=='button' else element.is_checked();field['value']=''
        elif c['tag']=='select': field['value']=element.evaluate("e=>e.value ? [...e.selectedOptions].map(o=>o.label).join(', ') : ''")
        else: field['value']=c.get('selected_text') or element.input_value()
        fields.append(field)
    return fields


def screening_options(page, observation, questions):
    """Read offered answers before judgment; never select a value or submit."""
    options={}
    for c in observation['controls']:
        if c['label'] not in questions:continue
        if c.get('type')=='radio' and c.get('option_label'):
            options.setdefault(c['label'],[])
            if c['option_label'] not in options[c['label']]: options[c['label']].append(c['option_label'])
        elif c.get('options'):
            options[c['label']]=[o['label'] for o in c['options'] if o['label'].strip()]
        elif c.get('role')=='combobox':
            field=element_at(page,c['index'])
            field.click(timeout=5000)
            try:
                choices=page.get_by_role('option')
                choices.first.wait_for(state='visible',timeout=3000)
                options[c['label']]=choices.all_inner_texts()[:60]
            finally:
                field.press('Escape')
    return options


def fill_combobox(page,target,answer,country_code=None):
    element=element_at(page,target['index'])
    element.click(timeout=5000,force=True)
    element.fill('',timeout=5000)
    element.fill(answer,timeout=5000)
    option_pattern=re.compile(r'^'+re.escape(answer)+(r'\s*'+re.escape(country_code) if country_code else '')+r'$') if country_code else answer
    listbox_id=element.get_attribute('aria-controls')
    scope=page.locator('[id='+json.dumps(listbox_id)+']') if listbox_id else page
    options=scope.get_by_role('option',name=option_pattern,exact=True)
    options.first.wait_for(state='visible',timeout=8000)
    labels=options.all_inner_texts()
    if len(labels)!=1:
        if normalize(target['label']).rstrip('* ') not in ('location (city)', 'city') or len(set(labels))!=1:
            raise ValueError('Dropdown answer is ambiguous')
        options=options.first
    option_text=labels[0]
    option_flag=options.evaluate("e=>e.querySelector('.iti__flag')?.className||''")
    options.click(timeout=5000,force=True)
    field=element_at(page,target['index'])
    if urlsplit(page.url).hostname=='jobs.ashbyhq.com':
        page.wait_for_function("({element,values})=>values.includes((element.value||'').trim().toLowerCase())",arg={'element':field,'values':[answer.strip().lower(),option_text.strip().lower()]},timeout=3000,polling=100)
    selected=field.evaluate("e=>e.closest('.select__control')?.querySelector('.select__single-value')?.textContent||(['jobs.ashbyhq.com','ats.rippling.com'].includes(location.hostname)?e.value:'')||''")
    selected_flag=field.evaluate("e=>e.closest('.select__control')?.querySelector('.select__single-value .iti__flag')?.className||''")
    # Phone selectors may render only a flag and calling code after selection.
    # The flag must match the exact country option, since countries share codes.
    compact_country=bool(country_code and option_flag and selected_flag==option_flag and normalize(selected)==normalize(country_code))
    if not compact_country and normalize(selected) not in (normalize(answer),normalize(option_text)): raise ValueError('Dropdown selection did not persist')


def checked_state(page,control):
    matches=[c for c in page.evaluate(OBSERVE)['controls'] if c['type']==control['type'] and c['label']==control['label'] and c.get('option_label','')==control.get('option_label','')]
    if len(matches)!=1: raise ValueError('Cannot uniquely verify the updated checkbox/radio')
    return matches[0]['checked']


def uncheck_follow(page,control):
    if control['type']!='checkbox' or not re.match(r'^follow\b',control['label'],re.I):
        raise ValueError('Only the optional Follow checkbox may be unchecked')
    element=element_at(page,control['index'])
    if element.is_checked():
        label_id=element.get_attribute('id')
        labels=page.locator('label[for='+json.dumps(label_id)+']') if label_id else None
        if labels is not None and labels.count()==1:
            labels.click(timeout=5000,force=True)
        else:
            element.set_checked(False,timeout=5000,force=True)
    if checked_state(page,control): raise ValueError('Follow company remained checked')


def destination(url):
    if linkedin_host((urlsplit(url).hostname or '').rstrip('.')):
        raise ValueError('Choose the direct employer application URL')
    if not public_url(url) or urlsplit(url).scheme!='https' or urlsplit(url).port not in (None,443):
        raise ValueError('Only observed public HTTPS application destinations are allowed')
    return url


def guard_employer_navigation(route):
    if route.request.is_navigation_request():
        try:
            destination(route.request.url)
        except ValueError:
            route.abort()
            return
    route.fallback()


def application_entry(label, job_title=None):
    # Decorative arrows and metadata below a role heading are not part of its title.
    lines=[line.strip(' \t→↗➜›»') for line in label.splitlines() if line.strip(' \t→↗➜›»')]
    clean=' '.join(lines)
    return bool(re.fullmatch(r'apply(?: now| for this job| on company website| manually)?|application|start application|continue applying|explore open roles|view open (?:roles|positions)|see open (?:roles|positions)', clean, re.I) or
                job_title and lines and normalize(lines[0])==normalize(job_title))


def employer_handoff(observation, target, landed_url, job_url, application_url=None, job_title=None):
    """Bind an observed Apply transition, not a hardcoded ATS hostname.

    The final submission still requires the employer/role and filled-form checks.
    Merely navigating elsewhere or clicking a non-application link cannot bind it.
    """
    if same_job(landed_url, observation['url']): return None
    if not (same_job(observation['url'], job_url) or
            application_url and same_job(observation['url'], application_url)):
        raise ValueError('Employer handoff did not originate at the saved job')
    if not application_entry(target['label'], job_title):
        return None
    return destination(landed_url)


COVER_LABEL = re.compile(r'cover[\s_-]*letter', re.I)


def required_control(control):
    return control['required'] or control['label'].rstrip().endswith('*')


def screening_questions(controls):
    """Required field labels need not be phrased as questions."""
    contact = re.compile(r'^(?:(?:first|last|full|given|family) name|name|e-?mail(?: address)?|phone(?: number)?|mobile(?: number)?|telephone|location(?: \(city\))?|city|state(?:/province)?|country|(?:street )?address(?: line [12])?|zip(?: code)?|postal(?: code)?|linkedin(?: profile| url)?|phone country code)$', re.I)
    return list(dict.fromkeys(c['label'] for c in controls
        if (c['tag'] in ('input','textarea','select') or c['type']=='radio')
        and c['type'] not in ('file','hidden','submit','button','checkbox')
        and not (c['type']=='radio' and re.search(r'\.(?:pdf|docx?)$',c['label'].strip(),re.I))
        and (c['required'] or c['label'].rstrip().endswith('*'))
        and c['label'].strip() and not contact.fullmatch(c['label'].strip().rstrip('* ').strip())))


def assert_no_upload_error(page,element=None):
    text=element.evaluate("e => (e.closest('[role=group]')||document.body).innerText") if element else page.evaluate("() => document.body.innerText")
    if re.search(r"upload (?:didn't finish|failed)|failed to upload|could not upload|error uploading",text,re.I):
        raise ValueError('The application reports an upload failure; a visible filename is not proof of attachment')


def pending_document_action(controls,steps,letter_required):
    for action,done,pattern in [('upload_resume',('upload_resume','reuse_resume'),r'resume|cv'),('upload_cover_letter',('upload_cover_letter','reuse_cover_letter'),COVER_LABEL.pattern)]:
        if action=='upload_cover_letter' and not letter_required:continue
        if any(s['action'] in done for s in steps):continue
        targets=[c for c in controls if c['type']=='file' and re.search(pattern,c['label'],re.I) and not c.get('disabled')]
        if len(targets)==1:return {'action':action,'target':targets[0]['index'],'reason':'Attach the selected document to its uniquely identified upload field and verify completion.'}
    return None


def guard_navigation_cycle(visits, observation, action):
    if action.get('action') not in ('click','open'): return
    key=hashlib.sha256(json.dumps([observation['url'],observation.get('text',''),
        observation['controls'],action['action'],action.get('target')],sort_keys=True).encode()).hexdigest()
    visits[key]=visits.get(key,0)+1
    if visits[key]>2:
        raise BrowserStop('Repeated navigation cycle without progress; inspect the saved page and action trace')


def submission_api_summary(body):
    """Bounded GraphQL result metadata; never retain applicant data or tokens."""
    result=[]
    def walk(value,path,depth):
        if depth>5 or len(result)>=20:return
        if isinstance(value,dict):
            status={k:v for k,v in value.items() if
                    (k=='__typename' and isinstance(v,str) and re.fullmatch(r'[A-Za-z0-9_]{1,120}',v)) or
                    (k in ('success','isSuccess') and isinstance(v,bool))}
            if status:result.append({'path':path,**status})
            for key,child in value.items():
                if re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,100}',str(key)) and isinstance(child,(dict,list)):
                    walk(child,path+'.'+str(key),depth+1)
        elif isinstance(value,list):
            for child in value[:5]:walk(child,path+'[]',depth+1)
    walk(body,'response',0)
    return result


def validate_action(action, observation, profile, job_title=None):
    kind=action.get('action')
    if kind not in ('open','click','fill','upload_resume','upload_cover_letter','select','uncheck_follow','answer_question','finish'): raise ValueError('Malformed action: choose one supported action')
    if kind=='finish': return None
    target=next((c for c in observation['controls'] if c['index']==action.get('target')),None)
    if target is None and kind=='select' and action.get('profile_key')=='phone_country_code' and 'target' not in action:
        candidates=[c for c in observation['controls'] if c['tag']=='select' and re.search(r'phone.*country|country.*code',c['label'],re.I) and not c.get('disabled')]
        if len(candidates)==1: target=candidates[0]
    if not target or target.get('disabled'): raise ValueError('Target absent or disabled; supply the control index as target')
    if kind=='upload_resume' and target['type']=='file' and not target['label'].strip():
        buttons=[c for c in observation['controls'] if c['tag']=='button' and re.fullmatch(r'upload (?:resume|cv)',c['label'],re.I) and not c.get('disabled')]
        if len(buttons)==1: target=buttons[0]
    label=target['label'].strip()
    if kind in ('open','click'):
        if re.search(r'submit|send|finish|complete application|agree|accept|sign.?in|log.?in|register|create account',label,re.I):
            raise ValueError('Submission, consent and authentication controls are unavailable')
        if label.casefold() in ('apply', 'apply now', 'apply for this job') and (target.get('form_associated') or
                (urlsplit(observation['url']).hostname == 'ats.rippling.com' and not target.get('href')) or
                any(c.get('type') == 'file' for c in observation['controls'])):
            raise ValueError('Final application controls require human approval')
        cookie_decline = bool(re.search(r'cookies?',observation.get('text',''),re.I) and (label.casefold() in ('decline','reject all','reject all cookies','only necessary cookies') or observation.get('dialog_active') and label.casefold()=='close'))
        if not cookie_decline and not application_entry(label,job_title) and not re.fullmatch(r'(?:autofill with resume|back|next|continue|review(?: application)?)',label,re.I):
            raise ValueError('Only explicit application entry or progression controls may be used')
        if target.get('type')=='submit' and not (cookie_decline and target.get('form_associated') is False): raise ValueError('Native form submission requires human approval')
        if kind=='open': destination(target.get('href') or '')
    elif kind=='fill':
        key=action.get('profile_key')
        patterns={'first_name':r'first|given','last_name':r'last|family|surname','full_name':r'^(?:full )?name\W*$',
                  'email':r'e.?mail','phone':r'phone|mobile|telephone','location':r'location|residence','street_address':r'^(?:street )?address(?: line 1)?\W*$','city':r'^city\W*$','state':r'^state(?:/province)?\W*$','postal_code':r'zip|postal','linkedin_url':r'^linkedin(?:.*profile|.*url)?\W*$','country':r'^country\W*$'}
        if key not in patterns or not profile.get(key): raise ValueError('Verified answer unavailable')
        if target['tag'] not in ('input','textarea') or target['type'] not in ('text','email','tel','url',''): raise ValueError('Unsupported field type')
        if not re.search(patterns[key],label,re.I): raise ValueError('Field label does not match the verified answer')
    elif kind=='answer_question':
        verified_answer(target,profile)
    elif kind=='select':
        if action.get('profile_key')=='country':
            if target['tag']=='select':
                country_profile_option(target,profile)
                return target
            if not (urlsplit(observation['url']).hostname=='jobs.gem.com' and target['type']=='checkbox' and
                    'where are you based?' in observation.get('text','').casefold() and
                    normalize(profile.get('country',''))=='united states' and normalize(label)=='us'):
                raise ValueError('Not the verified country choice on the location question')
        else:
            if action.get('profile_key')!='phone_country_code': raise ValueError('Only verified country selections are supported')
            if target.get('role')=='combobox' and normalize(target['label'])=='country':
                if not profile.get('phone_country') or not profile.get('phone_country_code'): raise ValueError('Verified phone country and code required')
            else: country_option(target,profile)
    elif kind=='uncheck_follow':
        if target['type']!='checkbox' or not re.match(r'^follow\b',label,re.I): raise ValueError('Only the optional Follow checkbox may be unchecked')
    elif kind=='upload_cover_letter':
        if not (target['type']=='file' and COVER_LABEL.search(label) or target['tag']=='button' and re.fullmatch(r'upload cover letter',label,re.I)): raise ValueError('Not an identified cover-letter upload')
    elif kind=='upload_resume':
        if not (target['type']=='file' and re.search(r'resume|cv',label,re.I) or target['tag']=='button' and re.fullmatch(r'upload (?:resume|cv)',label,re.I)): raise ValueError('Not an identified resume upload')
    else: raise ValueError('Unsupported action')
    return target


def verified_answer(target, profile):
    matches=[(q,a) for q,a in profile.get('answers',{}).items() if normalize(q)==normalize(target['label'])]
    if not matches or len({normalize(a) for _,a in matches})!=1: raise ValueError('No exact evidence-backed answer for this question')
    q,answer=matches[0]
    if target['type']=='radio':
        if normalize(target.get('option_label',''))!=normalize(answer): raise ValueError('Radio option does not match the supported answer')
    elif target['tag']=='select':
        options=target.get('options',[])
        selected=[o['value'] for o in options if normalize(o['label'])==normalize(answer)]
        if len(selected)!=1 or not selected[0] or sum(o['value']==selected[0] for o in options)!=1:
            raise ValueError('No unique supported dropdown option')
    elif target['tag'] not in ('input','textarea') or target['type'] not in ('text','number','textarea',''):
        raise ValueError('Unsupported question field')
    return q,answer


def country_profile_option(target,profile):
    if target['tag']!='select' or normalize(target['label'])!='country':
        raise ValueError('Not a country dropdown')
    options=[o for o in target.get('options',[]) if o.get('value') and normalize(o['label'])==normalize(profile.get('country',''))]
    if len(options)!=1: raise ValueError('No unique option matches the verified country')
    return options[0]['value']


def country_option(target,profile):
    if target['tag']!='select' or not re.search(r'phone.*country|country.*code',target['label'],re.I):
        raise ValueError('Not a phone-country dropdown')
    country=profile.get('phone_country','').casefold();code=profile.get('phone_country_code','')
    if not country or not code: raise ValueError('Verified phone country and code required')
    matches=[o for o in target.get('options',[]) if country in o['label'].casefold() and re.search(re.escape(code)+r'(?!\d)',o['label'])]
    if len(matches)!=1: raise ValueError('No unique option matches the verified country and calling code')
    return matches[0]['value']



def required_handoff(observation):
    text = observation['text']
    code_field = any(c.get('autocomplete') == 'one-time-code' or
                     re.search(r'(verification|security|one.time) code', c.get('label',''), re.I)
                     for c in observation['controls'] if c.get('tag') == 'input')
    if code_field or verification_required(text) or observation.get('human_verification') or re.search(r'captcha', text, re.I):
        return {'status':'verification_required', 'blocker_code':'human_verification',
                'reason':'Complete employer verification yourself.', 'missing_details':[]}
    if observation.get('account_required') or re.search(
            r'(?:sign in|log in|create an account) to (?:apply|continue)|^(?:create (?:an? |your )?account|sign in|log in)$',
            text, re.I | re.M):
        return {'status':'blocked', 'blocker_code':'account_required',
                'reason':'Employer account or login requires your attention.', 'missing_details':[]}


def inspect_review(page, observation, job, profile, original, steps, application_url, required_cover):
    if observation['validation_errors'] or observation['pending_uploads']:
        raise ValueError('Resolve form errors and pending uploads before review')
    review = {**observation, 'text':page.inner_text('body')}
    if required_cover and (not any(s['action'] in ('upload_cover_letter','reuse_cover_letter') for s in steps)
                           or required_cover['filename'] not in review['text']):
        raise ValueError('Selected cover letter is missing')
    fields = read_field_values(page, observation)
    target = review_submit_target(review, job, profile, original, steps, application_url, fields)
    if target and page.evaluate("()=>[...document.querySelectorAll('input,select,textarea')].some(e=>e.willValidate&&!e.validity.valid)"):
        raise ValueError('The employer form still has invalid fields')
    return review, fields, target


def submit_approved_application(store, scope, job_id, app_id, draft_version):
    from playwright.sync_api import sync_playwright

    draft = current_draft(store, scope, job_id, app_id)
    approval = approval_for(store, scope, draft)
    if not approval or approval['draft_version'] != draft_version:
        raise ValueError('This application needs current human approval')
    from .deck_browser import submit_enabled
    if not submit_enabled():
        raise ValueError('DRY RUN — submit disabled')
    with _locked(store) as root, sync_playwright() as playwright:
        connection = _connection(root)
        if draft['browser_pid'] != connection['pid']:
            raise ValueError('Prepare the form again in the current browser session')
        browser = playwright.chromium.connect_over_cdp(connection['endpoint'], timeout=10000, no_defaults=True)
        application_url = destination(draft['page_url'])
        context = browser.contexts[0]
        tabs = [p for p in context.pages if p.url == application_url]
        if len(tabs) != 1:
            raise ValueError('The reviewed employer form must be open in exactly one tab')
        page = tabs[0]
        job = store.get(scope, 'job', job_id)
        store.assert_job_usable(scope, job)
        app = store.get(scope, 'application', app_id)
        profile = {**app['profile'], 'answers':draft['answers']}
        steps = draft['steps'].copy()
        rid = draft['run_id']
        observation = inspect_application(page, OBSERVE)
        handoff = required_handoff(observation)
        if handoff:
            raise ValueError(handoff['reason'])
        assert_no_upload_error(page)
        required_cover = None
        if packet := draft.get('ats_packet'):
            fields, observed, target = inspect_ats_review(page, packet, job, profile, steps, observation)
            if observed != packet['observed_fields']:
                raise ValueError('Employer controls changed since review')
        else:
            policy = get_policy(store, scope)
            if policy.mode == 'legacy':
                cover = cover_letter_artifact(store,scope,job_id,draft['writing_run_id'],app['base_resume']['source_id']) if draft['writing_run_id'] else None
            else:
                cover = selected_pdf(store, policy, job) if draft.get('cover_letter_sha256') else None
            required_cover = cover if any(s['action'] in ('upload_cover_letter','reuse_cover_letter') for s in steps) else None
            _, fields, target = inspect_review(page, observation, job, profile, app['base_resume']['original_file'],
                                               steps, application_url, required_cover)
        if fields != draft['fields'] or not target or page.url != application_url:
            raise ValueError('Employer form changed. Prepare it again before approval.')
        control = element_at(page, target['index'])
        if not claim_approved_attempt(store, scope, job_id, app_id, draft_version):
            raise ValueError('The approval changed or a submission has already been attempted')
        store.event(scope,rid,'submission_attempted',{'application_id':app_id,'job_id':job_id,
                    'submission_authorized':True,'approved_at':approval['approved_at']})
        dispatched_at = None
        try:
            def submission_response(response):
                if response.request.method=='POST':
                    parsed=urlsplit(response.url)
                    detail={'method':'POST','host':parsed.hostname,'path':parsed.path,'status':response.status}
                    # HTTP 200 can contain a GraphQL application error.
                    # Record only error diagnostics, never request bodies,
                    # headers, cookies, or the full API response.
                    if parsed.hostname==urlsplit(page.url).hostname and 'json' in response.headers.get('content-type',''):
                        try:
                            body=response.json()
                            detail['result_types']=submission_api_summary(body)
                            request_data=response.request.post_data_json
                            if isinstance(request_data,dict) and re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,100}',str(request_data.get('operationName',''))):
                                detail['operation']=request_data['operationName']
                            if isinstance(body,dict) and isinstance(body.get('errors'),list):
                                detail['errors']=[{'message':str(e.get('message',''))[:500],'code':str((e.get('extensions') or {}).get('code',''))[:100]} for e in body['errors'][:5] if isinstance(e,dict)]
                        except Exception: pass
                    store.event(scope,rid,'submission_network_response',detail)
            page.on('response',submission_response)
            context.route('**/*', guard_employer_navigation)
            try:
                mark_submission_phase(store,scope,app_id,rid,'dispatching')
                page.evaluate('window.__careerSubmitOnce=true')
                click_started = now()
                control.click(timeout=8000)
                dispatched_at = click_started
                steps.append({'action':'submit_application','label':target['label']})
                for _ in range(30):
                    destination(page.url)
                    result=page.evaluate(OBSERVE)
                    result['text']=page.inner_text('body')
                    handoff = required_handoff(result)
                    if handoff:
                        mark_submission_phase(store,scope,app_id,rid,'verification_pending')
                        store.event(scope,rid,'submission_verification_required',{
                            'application_id':app_id, 'kind':handoff['blocker_code'], 'message':handoff['reason']})
                        break
                    if confirmation(result['text'],job['company'],page.url,application_url):
                        record_confirmed_submission(store,scope,app_id,rid,result['text'],page.url,job['company'])
                        store.event(scope,rid,'submission_confirmed',{'application_id':app_id,'observation':result})
                        break
                    page.wait_for_timeout(1000)
                else:
                    store.event(scope,rid,'submission_unconfirmed_observation',{'url':result['url'],'title':result.get('title'),'text':result['text'][:12000],'required_unfilled':[c['label'] for c in result['controls'] if c['required'] and not c['filled'] and c['type']!='radio']})
                    mark_submission_phase(store,scope,app_id,rid,'uncertain')
            finally:
                context.unroute('**/*', guard_employer_navigation)
                page.remove_listener('response',submission_response)
                if page.url == application_url:
                    page.evaluate('window.__careerSubmitOnce=false')
        except Exception as exc:
            store.event(scope,rid,'submission_error',{'message':str(exc)[:300]})
        phase = store.get(scope, 'submission_attempt', app_id)['status']
        submission_confirmed = phase == 'confirmed'
        status, reason = {
            'confirmed': ('submitted', 'Employer confirmed application sent'),
            'verification_pending': ('verification_required', 'Complete employer verification yourself.'),
        }.get(phase, ('submission_uncertain', 'Inspect the employer response to reconcile this attempt.'))
        save_review_receipt(store, scope, draft, approval, page, status, reason, dispatched_at, required_cover)
        report = dict(status=status, reason=reason, missing_details=[], submitted=submission_confirmed,
                      submission_attempted=True, steps=steps)
        report.update(classify_report(report))
        previous = store.get_run(scope, rid)
        report = {**previous.get('report',{}), **report}
        remember_application(store,scope,rid,job_id,report)
        store.finish(scope,rid,'completed' if submission_confirmed else 'partial', {
            'report':report,'summary':report['reason'],
            'evaluation':{**previous.get('evaluation',{}),'submission':report['status'],'completion':report['status']}})
        store.event(scope,rid,'submission_result',report)
        return report


def execute_application(store,scope,job_id,*,provider_factory=create_provider,max_turns=12,max_seconds=300,restart=False,application_url=None,writing_run_id=None,journey_id=None,materials_snapshot=None):
    job=store.get(scope,'job',job_id)
    if not job: raise ValueError('Saved job not found')
    store.assert_job_usable(scope,job)
    url=destination(job['url'])
    posting = parse_posting(url, board=job.get('board_token') or job.get('board') or '', saved_id=job_id)
    if not application_url and urlsplit(url).hostname in ('jobs.ashbyhq.com','job-boards.greenhouse.io','boards.greenhouse.io','jobs.gem.com','workiva.wd503.myworkdayjobs.com','ats.rippling.com','careers.wtwco.com','knexus.applicantpool.com','recruiting.ultipro.com'):
        application_url=url
    if application_url:
        application_url=destination(application_url)
        if not parse_posting(application_url) and urlsplit(application_url).hostname not in ('jobs.ashbyhq.com','job-boards.greenhouse.io','boards.greenhouse.io','jobs.gem.com','workiva.wd503.myworkdayjobs.com','ats.rippling.com','careers.wtwco.com','knexus.applicantpool.com','recruiting.ultipro.com'): raise ValueError('Unsupported verified employer destination')
    binding=store.get(scope,'application_destination',job_id) or {}
    if not application_url and binding.get('job_id') == job_id and binding.get('url'):
        application_url = destination(binding['url'])
    if not application_url and not posting and job.get('application_url'):
        # Discovery retains the source of an observed ATS link on the job itself.
        observed_url = job['application_url']
        if parse_posting(observed_url) and any(a.get('url') == observed_url and a.get('source') == 'observed_posting_destination'
                                               for a in job.get('source_aliases', [])):
            application_url = destination(observed_url)
            binding = {'job_id': job_id, 'url': application_url}
    if application_url and not same_job(application_url,url) and not (posting and parse_posting(application_url) == posting):
        if not (binding.get('job_id')==job_id and same_job(binding.get('url',''),application_url)):
            raise ValueError('External application URL requires an observed job-bound handoff')
    if application_url and not same_job(application_url, url):
        posting = parse_posting(application_url)
    start_url = posting.apply_url if posting else application_url or url
    docs = materials_snapshot.get('documents', []) if materials_snapshot is not None else store.all(scope, 'document')
    if posting and writing_run_id:
        writing = store.get_run(scope, writing_run_id) or {}
        report = writing.get('writing_report', {})
        source = (report.get('artifacts') or {}).get('source_resume') or (report.get('resume_base') or {}).get('source_id')
        docs = [d for d in docs if 'document:' + d['id'] == source]
    doc = next((d for d in docs if _original(store, d)), None)
    if not doc: raise ValueError('Upload the original resume first')
    if materials_snapshot is not None and store.get(scope,'document',doc['id']) != doc:
        current=store.get(scope,'document',doc['id'])
        if not current or current.get('text')!=doc.get('text') or _original(store,current)!=_original(store,doc): raise ValueError('Frozen original resume changed')
    writer_files = writing_attachments(store, scope, job_id, writing_run_id, doc['id']) if writing_run_id and posting else {}
    policy = get_policy(store, scope)
    if policy.mode == 'legacy':
        cover = writer_files.get('cover_letter') if posting else (
            cover_letter_artifact(store,scope,job_id,writing_run_id,doc['id']) if writing_run_id else None)
    else:
        cover = None
    app=prepare_application(store,scope,job_id,doc['id'])
    if app['job_id'] != job_id:
        raise ValueError('This posting belongs to another saved application')
    if store.get(scope,'submission_attempt',app['id']): return reconcile_application(store,scope,app['id'])
    app=refresh_application(store,scope,app['id'],app['version'],doc['id'])
    if app['missing_fields'] and not posting: raise ValueError('Missing application details: '+', '.join(app['missing_fields']))
    profile={**app['profile']}
    source_answers=answers_for_job(store,scope,job_id)
    profile['answers']=source_answers.copy()
    profile['full_name']=' '.join([profile['first_name'],profile['last_name']])
    tool=copy.deepcopy(TOOL);system=SYSTEM+'\nUse the named application capabilities. Each tool returns verified effects, missing fields and validation errors. A click with navigation_no_progress is not a completed step; use new evidence to recover, or report the concrete blocker. Do not repeat an unchanged failed action indefinitely.'
    if cover:
        system+='\nAn edited cover letter is provided for this exact job. Upload it with upload_cover_letter to an identified cover-letter input before submission. Do not substitute it for the original resume. If no cover-letter field is offered, continue with the original resume; do not invent an upload field. Report that the letter was not accepted by this form.\n'
    rid=ident();start=time.monotonic()

    payload={'mode':'anthropic','source':'employer_form','agent':'applying','result_type':'application',
        'harness_version':'application-review-v4','journey_id':journey_id,'job':job,'snapshot':{'document_id':doc['id'],'application_id':app['id'],'cover_letter':cover},
        'summary':'Preparing one application for human review','jobs':[]}
    with store.db() as db: db.execute('INSERT INTO runs VALUES (?,?,?,?,?)',(rid,scope,'running',json.dumps(payload),now()))
    if journey_id:
        journey=store.get(scope,'journey',journey_id)
        journey['run_ids']=list(dict.fromkeys([*journey.get('run_ids',[]),rid]))
        store.put(scope,'journey',journey_id,journey)
    report={'status':'blocked','reason':'Execution limit reached','missing_details':[]};steps=[]
    if application_url and same_job(binding.get('url',''),application_url): steps.append({'action':'employer_handoff','job_id':job_id,'url':application_url})
    store.event(scope,rid,'run_started',{'job_id':job_id,'application_id':app['id'],'max_turns':max_turns,'max_seconds':max_seconds,'submission_authorized':False})
    try:
        from .config import readiness
        from .harness_contracts import record_contract
        provider = judgment_provider = None
        if provider_factory is not create_provider or not posting or readiness()['ready']:
            model_key = 'CAREER_JUDGMENT_MODEL' if posting else 'CAREER_APPLICATION_MODEL'
            provider = provider_factory(store, scope, rid,
                **({'model_key': model_key} if provider_factory is create_provider else {}))
            if hasattr(provider, 'run_cap'):
                provider.run_cap = min(provider.run_cap, .25)
            judgment_provider = provider
            if not posting and provider_factory is create_provider:
                judgment_provider = provider_factory(store, scope, rid, model_key='CAREER_JUDGMENT_MODEL')
                if hasattr(provider, 'run_cap'):
                    judgment_provider.run_cap = provider.run_cap
        record_contract(store, scope, rid, 'applying', max_turns=max_turns, model=getattr(provider, 'model', 'deterministic'))
        from playwright.sync_api import sync_playwright
        with _locked(store) as root, sync_playwright() as p:
            connection=_connection(root)
            if connection.get('mode')!='headless': raise BrowserStop('Applications require background mode; start scripts/browser_session.py')
            browser=p.chromium.connect_over_cdp(connection['endpoint'],timeout=10000,no_defaults=True)
            context=browser.contexts[0]
            page=next((t for t in reversed(context.pages) if same_job(t.url,start_url)),None)
            checkpoint=store.get(scope,'application_checkpoint',app['id']) or {}
            if not posting and checkpoint and checkpoint.get('letter_revision') != policy.revision:
                restart = True
            if restart and page is not None:
                page.close()
                page=None
                store.event(scope,rid,'application_restarted',{'job_id':job_id,'new_page':True,'previous_page_closed':True})
            if restart:
                checkpoint = {}
            if not restart and checkpoint.get('resume_sha256')==_original(store,doc)['sha256'] and checkpoint.get('cover_letter_sha256')==(cover['sha256'] if cover else None) and checkpoint.get('browser_pid')==connection.get('pid'):
                resumed=next((t for t in reversed(context.pages) if t.url==checkpoint.get('page_url')),None)
                if resumed is not None and same_job(resumed.url,start_url):
                    page=resumed
                    steps.extend(x for x in checkpoint.get('steps',[]) if x.get('action') in ('contact_step_observed','employer_handoff'))
            reuse=page is not None
            if not reuse:
                page=context.new_page()
            store.event(scope,rid,'browser_session',{'reused_existing_job_tab':reuse,'searches':0})
            def record_upload_response(response):
                request=response.request
                try:
                    if request.frame.page!=page:return
                except Exception:return
                if request.method not in ('POST','PUT') or not re.search(r'upload|presign|attachment',urlsplit(response.url).path,re.I): return
                store.event(scope,rid,'upload_network_response',{'method':request.method,'host':urlsplit(response.url).hostname,'path':urlsplit(response.url).path,'status':response.status})
            context.on('response',record_upload_response)
            page.add_init_script("document.addEventListener('submit',e=>{if(!window.__careerSubmitOnce){e.preventDefault();e.stopImmediatePropagation();}},true)")
            context.route('**/*',guard_employer_navigation)
            try:
                if not reuse and not posting: page.goto(start_url,wait_until='domcontentloaded',timeout=25000)
                page.bring_to_front()  # Safe: this harness requires headless mode; activates only a virtual tab.
                messages=[];failures=0;last_outcome=None;assessed=set();judgments={};navigation_visits={}
                letter_field_seen=policy.mode == 'legacy' and checkpoint.get('cover_letter_field_seen', False)
                for turn in range(max_turns):
                    if time.monotonic()-start>max_seconds: break
                    if posting is None and application_url and same_job(application_url, page.url):
                        posting = parse_posting(page.url)
                        if posting and cover:
                            writer_files = {'cover_letter': cover}
                    if posting:
                        report = prepare_ats_page(store, scope, rid, app, job, doc, profile, source_answers, posting,
                            page, connection['pid'], steps, writer_files, writing_run_id, judgment_provider,
                            reader=read_form)
                        break
                    destination(page.url)
                    page.evaluate("() => { document.addEventListener('submit',e=>{if(!window.__careerSubmitOnce){e.preventDefault();e.stopImmediatePropagation();}},true); }")
                    observation=inspect_application(page,OBSERVE)
                    if not observation['controls']:
                        try: page.wait_for_function('() => ('+OBSERVE+')().controls.length>0',timeout=12000,polling=200)
                        except Exception: pass
                        observation=inspect_application(page,OBSERVE)
                    letter_controls = [c for c in observation['controls'] if COVER_LABEL.search(c['label'])]
                    if policy.mode == 'legacy':
                        letter_field_seen = letter_field_seen or bool(letter_controls)
                    else:
                        if get_policy(store, scope).revision != policy.revision:
                            raise ValueError('Cover letter settings changed. Prepare this form again.')
                        letter_field_seen = letter_field_seen or any(
                            c['type'] == 'file' and policy.wants(required_control(c)) for c in letter_controls)
                        if letter_field_seen and not cover:
                            cover = selected_pdf(store, policy, job)
                        profile['answers'] = {q: a for q, a in profile['answers'].items()
                                              if not COVER_LABEL.search(q)}
                        for c in letter_controls:
                            if (c['type'] in ('text', 'textarea') and policy.mode == 'text'
                                    and policy.wants(required_control(c))):
                                profile['answers'][c['label']] = policy.render(job)
                    letter_required = bool(cover and letter_field_seen)
                    handoff = required_handoff(observation)
                    if handoff:
                        report = handoff
                        break
                    if urlsplit(observation['url']).hostname=='signin-us.ultipro.com' and application_url and urlsplit(application_url).hostname=='recruiting.ultipro.com':
                        report={'status':'blocked','reason':'Employer account or sign-in required','missing_details':['Loftware / UKG account login']}
                        break
                    if not (same_job(observation['url'],job['url']) or application_url and same_job(observation['url'],application_url)):
                        store.event(scope,rid,'destination_mismatch',{'observed_url':observation['url'],'saved_job_url':job['url'],'bound_application_url':application_url})
                        raise ValueError('Current page is outside the authorized job destination')
                    if (application_url and urlsplit(page.url).hostname==urlsplit(application_url).hostname and any(re.fullmatch(r'(?:First |Full )?Name\W*',c['label'],re.I) for c in observation['controls']) and any(re.fullmatch(r'Email\W*',c['label'],re.I) for c in observation['controls'])) and not any(s['action']=='contact_step_observed' for s in steps):
                        steps.append({'action':'contact_step_observed','label':'Contact information: first application page'})
                    for control in observation['controls']:
                        if control['type']=='checkbox' and control.get('checked') and re.match(r'^follow\b',control['label'],re.I):
                            uncheck_follow(page,control)
                            verified=page.evaluate(OBSERVE)
                            current=next((c for c in verified['controls'] if c['index']==control['index'] and c['label']==control['label']),None)
                            if not current or current.get('checked'): raise BrowserStop('Could not verify Follow company is unchecked')
                            steps.append({'action':'uncheck_follow','label':control['label']})
                            store.event(scope,rid,'tool_result',{'tool':'uncheck_follow','verified_unchecked':True})
                            observation=verified
                    if 'greenhouse.io' in urlsplit(page.url).hostname and not any(x['action'] in ('upload_resume','reuse_resume') for x in steps):
                        original=_original(store,doc)
                        attached=page.locator('.file-upload__filename').all_inner_texts()
                        if original and any(original['storage_key'] in name for name in attached):
                            session_started=(root/'connection.json').stat().st_mtime
                            prior_upload=next((r for r in store.runs(scope) if r['id']!=rid and (r.get('snapshot') or {}).get('application_id')==app['id'] and (r.get('snapshot') or {}).get('document_id')==doc['id'] and r.get('report',{}).get('resume_uploaded_this_run') and r.get('report',{}).get('page_url')==page.url and datetime.fromisoformat(r['created_at']).timestamp()>=session_started),None)
                            if prior_upload:
                                steps.append({'action':'reuse_resume','label':'Original resume still attached','source_run_id':prior_upload['id'],'sha256':original['sha256']})
                                store.event(scope,rid,'attachment_reused',{'source_run_id':prior_upload['id'],'document_id':doc['id'],'sha256':original['sha256'],'browser_pid':connection['pid'],'same_browser_session':True})
                    if cover and letter_required and not any(s['action'] in ('upload_cover_letter','reuse_cover_letter') for s in steps):
                        attached=page.locator('.file-upload__filename').all_inner_texts()
                        if cover['filename'] in attached:
                            session_started=(root/'connection.json').stat().st_mtime
                            prior_letter=next((r for r in store.runs(scope) if r['id']!=rid and (r.get('snapshot') or {}).get('application_id')==app['id'] and ((r.get('snapshot') or {}).get('cover_letter') or {}).get('sha256')==cover['sha256'] and r.get('report',{}).get('cover_letter_uploaded_this_run') and r.get('report',{}).get('page_url')==page.url and datetime.fromisoformat(r['created_at']).timestamp()>=session_started),None)
                            if prior_letter:
                                steps.append({'action':'reuse_cover_letter','label':'Exact edited cover letter still attached','source_run_id':prior_letter['id'],'sha256':cover['sha256']})
                                store.event(scope,rid,'cover_letter_reused',{'source_run_id':prior_letter['id'],'sha256':cover['sha256'],'same_browser_session':True})
                    store.put(scope,'application_checkpoint',app['id'],{'job_id':job_id,'run_id':rid,'page_url':page.url,'resume_id':doc['id'],'resume_sha256':_original(store,doc)['sha256'],'cover_letter_sha256':cover['sha256'] if cover else None,'letter_revision':policy.revision,'cover_letter_field_seen':letter_field_seen,'steps':steps[-40:],'updated_at':now(),'restart':restart,'browser_pid':connection.get('pid')})
                    store.event(scope,rid,'browser_observation',observation)
                    store.event(scope,rid,'application_tool_result',{'tool':'inspect_application','state_id':observation['state_id'],'validation_errors':observation['validation_errors'],'missing_required':observation['missing_required'],'pending_uploads':observation['pending_uploads']})
                    privacy_approval=store.get(scope,'application_privacy_authorization',job_id)
                    if privacy_approval:
                        for control in observation['controls']:
                            if control.get('required') and control.get('role')=='combobox':
                                full_notice=element_at(page,control['index']).evaluate("e => [...e.labels || []].map(l=>l.innerText).join(' ')")
                                consent_answer=approved_privacy_answer(privacy_approval,job_id,page.url,full_notice)
                                if consent_answer:
                                    profile['answers'][control['label']]=consent_answer
                                    if not any(step['action']=='privacy_authorization_verified' for step in steps):
                                        steps.append({'action':'privacy_authorization_verified','label':'Exact required privacy notice authorized by user'})
                                        store.event(scope,rid,'privacy_authorization_verified',{'job_id':job_id,'notice_sha256':privacy_approval['notice_sha256'],'answer':consent_answer})
                    # Expose verification, not private contact values, so the model does not refill unchanged answers.
                    profile_corrections=[]
                    for c in observation['controls']:
                        key={'address':'street_address','city':'city','state':'state','zip code':'postal_code','postal code':'postal_code'}.get(c['label'].strip().rstrip('* ').casefold())
                        if key and profile.get(key) and c['tag']=='input' and c['type']=='text':
                            if normalize(element_at(page,c['index']).input_value()) != normalize(profile[key]):
                                profile_corrections.append({'target':c['index'],'label':c['label'],'profile_key':key})
                    for question,answer in optional_updates_answers(observation).items():
                        if question not in profile['answers']:
                            profile['answers'][question]=answer
                            judgments[question]={'question':question,'answer':answer,'status':'supported','source':'no_optional_contact_consent_policy','explanation':'Decline optional text-message consent; not a personal fact.'}
                            store.event(scope,rid,'optional_updates_declined',{'question':question,'answer':answer,'source':'no_optional_contact_consent_policy'})
                    confirmed_fields=[];pending_answer_targets=[]
                    for c in observation['controls']:
                        try:
                            q,a=verified_answer(c,profile)
                        except ValueError:
                            continue
                        control_locator=element_at(page,c['index'])
                        matches=normalize(c.get('selected_text',''))==normalize(a) if c.get('role')=='combobox' else (control_locator.get_attribute('aria-pressed')=='true' if c['tag']=='button' else control_locator.is_checked()) if c['type']=='radio' else control_locator.input_value()==a if c['tag']!='select' else False
                        if matches: confirmed_fields.append({'question':q,'answer':a,'verified_on_page':True})
                        else: pending_answer_targets.append({'target':c['index'],'question':c['label'],'answer':a})
                    questions=screening_questions(observation['controls'])
                    if policy.mode != 'legacy':
                        questions = [q for q in questions if not COVER_LABEL.search(q)]
                    for q in questions:
                        if q not in profile['answers']:
                            equivalent=confirmed_equivalent(profile,q,job)
                            if equivalent:
                                original_question,answer=equivalent;profile['answers'][q]=answer
                                store.event(scope,rid,'confirmed_answer_reused',{'question':q,'source_question':original_question,'answer':answer,'method':'explicit_equivalent_question_mapping'})
                    known={normalize(q) for q in profile.get('answers',{})}
                    unknown=[q for q in questions if normalize(q) not in known and normalize(q) not in assessed]
                    uploads_pending = not any(s['action'] in ('upload_resume','reuse_resume') for s in steps) or bool(letter_required and not any(s['action'] in ('upload_cover_letter','reuse_cover_letter') for s in steps))
                    if unknown and not uploads_pending:
                        offered=screening_options(page,observation,unknown)
                        store.event(scope,rid,'screening_options_read',{'options':offered})
                        for judgment in assess_questions(store,scope,rid,judgment_provider,doc,unknown,job_id=job_id,question_options=offered,job_context=application_job_context(job),cover_letter=(next((r for r in store.runs(scope) if r['id']==writing_run_id),{}).get('writing_report',{}).get('cover_letter_text') if writing_run_id and policy.mode == 'legacy' else None)):
                            q=judgment['question'];assessed.add(normalize(q));judgments[q]=judgment
                            if judgment['status']=='supported': profile['answers'][q]=judgment['answer']
                    pending=[j for q,j in judgments.items() if q in questions and j['status']=='ask_user']
                    if pending:
                        report={'status':'blocked','reason':'Resume and memory did not establish all screening answers',
                            'missing_details':[j['plain_question'] for j in pending],'answer_assessments':pending}
                        break
                    submission_readiness={'ready':False}
                    try:
                        review, fields, target = inspect_review(page, observation, job, profile, doc['original_file'],
                                                              steps, application_url, cover if letter_required else None)
                        if target and not profile_corrections and not pending_answer_targets:
                            save_review(store, scope, app, page_url=review['url'], fields=fields,
                                        answers=profile['answers'], source_answers=source_answers, judgments=judgments,
                                        cover=cover,
                                        steps=steps, run_id=rid,
                                        letter_revision=policy.revision,
                                        browser_pid=connection['pid'])
                            report={'status':'ready_for_review','reason':'Review this application in Applications.',
                                    'missing_details':[]}
                            break
                    except ValueError as exc:
                        submission_readiness['reason']=str(exc)
                    letter_target = None
                    visible_answers = profile['answers']
                    if policy.mode != 'legacy':
                        visible_answers = {q: a for q, a in visible_answers.items() if not COVER_LABEL.search(q)}
                        confirmed_fields = [f for f in confirmed_fields if not COVER_LABEL.search(f['question'])]
                        letter_target = next((a for a in pending_answer_targets if COVER_LABEL.search(a['question'])), None)
                        pending_answer_targets = [a for a in pending_answer_targets if not COVER_LABEL.search(a['question'])]
                    messages=[{'role':'user','content':json.dumps({'submission_authorized':False,'submission_readiness':submission_readiness,'profile_fields_to_correct':profile_corrections,'supported_answer_targets':pending_answer_targets,'job':{'title':job['title'],'company':job['company']},'available_profile_keys':[k for k,v in profile.items() if v], 'verified_question_answers':{q:a for q,a in visible_answers.items() if normalize(q) in {normalize(c['label']) for c in observation['controls']}},'answer_assessments':judgments,'answers_already_verified_on_page':confirmed_fields,'original_resume_available':True,'cover_letter_available':bool(cover and policy.mode == 'legacy'),'next_priority':'Upload supplied documents before assessing screening questions' if uploads_pending else 'Complete supported answers','page':observation,'turns_remaining':max_turns-turn,'verified_phone_country':profile.get('phone_country'),'verified_phone_country_code':profile.get('phone_country_code'),'completed_actions':steps[-15:],'previous_outcome':last_outcome})}]
                    turn_tool=copy.deepcopy(tool)
                    if pending_answer_targets and not uploads_pending and not letter_target:
                        turn_tool['input_schema']['properties']['action']['enum']=['answer_question','finish']
                        turn_tool['input_schema']['properties']['target']['enum']=[x['target'] for x in pending_answer_targets]+[-1]
                        turn_tool['description']='Complete one of supported_answer_targets using its exact target index, or stop with a concrete blocker.'
                    missing_required=any(c['required'] and not c['filled'] and c['type'] not in ('radio','file') for c in observation['controls'])
                    radio_groups={c.get('name') or c['label'] for c in observation['controls'] if c['type']=='radio' and c['required']}
                    missing_required=missing_required or any(not any(c['type']=='radio' and (c.get('name') or c['label'])==g and c['checked'] for c in observation['controls']) for g in radio_groups)
                    review_control=next((c for c in observation['controls'] if c['label'].casefold() in ('review','review application') and not c['disabled']),None) if not uploads_pending and not pending_answer_targets and not missing_required else None
                    document_action=pending_document_action(observation['controls'],steps,letter_required)
                    automatic_action = None
                    if document_action:
                        automatic_action=document_action
                    elif letter_target:
                        automatic_action = {'action': 'answer_question', 'target': letter_target['target'],
                                            'reason': 'Enter the saved cover letter.'}
                    elif pending_answer_targets and not uploads_pending:
                        automatic_action={'action':'answer_question','target':pending_answer_targets[0]['target'],'reason':'Enter the exact evidence-backed answer at its validated field/option.'}
                    elif review_control:
                        automatic_action={'action':'click','target':review_control['index'],'reason':'All observed required answers and supplied documents are complete; open final review.'}
                    allowed = turn_tool['input_schema']['properties']['action']['enum']
                    if policy.mode != 'legacy' and not automatic_action and 'upload_cover_letter' in allowed:
                        allowed.remove('upload_cover_letter')
                    offered_tools=model_tools(turn_tool)
                    if automatic_action:
                        from types import SimpleNamespace
                        reply=SimpleNamespace(call_id=None,blocks=[{'type':'tool_use','id':'workflow-'+ident(),'name':tool_name(automatic_action['action']),'input':automatic_action}])
                        store.event(scope,rid,'workflow_action',{'step':turn+1,'source':'validated_application_state','action':automatic_action})
                    else:
                        reply=provider.generate(messages,offered_tools,system,stage='application_navigation',output_limit=1500)
                        store.event(scope,rid,'model_turn',{'step':turn+1,'call_id':reply.call_id})
                    messages.append({'role':'assistant','content':reply.blocks})
                    calls=[b for b in reply.blocks if b.get('type')=='tool_use']
                    if len(calls)!=1: report={'status':'blocked','reason':'Expected one browser action per observation','missing_details':[]};break
                    call=calls[0];action=checked_tool_action(call,offered_tools);store.event(scope,rid,'tool_started',{'tool':tool_name(action.get('action')),'arguments':action,'tool_call_id':call['id']})
                    guard_navigation_cycle(navigation_visits,observation,action)
                    if action.get('action')=='finish':
                        report={'status':'blocked','reason':action.get('reason','Stopped without an explanation'),
                                'missing_details':action.get('missing_details',[]),'lesson':action.get('lesson','')}
                        if action.get('status')=='ready_for_review':
                            report.update(status='blocked',reason=submission_readiness.get('reason','Final form checks are incomplete'))
                        break
                    try:
                        target=validate_action(action,observation,profile,job['title'])
                        fresh=page.evaluate(OBSERVE)
                        current=next((c for c in fresh['controls'] if c['index']==target['index']),None)
                        if fresh['url']!=observation['url'] or current!=target: raise ValueError('Target changed; observe again before acting')
                        if action['action'] in ('open','click') and target.get('href'):
                            destination(target['href'])
                        if action['action']=='click' and re.fullmatch(r'next|continue|review(?: application)?',target['label'],re.I):
                            resume_controls=[c for c in observation['controls'] if c['type']=='file' and re.search(r'resume|cv',c['label'],re.I)]
                            if resume_controls and not any(s['action'] in ('upload_resume','reuse_resume') for s in steps):
                                raise ValueError('Upload the original resume with upload_resume before advancing; an existing filename does not verify file identity')
                        locator=element_at(page,target['index'])
                        kind=action['action']
                        if kind=='open':
                            if not (same_job(observation['url'],job['url']) or application_url and same_job(observation['url'],application_url)): raise ValueError('Application entry must originate at the saved job or its observed employer destination')
                            page.goto(destination(target['href']),wait_until='domcontentloaded',timeout=25000)
                            handoff=employer_handoff(observation,target,page.url,job['url'],application_url,job['title'])
                            if handoff:
                                application_url=handoff
                                binding={'job_id':job_id,'url':application_url,'source_url':observation['url'],'run_id':rid}
                                store.put(scope,'application_destination',job_id,binding)
                                steps.append({'action':'employer_handoff',**binding})
                        elif kind=='click':
                            before=list(context.pages)
                            locator.click(timeout=8000,force=True)
                            page.wait_for_timeout(500)
                            opened=[tab for tab in context.pages if tab not in before]
                            if opened:
                                page=opened[-1];page.bring_to_front()
                                if page.url=='about:blank': page.wait_for_url('https://**',timeout=15000)
                                page.wait_for_load_state('domcontentloaded',timeout=15000)
                            page.wait_for_timeout(2000)
                            handoff=employer_handoff(observation,target,page.url,job['url'],application_url,job['title'])
                            if handoff:
                                application_url=handoff
                                binding={'job_id':job_id,'url':application_url,'source_url':observation['url'],'run_id':rid}
                                store.put(scope,'application_destination',job_id,binding)
                                steps.append({'action':'employer_handoff',**binding})
                                store.event(scope,rid,'employer_handoff',{'url':application_url})
                        elif kind=='fill':
                            if target.get('role')=='combobox': fill_combobox(page,target,profile[action['profile_key']],profile.get('phone_country_code') if action['profile_key']=='country' else None)
                            else:
                                fill_verified_field(locator,profile[action['profile_key']])
                        elif kind=='answer_question':
                            question,answer=verified_answer(target,profile)
                            if target.get('role')=='combobox': fill_combobox(page,target,answer)
                            elif target['type']=='radio':
                                if target['tag']=='button':
                                    locator.click(timeout=5000)
                                elif not locator.is_checked():
                                    label_id=locator.get_attribute('id')
                                    labels=page.locator('label[for='+json.dumps(label_id)+']') if label_id else None
                                    if label_id and labels.count()==1: labels.click(timeout=5000,force=True)
                                    else: locator.set_checked(True,timeout=5000)
                                if not checked_state(page,target): raise ValueError('Radio answer did not persist')
                            elif target['tag']=='select':
                                option=next(o for o in target['options'] if normalize(o['label'])==normalize(answer))
                                locator.select_option(option['value'],timeout=5000)
                                if locator.input_value()!=option['value']: raise ValueError('Dropdown answer did not persist')
                            else:
                                locator.fill(answer,timeout=5000)
                                if locator.input_value()!=answer: raise ValueError('Answer did not persist')
                            store.event(scope,rid,'verified_answer_used',{'question':question,'answer':answer,'source':'no_optional_contact_consent_policy' if judgments.get(question,{}).get('source')=='no_optional_contact_consent_policy' else 'model_judgment' if question in judgments else 'user-confirmed application profile','explanation':action.get('reason','')})
                        elif kind=='select':
                            if action.get('profile_key')=='phone_country_code' and target.get('role')=='combobox':
                                fill_combobox(page,target,profile['phone_country'],profile['phone_country_code'])
                            elif action.get('profile_key')=='country' and target['tag']=='select':
                                value=country_profile_option(target,profile)
                                locator.select_option(value,timeout=5000)
                                if locator.input_value()!=value: raise ValueError('Country selection did not persist')
                            elif action.get('profile_key')=='country':
                                if not locator.is_checked():
                                    label_id=locator.get_attribute('id')
                                    labels=page.locator('label[for='+json.dumps(label_id)+']') if label_id else None
                                    if labels is not None and labels.count()==1: labels.click(timeout=5000,force=True)
                                    else: locator.set_checked(True,timeout=5000,force=True)
                                if not checked_state(page,target): raise ValueError('Country choice did not persist')
                            else: select_verified_option(locator,country_option(target,profile))
                        elif kind=='uncheck_follow': uncheck_follow(page,target)
                        elif kind=='upload_cover_letter':
                            if not cover: raise ValueError('No cover letter selected for this run')
                            if policy.mode == 'legacy':
                                verified=cover_letter_artifact(store,scope,job_id,writing_run_id,doc['id'])
                            else:
                                if (policy.revision != get_policy(store, scope).revision or target['type'] != 'file'
                                        or not policy.wants(required_control(target))):
                                    raise ValueError('Cover letter not selected for this field')
                                verified = cover
                                if hashlib.sha256(Path(verified['path']).read_bytes()).hexdigest() != verified['sha256']:
                                    raise ValueError('Selected cover letter changed')
                            if target['type']=='file': locator.set_input_files(verified['path'],timeout=10000)
                            else:
                                with page.expect_file_chooser(timeout=8000) as chooser:
                                    locator.click(timeout=5000,force=True)
                                chooser.value.set_files(verified['path'],timeout=10000)
                            page.wait_for_function("name=>document.body.innerText.includes(name)",arg=verified['filename'],timeout=15000,polling=250)
                        elif kind=='upload_resume':
                            original=_original(store,doc)
                            if not original: raise ValueError('Resume original changed')
                            path=str(store.app_path.parent/'uploads'/original['storage_key'])
                            if target['type']=='file': locator.set_input_files(path,timeout=10000)
                            else:
                                with page.expect_file_chooser(timeout=8000) as chooser:
                                    locator.click(timeout=5000,force=True)
                                chooser.value.set_files(path,timeout=10000)
                            page.wait_for_function("name => [...document.querySelectorAll('.file-upload__filename')].some(e => e.innerText.trim()===name) || (!location.hostname.endsWith('greenhouse.io') && document.body.innerText.includes(name))",arg=original['storage_key'],timeout=15000,polling=250)
                        if kind in ('upload_resume','upload_cover_letter'):
                            wait_for_upload_acceptance(page,locator,verified['filename'] if kind=='upload_cover_letter' else original['storage_key'])
                            group=locator.evaluate_handle("e=>e.closest('[role=group][data-state]')").as_element()
                            if group:
                                page.wait_for_function("e=>!['uploading','pending'].includes(e.getAttribute('data-state'))",arg=group,timeout=20000,polling=250)
                            assert_no_upload_error(page,locator)
                            if kind=='upload_cover_letter':
                                store.event(scope,rid,'material_uploaded',{'kind':'cover_letter',**{k:v for k,v in verified.items() if k!='path'}})
                        steps.append({'action':kind,'label':target['label'],**({'profile_key':action['profile_key']} if kind=='fill' else {})})
                        after=inspect_application(page,OBSERVE)
                        outcome=post_action_result(observation,after,kind)
                        # Validation is recoverable and belongs in the next model observation.
                        failures=failures+1 if outcome['blocker_code']=='navigation_no_progress' else 0
                    except Exception as exc:
                        # A popup timeout can mean the click succeeded in the same tab.
                        if action.get('action')=='click' and type(exc).__name__=='TimeoutError':
                            outcome={'ok':False,'reason':'Click may have changed page without a popup; observe before retrying'}
                        else: outcome={'ok':False,'reason':str(exc)[:300]}
                        failures+=1
                    last_outcome=outcome
                    store.event(scope,rid,'tool_result',{'tool':tool_name(action.get('action')),'tool_call_id':call['id'],**outcome})
                    messages.append({'role':'user','content':[{'type':'tool_result','tool_use_id':call['id'],'content':json.dumps(outcome)}]})
                    if failures>=2: report={'status':'blocked','reason':'Repeated action failure without verified progress','blocker_code':outcome.get('blocker_code') or 'executor_blocked','missing_details':[]};break
                    time.sleep(2)
                report['page_url']=page.url
            finally:
                context.remove_listener('response',record_upload_response)
                context.unroute('**/*',guard_employer_navigation)
    except Exception as exc:
        report={'status':'blocked','reason':str(exc)[:500],'missing_details':[]}
        store.event(scope,rid,'application_error',{'type':type(exc).__name__,'reason':report['reason']})
    report.update(cover_letter_uploaded_this_run=any(s['action']=='upload_cover_letter' for s in steps),cover_letter_reused=any(s['action']=='reuse_cover_letter' for s in steps),writing_run_id=writing_run_id,submitted=False,submission_attempted=False,steps=steps,resume_uploaded_this_run=any(s['action']=='upload_resume' for s in steps),resume_reused=any(s['action']=='reuse_resume' for s in steps),follow_company_unchecked_this_run=any(s['action']=='uncheck_follow' for s in steps))
    report.update(classify_report(report))
    remember_application(store,scope,rid,job_id,report)
    if report.get('lesson'):
        store.put(scope,'procedure','proposal:'+rid,{'agent':'applying','text':report['lesson'],'source_id':rid,'status':'proposed','kind':'platform_lesson'})
    store.finish(scope,rid,'completed' if report['status'] in ('ready_for_review','submitted') else 'partial',{'report':report,'summary':report['reason'],
        'duration_ms':round((time.monotonic()-start)*1000),'evaluation':{'submission':'awaiting_human_approval','resume':('tailored_uploaded' if writer_files.get('resume') else 'original_uploaded') if report['resume_uploaded_this_run'] else 'verified_prior_upload_reused' if report.get('resume_reused') else 'not_uploaded_this_run','completion':report['status']}})
    store.event(scope,rid,'run_finished',{'report':report})
    return {'run_id':rid,'report':report,'cost':store.run_cost(scope,rid)}


def reconcile_application(store,scope,app_id):
    """Read an existing tab only; uncertain submissions never cause another click."""
    attempt=store.get(scope,'submission_attempt',app_id)
    if not attempt: raise ValueError('No prior submission to reconcile')
    status=attempt.get('status')
    if status!='confirmed':
        from playwright.sync_api import sync_playwright
        with _locked(store) as root,sync_playwright() as p:
            connection=_connection(root)
            if connection.get('mode')!='headless': raise ValueError('Background browser required')
            browser=p.chromium.connect_over_cdp(connection['endpoint'],no_defaults=True)
            expected=destination(attempt.get('application_url',''))
            for page in browser.contexts[0].pages:
                if urlsplit(page.url).hostname!=urlsplit(expected).hostname: continue
                status=reconcile_submission_observation(store,scope,app_id,page.inner_text('body'),page.url)
                if status in ('confirmed','verification_pending'): break
    previous=next((r.get('report',{}) for r in store.runs(scope) if r['id']==attempt['run_id']),{})
    report={**previous,'status':'submitted' if status=='confirmed' else 'verification_required' if status=='verification_pending' else 'submission_uncertain',
            'submitted':status=='confirmed','submission_attempted':True,'reason':'Read-only reconciliation of prior submission; no repeat submission', 'missing_details':[]}
    rid=attempt['run_id']
    store.finish(scope,rid,'completed' if status=='confirmed' else 'partial',{'report':report,'summary':report['reason']})
    return {'run_id':rid,'report':report,'cost':store.run_cost(scope,rid)}


def remember_application(store,scope,rid,job_id,report):
    try:
        store.episode(scope,rid,report['reason'],{'run_id':rid,'job_id':job_id,'status':report['status'],'report':report},agent='applying')
        from .consolidation import record_run_memory
        record_run_memory(store,scope,'applying',rid)
    except Exception as exc:
        store.event(scope,rid,'memory_compaction_error',{'agent':'applying','type':type(exc).__name__,'message':str(exc)[:300]})
