"""Explicit single-application authorization, one attempt, observed confirmation."""
import json
import re
from urllib.parse import urlsplit, parse_qsl
from .store import now, ident


def same_job(left,right):
    a,b=urlsplit(left),urlsplit(right)
    if a.hostname == b.hostname == 'www.linkedin.com' and re.fullmatch(r'/jobs/view/\d+/?',a.path) and a.path.rstrip('/')==b.path.rstrip('/'):
        return a.scheme==b.scheme=='https' and a.port==b.port and not a.username and not b.username
    if a.hostname == b.hostname == 'workiva.wd503.myworkdayjobs.com':
        clean=lambda path:re.sub(r'/apply(?:/(?:applyManually|autofillWithResume))?/?$','',re.sub(r'^/en-US/','/',path)).rstrip('/')
        return a.scheme==b.scheme=='https' and a.port==b.port and not a.username and not b.username and clean(a.path)==clean(b.path) and [(k,v) for k,v in parse_qsl(a.query) if k!='source' and not k.startswith('utm_')]==[(k,v) for k,v in parse_qsl(b.query) if k!='source' and not k.startswith('utm_')]
    return a.scheme==b.scheme=='https' and a.hostname==b.hostname and a.port==b.port and not a.username and not b.username and a.path.rstrip('/')==b.path.rstrip('/') and a.query==b.query


def validate_submission(observation,job,profile,original,steps,authorized_job_id,application_url=None,field_values=None):
    external=bool(application_url and urlsplit(application_url).hostname in ('job-boards.greenhouse.io','boards.greenhouse.io','jobs.ashbyhq.com','jobs.gem.com','workiva.wd503.myworkdayjobs.com','ats.rippling.com') and same_job(observation['url'],application_url))
    bound=bool(application_url and (same_job(application_url,job['url']) or any(s.get('action')=='employer_handoff' and s.get('job_id')==job['id'] and same_job(s.get('url',''),application_url) for s in steps)))
    if external and not bound: raise ValueError('Employer destination is not bound to the authorized job')
    if authorized_job_id!=job['id'] or not (same_job(observation['url'],job['url']) or external):
        raise ValueError('Submission is not authorized for this job/page')
    if not any(s['action']=='contact_step_observed' for s in steps): raise ValueError('Full flow did not reach the first contact page')
    text=observation['text'];controls=observation['controls']
    company=re.sub(r'\s*\([^)]*\)$','',job['company']).strip()
    company=re.sub(r',?\s+(?:PBC|LLC|Inc\.?|Corporation|Corp\.?)$','',company,flags=re.I).strip()
    if not re.search(r'(?<!\w)'+re.escape(company)+r'(?!\w)',text+'\n'+observation.get('title',''),re.I): raise ValueError('Review employer does not match')
    if not any(s['action'] in ('upload_resume','reuse_resume') for s in steps) or original['storage_key'] not in text:
        raise ValueError('Original resume upload is not verified on review')
    follows=[c for c in controls if c['type']=='checkbox' and re.match(r'^follow\b',c['label'],re.I)]
    if (not external and len(follows)!=1) or any(c['checked'] for c in follows): raise ValueError('Follow company must be observed unchecked')
    if any(c['required'] and not c['filled'] and c['type'] not in ('file','radio') for c in controls):
        raise ValueError('Required field is missing')
    if not external and isinstance(field_values,list):
        field_values=list(field_values)
        present={f['label'].rstrip('* ').casefold() for f in field_values}
        for step in steps:
            if step.get('action')!='answer_question':continue
            label=step['label'].rstrip('* ')
            if label.casefold() in present:continue
            # LinkedIn final review renders answers as text, not form inputs.
            matches=re.findall(r'^'+re.escape(label)+r'\*?[ \t]*\n\s*([^\n]+)',text,re.M)
            if len(matches)==1:
                field_values.append({'label':step['label'],'type':'text','value':matches[0].strip(),'required':True})
                present.add(label.casefold())
    field_values=validated_field_values(field_values or [],profile,steps)
    compact=lambda v:re.sub(r'\s+',' ',v).strip().rstrip('* ').casefold()
    ashby = external and urlsplit(application_url).hostname == 'jobs.ashbyhq.com'
    rippling = external and urlsplit(application_url).hostname == 'ats.rippling.com'
    gem = external and urlsplit(application_url).hostname == 'jobs.gem.com'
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
    elif ashby:
        for key,label in (('full_name','Name'),('email','Email')):
            expected = profile.get(key) or ' '.join([profile.get('first_name',''),profile.get('last_name','')])
            matches=[v for k,v in field_values.items() if compact(k)==compact(label)]
            if len(matches)!=1 or compact(matches[0])!=compact(expected): raise ValueError('Employer form profile mismatch: '+label)
    elif external:
        for key,label in (('first_name','First Name'),('last_name','Last Name'),('email','Email'),*(() if rippling else (('linkedin_url','LinkedIn Profile'),))):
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
        if external:
            matches=[v for k,v in field_values.items() if compact(k)==compact(q)]
            if matches and (len(matches)!=1 or compact(matches[0])!=compact(a)): raise ValueError('Employer form answer mismatch')
            continue
        if q in text and not re.search(re.escape(q)+r'\s*'+re.escape(a)+r'(?=\s|$)',text):
            raise ValueError('Review answer does not match saved answer')
    # Contact details must also appear on review, rather than trusting a model assertion.
    if not external and profile['email'].casefold() not in text.casefold(): raise ValueError('Review email mismatch')
    final_label='Apply without saving' if gem else 'Apply' if rippling else 'Submit application'
    return next((c for c in controls if re.fullmatch(final_label,c['label'],re.I) and not c.get('disabled')),None)


