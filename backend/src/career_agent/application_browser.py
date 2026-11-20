"""Bounded Greenhouse form inspection/contact-and-PDF filling. Never submits.

The user supplies the employer URL, reviews the observed title and form, and
explicitly confirms identity before filling. These calls share discovery's browser
lock but not its LinkedIn search allowance. Tests use a fake session, never accounts.
"""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import re
import time
from urllib.parse import urlsplit, urlunsplit
from .applications import application_view
from .browser_source import _locked, _connection, BrowserStop
from .store import ident, now

HOSTS = {'boards.greenhouse.io', 'job-boards.greenhouse.io',
         'boards.eu.greenhouse.io', 'job-boards.eu.greenhouse.io'}
MAX_FIELDS = 100
SNAPSHOT = r'''() => {
 const visible = e => !!(e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden');
 const fields = [...document.querySelectorAll('input,select,textarea')].map((e,index) => ({
   index, id:e.id || '', name:e.name || '', type:(e.type || e.tagName).toLowerCase(),
   label:([...e.labels || []].map(l=>l.innerText).join(' ') || e.getAttribute('aria-label') || e.placeholder || e.name || '').trim().slice(0,500),
   required:e.required || e.getAttribute('aria-required') === 'true' || [...e.labels || []].some(l=>/\*/.test(l.innerText)), disabled:e.disabled,
   visible:visible(e), accept:e.accept || '',
   options:e.tagName === 'SELECT' ? [...e.options].map(o=>({value:o.value,label:o.label})).slice(0,100) : []
 })).filter(e=>e.type !== 'hidden' && !e.disabled && (e.visible || e.type === 'file'));
 const text = document.body?.innerText || '';
 return {title:document.querySelector('h1')?.innerText?.trim() || document.title,
   fields, challenge:/verify (?:that )?you are human|security verification|complete the security check|unusual traffic/i.test(text)
     || [...document.querySelectorAll('input[type=password]')].some(visible),
   closed:/no longer accepting applications|job (?:has been|was) removed|position has been filled/i.test(text),
   form_count:document.querySelectorAll('form').length};
}'''


def greenhouse_url(url):
    """Only individual job pages on fixed public Greenhouse hosts; no arbitrary URL."""
    try:
        parsed = urlsplit(url)
        if (parsed.scheme != 'https' or parsed.hostname not in HOSTS or parsed.username or parsed.password
            or parsed.port not in (None,443) or not re.fullmatch(r'/[A-Za-z0-9_-]+/jobs/[0-9]+/?', parsed.path)):
            raise ValueError()
        return urlunsplit(('https', parsed.hostname, parsed.path.rstrip('/'), '', ''))
    except (TypeError, ValueError):
        raise ValueError('Use an individual HTTPS Greenhouse employer job URL, such as https://job-boards.greenhouse.io/company/jobs/12345') from None


def application_url(url):
    """Supported direct employer forms; no arbitrary destinations."""
    try:
        p = urlsplit(url)
        if p.scheme != 'https' or p.username or p.password or p.port not in (None,443): raise ValueError()
        if p.hostname in HOSTS: return greenhouse_url(url)
        if p.hostname in {'jobs.lever.co','jobs.eu.lever.co'} and re.fullmatch(r'/[A-Za-z0-9_-]+/[A-Za-z0-9-]+/apply/?',p.path) and '/..' not in p.path:
            return urlunsplit(('https',p.hostname,p.path.rstrip('/'),'',''))
    except (TypeError,ValueError): pass
    raise ValueError('Use a direct Greenhouse job URL or Lever application URL ending in /apply. Other sites need an adapter test first.')


def _answer(profile,key):
    if key == 'full_name':
        return ' '.join(profile.get(k,'') for k in ('first_name','last_name')).strip() if all(profile.get(k) for k in ('first_name','last_name')) else ''
    return profile.get(key,'')


@contextmanager
def _session(connection, url, navigate):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(connection['endpoint'], timeout=10000, no_defaults=True)
        if not browser.contexts: raise BrowserStop('Dedicated browser has no context', 'browser_not_ready')
        context = browser.contexts[0]
        page = next((page for page in context.pages if _same_url(page.url, url)), None)
        if page is None:
            if not navigate: raise BrowserStop('Inspected form tab is no longer open; inspect again', 'form_changed')
            page = context.new_page()
        # Protect top-level redirects before they navigate, as well as validating
        # the final URL. Subresources are ordinary employer page assets.
        def guard(route):
            request = route.request
            if request.is_navigation_request() and request.frame == page.main_frame and not _same_url(request.url, url):
                route.abort()
            else: route.continue_()
        page.route('**/*', guard)
        try:
            if navigate:
                page.goto(url, wait_until='domcontentloaded', timeout=20000)
                page.locator('input,select,textarea').first.wait_for(state='attached', timeout=8000)
            yield page
        finally:
            page.unroute('**/*', guard)
            # Closing the Playwright connection leaves the user's browser open.


