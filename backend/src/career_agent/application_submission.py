"""Explicit single-application authorization, one attempt, observed confirmation."""
import json
import re
from urllib.parse import urlsplit, parse_qsl
from .ats_schema import GREENHOUSE, LEVER, ASHBY
from .store import now, ident
from .applications import _write


REVIEW_HOSTS = GREENHOUSE | LEVER | {ASHBY, 'jobs.gem.com', 'workiva.wd503.myworkdayjobs.com', 'ats.rippling.com'}


def same_job(left,right):
    a,b=urlsplit(left),urlsplit(right)
    if a.hostname == b.hostname == 'workiva.wd503.myworkdayjobs.com':
        clean=lambda path:re.sub(r'/apply(?:/(?:applyManually|autofillWithResume))?/?$','',re.sub(r'^/en-US/','/',path)).rstrip('/')
        return a.scheme==b.scheme=='https' and a.port==b.port and not a.username and not b.username and clean(a.path)==clean(b.path) and [(k,v) for k,v in parse_qsl(a.query) if k!='source' and not k.startswith('utm_')]==[(k,v) for k,v in parse_qsl(b.query) if k!='source' and not k.startswith('utm_')]
    return a.scheme==b.scheme=='https' and a.hostname==b.hostname and a.port==b.port and not a.username and not b.username and a.path.rstrip('/')==b.path.rstrip('/') and a.query==b.query


def review_submit_target(observation,job,profile,original,steps,application_url=None,field_values=None,*,verified_resume=False):
    external=bool(application_url and urlsplit(application_url).hostname in REVIEW_HOSTS and same_job(observation['url'],application_url))
    bound=bool(application_url and (same_job(application_url,job['url']) or any(s.get('action')=='employer_handoff' and s.get('job_id')==job['id'] and same_job(s.get('url',''),application_url) for s in steps)))
    if external and not bound: raise ValueError('Employer destination is not bound to the authorized job')
    if not external:
        raise ValueError('Submission is not authorized for this job/page')
    if not any(s['action']=='contact_step_observed' for s in steps): raise ValueError('Full flow did not reach the first contact page')
    text=observation['text'];controls=observation['controls']
    company=re.sub(r'\s*\([^)]*\)$','',job['company']).strip()
    company=re.sub(r',?\s+(?:PBC|LLC|Inc\.?|Corporation|Corp\.?)$','',company,flags=re.I).strip()
    if not re.search(r'(?<!\w)'+re.escape(company)+r'(?!\w)',text+'\n'+observation.get('title',''),re.I): raise ValueError('Review employer does not match')
    if not any(s['action'] in ('upload_resume','reuse_resume') for s in steps) or (not verified_resume and original['storage_key'] not in text):
        raise ValueError('Original resume upload is not verified on review')
    follows=[c for c in controls if c['type']=='checkbox' and re.match(r'^follow\b',c['label'],re.I)]
    if any(c['checked'] for c in follows): raise ValueError('Follow company must be observed unchecked')
    if any(c['required'] and not c['filled'] and c['type'] not in ('file','radio') for c in controls):
        raise ValueError('Required field is missing')
    field_values=validated_field_values(field_values or [],profile,steps)
    if urlsplit(application_url).hostname in GREENHOUSE:
        from .greenhouse_guard import check_disclosures
        check_disclosures(field_values, profile.get('answers', {}))
    compact=lambda v:re.sub(r'\s+',' ',v).strip().rstrip('* ').casefold()
    ashby = urlsplit(application_url).hostname == 'jobs.ashbyhq.com'
    rippling = urlsplit(application_url).hostname == 'ats.rippling.com'
    gem = urlsplit(application_url).hostname == 'jobs.gem.com'
    if gem:
        normalized = {compact(k):v for k,v in field_values.items()}
        full = normalized.get('name', normalized.get('full name'))
        if full is not None:
            if compact(full) != compact(profile.get('full_name') or profile['first_name']+' '+profile['last_name']):
                raise ValueError('Employer form profile mismatch: Name')
        elif any(compact(normalized.get(label,'')) != compact(profile[key]) for key,label in (('first_name','first name'),('last_name','last name'))):
            raise ValueError('Employer form profile mismatch: Name')
        if compact(normalized.get('email',normalized.get('email address',''))) != compact(profile['email']):
            raise ValueError('Employer form profile mismatch: Email')
    elif ashby or urlsplit(application_url).hostname in LEVER:
        for key,label in (('full_name','Name'),('email','Email')):
            expected = profile.get(key) or ' '.join([profile.get('first_name',''),profile.get('last_name','')])
            matches=[v for k,v in field_values.items() if compact(k) in ({'name','full name','legal name'} if key=='full_name' else {'email','email address'})]
            if len(matches)!=1 or compact(matches[0])!=compact(expected): raise ValueError('Employer form profile mismatch: '+label)
    else:
        contact_fields = [('first_name','First Name'),('last_name','Last Name'),('email','Email')]
        if any(compact(k)=='linkedin profile' for k in field_values):
            contact_fields.append(('linkedin_url','LinkedIn Profile'))
        for key,label in contact_fields:
            matches=[v for k,v in field_values.items() if compact(k)==compact(label)]
            if len(matches)!=1 or compact(matches[0])!=compact(profile[key]): raise ValueError('Employer form profile mismatch: '+label)
        for key,label in (('location','Location (City)'),('phone','Phone')):
            matches=[v for k,v in field_values.items() if compact(k)==compact(label)]
            if not matches: continue  # Employer forms do not all request location or phone.
            if len(matches)!=1: raise ValueError('Employer form profile ambiguous: '+label)
            if key=='phone':
                actual=re.sub(r'\D','',matches[0]);expected=re.sub(r'\D','',profile[key]);code=re.sub(r'\D','',profile.get('phone_country_code',''))
                if actual not in {expected,code+expected} and not (code and expected==code+actual): raise ValueError('Review phone mismatch')
            elif compact(matches[0])!=compact(profile[key]): raise ValueError('Review location mismatch')
    for q,a in profile.get('answers',{}).items():
        matches=[v for k,v in field_values.items() if compact(k)==compact(q)]
        if matches and (len(matches)!=1 or compact(matches[0])!=compact(a)): raise ValueError('Employer form answer mismatch')
    final_label='Apply without saving' if gem else 'Apply' if rippling else 'Submit application'
    return next((c for c in controls if re.fullmatch(final_label,c['label'],re.I) and not c.get('disabled')),None)