def claim_attempt(store,scope,app_id,run_id,application_url=None):
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        prior=db.execute("SELECT 1 FROM records WHERE scope=? AND kind='submission_attempt' AND id=?",(scope,app_id)).fetchone()
        if prior: raise ValueError('A submission was already attempted; reconcile its outcome before any retry')
        db.execute('INSERT INTO records VALUES (?,?,?,?,?)',(scope,'submission_attempt',app_id,json.dumps({'run_id':run_id,'status':'claimed','phase':'claimed','claimed_at':now(),'application_url':application_url}),now()))


def record_existing_submission(store, scope, app_id, run_id, job, observation):
    """Reconcile a dated LinkedIn application status, never claim a new submission."""
    if urlsplit(observation['url']).hostname not in ('linkedin.com','www.linkedin.com') or not same_job(observation['url'],job['url']):
        return False
    text=observation.get('text','')
    match=re.search(r'Application submitted\s+(?:\d+\s+(?:minute|hour|day|week|month|year)s?\s+ago|today|yesterday)',text,re.I)
    if not match or job['company'].casefold() not in text.casefold():return False
    app=store.get(scope,'application',app_id);stamp=now()
    evidence={'kind':'existing_submission_observation','url':observation['url'],'text':match.group(),'observed_at':stamp}
    event={'id':ident(),'status':'submitted','origin':'existing_submission_observation','occurred_at':stamp,'run_id':run_id,'evidence':evidence,'note':'Previously submitted; observation date is not the original submission date.'}
    app.update(status='submitted',updated_at=stamp,existing_submission=True,events=[*app.get('events',[]),event])
    store.put(scope,'application',app_id,app)
    store.event(scope,run_id,'existing_submission_observed',evidence)
    return True


def verification_required(text):
    return bool(re.search(r'verification code was sent|enter the 8-character code|security code.*confirm',text,re.I|re.S))


def confirmation(text,company,url=None,application_url=None):
    positive=bool(re.search(r'(?:your )?application (?:for [^\n]{1,200}? (?:was |has been )|(?:was |has been )?)(?:successfully )?(?:sent|submitted|received)|(?:thank you|thanks) for (?:applying|your application|taking the time to apply)',text,re.I))
    scoped=False
    if url and application_url:
        actual,expected=urlsplit(url),urlsplit(application_url)
        tenant=expected.path.strip('/').split('/')[0]
        scoped=(actual.scheme==expected.scheme=='https' and actual.hostname==expected.hostname and expected.hostname in ('job-boards.greenhouse.io','boards.greenhouse.io','jobs.ashbyhq.com','jobs.gem.com','workiva.wd503.myworkdayjobs.com','ats.rippling.com') and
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