def _same_url(left, right):
    try: return application_url(left) == application_url(right)
    except ValueError: return False


def _observed(page, url):
    if not _same_url(page.url, url): raise BrowserStop('Employer page changed; inspect the new page manually', 'form_changed')
    observed = page.evaluate(SNAPSHOT)
    if observed.get('challenge'): raise BrowserStop('Sign-in or verification needs your attention in the browser', 'handoff_required')
    if observed.get('closed'): raise BrowserStop('Employer page says the role is closed', 'job_closed')
    fields = observed.get('fields', [])
    if not fields or len(fields) > MAX_FIELDS: raise BrowserStop('Supported form was not found or is too large; use manual review', 'unsupported_form')
    if any(not isinstance(f.get('index'), int) or f['index'] < 0 for f in fields):
        raise BrowserStop('Form field identity unavailable', 'unsupported_form')
    return {'url': application_url(page.url), 'title': str(observed.get('title', ''))[:500], 'fields': fields}


def _fingerprint(snapshot, version):
    return hashlib.sha256(json.dumps({'form':snapshot,'preparation_version':version}, sort_keys=True).encode()).hexdigest()


def _mapping(field):
    if re.search(r'gender|race|ethnic|veteran|disab|sexual|demographic|pronoun', field.get('label',''), re.I): return None
    label = re.sub(r'[^a-z0-9]+', '_', field.get('label','').lower()).strip('_')
    name = field.get('name','').lower()
    id = field.get('id','').lower()
    if field['type'] == 'file':
        return 'resume' if any('resume' in value for value in (label,name,id)) else None
    if field['type'] not in ('text','email','tel'): return None
    candidates = {label,name,id}
    for key, names in {'full_name':{'name','full_name','fullname'},
                       'first_name':{'first_name','firstname','job_application_first_name'},
                       'last_name':{'last_name','lastname','job_application_last_name'},
                       'email':{'email','email_address','job_application_email'},
                       'phone':{'phone','phone_number','telephone','job_application_phone'}}.items():
        if candidates & names: return key
    return None


def _plan(snapshot, application):
    items, missing = [], []
    mappings = [_mapping(f) for f in snapshot['fields']]
    for field, mapping in zip(snapshot['fields'], mappings):
        if mapping and mappings.count(mapping) != 1:
            # Repeated fields could belong to separate forms or hidden widgets.
            mapping = None
        value = _answer(application.get('profile') or {}, mapping) if mapping != 'resume' else bool((application.get('base_resume') or {}).get('original_available'))
        if mapping and value:
            items.append({'index':field['index'], 'field':mapping, 'label':field['label'], 'type':field['type'], 'accept':field.get('accept','')})
        elif field.get('required'):
            missing.append({'index':field['index'], 'label':field['label'], 'reason':'Needs your answer; not filled automatically.'})
    return items, missing


def _application(store,scope,id):
    app = application_view(store,scope,id)
    if not app: raise ValueError('Application not found')
    if app['status'] not in ('prepared','needs_input'): raise ValueError('Only an unsubmitted preparation can be inspected or filled')
    job = store.get(scope,'job',app['job_id'])
    if not job: raise ValueError('Job not found')
    store.assert_job_usable(scope,job)
    return app


def _trace(store,scope,id,operation,callback):
    action_id, started = ident(), time.monotonic()
    store.event(scope,id,'application_browser_started',{'action_id':action_id,'operation':operation,'submitted':False})
    try:
        result = callback()
        store.event(scope,id,'application_browser_finished',{'action_id':action_id,'operation':operation,
            'status':result['status'],'filled_fields':result.get('filled_fields',[]),'submitted':False,
            'duration_ms':round((time.monotonic()-started)*1000),'provider_fee_usd':0})
        return result
    except Exception as exc:
        store.event(scope,id,'application_browser_error',{'action_id':action_id,'operation':operation,
            'reason':getattr(exc,'reason','action_failed'),'submitted':False,
            'duration_ms':round((time.monotonic()-started)*1000),
            'message':'Action stopped. Check the browser before retrying; partial fills may remain.'})
        if isinstance(exc,(ValueError,BrowserStop)): raise
        raise BrowserStop('Application browser action stopped; check the browser before retrying. Partial fills may remain.', 'action_failed') from None