def verification_required(text):
    return bool(re.search(r'(?:enter|sent|verify|confirm).{0,70}(?:verification|security|one.time|[0-9]+.character) code|(?:verification|security) code (?:was sent|required)|security code.*confirm',text,re.I|re.S))


def confirmation(text,company,url=None,application_url=None):
    if verification_required(text):
        return False
    positive=bool(re.search(
        r'(?:your )?application (?:for [^\n]{1,200}? (?:was |has been )|(?:was |has been )?)'
        r'(?:successfully )?(?:sent|submitted|received)|(?:thank you|thanks) for (?:applying|your application|taking the time to apply)'
        r"|(?:^|[\n.!?])\s*we(?:['’]ve| have) received your application"
        r'(?: and (?:will review it|appreciate you taking the time to apply))?[ \t]*(?:[.!?]|\n|$)', text, re.I))
    scoped=False
    if url and application_url:
        actual,expected=urlsplit(url),urlsplit(application_url)
        tenant=expected.path.strip('/').split('/')[0]
        scoped=(actual.scheme==expected.scheme=='https' and actual.hostname==expected.hostname and expected.hostname in REVIEW_HOSTS and
            (same_job(url,application_url) or actual.path.rstrip('/') in (f'/{tenant}/thank_you',expected.path.rstrip('/')+'/confirmation')))
    return positive and ((scoped or same_job(url or '',application_url) and company.casefold() in text.casefold()) if application_url else company.casefold() in text.casefold())