def inspect_application_form(store,scope,application_id,url,*,session_factory=None):
    app = _application(store,scope,application_id)
    url = application_url(url)
    def inspect():
        with _locked(store) as (root,state):
            if state.get('blocked'): raise BrowserStop(state['blocked'])
            connection = _connection(root)
            with (session_factory or _session)(connection,url,True) as page:
                snapshot = _observed(page,url)
            plan, missing = _plan(snapshot,app)
            row = {'application_id':application_id,'status':'inspected','url':url,'url_provenance':'user_supplied',
                   **snapshot,'preparation_version':app['version'],'fingerprint':_fingerprint(snapshot,app['version']),
                   'fill_plan':plan,'missing_fields':missing,'observed_at':now(),'submitted':False,
                   'identity_note':'Confirm the observed employer title belongs to the selected job before filling.'}
            store.put(scope,'application_form',application_id,row)
            return row
    return _trace(store,scope,application_id,'inspect',inspect)


def fill_application_form(store,scope,application_id,expected_form_fingerprint,*,employer_confirmed=False,session_factory=None):
    if employer_confirmed is not True: raise ValueError('Confirm the observed employer and job title before filling')
    app = _application(store,scope,application_id)
    inspected = store.get(scope,'application_form',application_id)
    if not inspected or inspected.get('fingerprint') != expected_form_fingerprint: raise ValueError('Inspect and review the current form before filling')
    if app['version'] != inspected['preparation_version']: raise ValueError('Preparation changed; inspect the form again')
    url = application_url(inspected['url'])
    def fill():
        with _locked(store) as (root,state):
            if state.get('blocked'): raise BrowserStop(state['blocked'])
            connection = _connection(root)
            with (session_factory or _session)(connection,url,False) as page:
                snapshot = _observed(page,url)
                if _fingerprint(snapshot,app['version']) != expected_form_fingerprint:
                    raise BrowserStop('Form changed since inspection; inspect it again', 'form_changed')
                plan, missing = _plan(snapshot,app)
                if not plan or len(plan) > 5: raise BrowserStop('No unambiguous supported fields or unexpected number of fill actions', 'unsupported_form')
                # Validate upload before any contact data is sent to the page.
                file_path = None
                if any(item['field'] == 'resume' for item in plan):
                    resume = app.get('base_resume') or {}; original = resume.get('original_file') or {}
                    key = original.get('storage_key','')
                    if not key or Path(key).name != key: raise ValueError('Original resume file unavailable; refresh preparation')
                    file_path = store.app_path.parent / 'uploads' / key
                    if file_path.is_symlink() or not file_path.is_file() or file_path.stat().st_size > 5_000_000:
                        raise ValueError('Original resume file unavailable; refresh preparation')
                    data = file_path.read_bytes()
                    if hashlib.sha256(data).hexdigest() != original.get('sha256'):
                        raise ValueError('Original resume changed; refresh preparation')
                    if not resume.get('name','').lower().endswith('.pdf') or not data.startswith(b'%PDF'):
                        raise ValueError('This adapter currently uploads PDF resumes only; upload the original PDF first')
                    for item in plan:
                        if item['field'] == 'resume' and item['accept'] and not any(s in item['accept'].lower() for s in ('.pdf','application/pdf','application/*','*/*')):
                            raise ValueError('Employer file input does not accept a PDF; handle it manually')
                filled = []
                for item in plan:
                    if _application(store,scope,application_id)['version'] != app['version']:
                        raise BrowserStop('Preparation changed during filling; review partial entries manually', 'form_changed')
                    if _fingerprint(_observed(page,url),app['version']) != expected_form_fingerprint:
                        raise BrowserStop('Form changed during filling; review partial entries manually', 'form_changed')
                    field = page.locator('input,select,textarea').nth(item['index'])
                    if item['field'] == 'resume':
                        # Keep the original uploaded filename, rather than its storage key.
                        field.set_input_files({'name':app['base_resume']['name'],'mimeType':'application/pdf','buffer':data},timeout=5000)
                    else: field.fill(_answer(app['profile'], item['field']),timeout=5000)
                    filled.append(item['field'])
                result = {'status':'needs_input' if missing else 'filled_for_review','application_id':application_id,
                          'filled_fields':filled,'missing_fields':missing,'submitted':False,'url':url,
                          'note':'Review the employer form in the dedicated browser. No submit or next button was clicked.'}
                store.put(scope,'application_form',application_id,{**inspected,**result,'filled_at':now()})
                return result
    return _trace(store,scope,application_id,'fill',fill)