def record_confirmed_submission(store,scope,app_id,run_id,text,url,company):
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        attempt=db.execute("SELECT payload FROM records WHERE scope=? AND kind='submission_attempt' AND id=?",(scope,app_id)).fetchone()
        if not attempt or json.loads(attempt['payload'])['run_id']!=run_id: raise ValueError('Missing matching submission attempt')
        if not confirmation(text,company,url,json.loads(attempt['payload']).get('application_url')): raise ValueError('No explicit employer submission confirmation')
        row=db.execute("SELECT payload FROM records WHERE scope=? AND kind='application' AND id=?",(scope,app_id)).fetchone()
        app=json.loads(row['payload']);stamp=now()
        if app['status']=='submitted': return
        event={'id':ident(),'status':'submitted','occurred_at':stamp,'origin':'browser_confirmation','run_id':run_id,
               'evidence':{'kind':'browser_confirmation','text':text,'url':url},'note':'Employer confirmation observed after authorized submission.'}
        app.update(status='submitted',submitted_at=stamp,updated_at=stamp,events=[*app.get('events',[]),event])
        db.execute("UPDATE records SET payload=? WHERE scope=? AND kind='application' AND id=?",(json.dumps(app),scope,app_id))
        db.execute("UPDATE records SET payload=? WHERE scope=? AND kind='submission_attempt' AND id=?",(json.dumps({**json.loads(attempt['payload']),'status':'confirmed','phase':'confirmed','confirmed_at':stamp}),scope,app_id))

        _write(db, scope, 'pending_voice', app_id, dict(run_id=run_id, company=company), stamp)
    from .submitted_voice import flush_submissions
    flush_submissions(store, scope)


def validated_field_values(fields,profile,steps):
    """Preserve identity until validation; duplicate labels must not overwrite data."""
    if isinstance(fields,dict): return fields  # Compatibility for offline callers.
    groups={}
    compact=lambda value:re.sub(r'\s+',' ',str(value)).strip().rstrip('* ').casefold()
    for field in fields:
        groups.setdefault(compact(field['label']),[]).append(field)
    result={}
    expected={compact(q):str(a) for q,a in profile.get('answers',{}).items()}
    for step in steps:
        if step.get('action')=='fill' and step.get('profile_key') in profile:
            expected[compact(step['label'])]=str(profile[step['profile_key']])
    for label,items in groups.items():
        if all(f['type']=='radio' for f in items):
            if len({f.get('name') for f in items})!=1: raise ValueError('Ambiguous radio question: '+label)
            selected=[f for f in items if f.get('checked')]
            if len(selected)!=1 and (label in expected or any(f.get('required') for f in items)):
                raise ValueError('Radio selection missing or ambiguous: '+label)
            value=selected[0]['option_label'] if selected else ''
        else:
            if len(items)!=1: raise ValueError('Duplicate field label: '+label)
            field=items[0]
            value=('Yes' if field.get('checked') else 'No') if field['type']=='checkbox' else field['value']
        if label in expected and compact(value)!=compact(expected[label]): raise ValueError('Employer form answer mismatch: '+label)
        result[items[0]['label']]=value
    for step in steps:
        if step.get('action')=='answer_question' and compact(step['label']) not in groups:
            raise ValueError('Answered question missing from final readback: '+step['label'])
    return result


def mark_submission_phase(store,scope,app_id,run_id,phase):
    if phase not in ('dispatching','verification_pending','uncertain'): raise ValueError('Unsupported submission phase')
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute("SELECT payload FROM records WHERE scope=? AND kind='submission_attempt' AND id=?",(scope,app_id)).fetchone()
        value=json.loads(row['payload']) if row else {}
        if value.get('run_id')!=run_id or value.get('status')=='confirmed': raise ValueError('Submission phase is not mutable')
        value.update(status=phase,phase=phase,updated_at=now())
        db.execute("UPDATE records SET payload=? WHERE scope=? AND kind='submission_attempt' AND id=?",(json.dumps(value),scope,app_id))


def reconcile_submission_observation(store,scope,app_id,text,url):
    """Reconcile only explicit evidence; never dispatch, clear a claim, or retry."""
    attempt=store.get(scope,'submission_attempt',app_id)
    app=store.get(scope,'application',app_id)
    if not attempt or not app: raise ValueError('No claimed application to reconcile')
    job=store.get(scope,'job',app['job_id'])
    if attempt.get('status')=='confirmed': return 'confirmed'
    expected=attempt.get('application_url') or job['url']
    if confirmation(text,job['company'],url,expected) and (same_job(url,expected) or confirmation(text,'',url,expected) and urlsplit(url).hostname==urlsplit(expected).hostname):
        record_confirmed_submission(store,scope,app_id,attempt['run_id'],text,url,job['company'])
        return 'confirmed'
    if same_job(url,expected) and verification_required(text):
        mark_submission_phase(store,scope,app_id,attempt['run_id'],'verification_pending')
        return 'verification_pending'
    return 'uncertain'
