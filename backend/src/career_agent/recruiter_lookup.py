"""Local recruiter research queue, independent of application preparation and fill."""
from uuid import uuid4
from datetime import UTC, datetime, timedelta
from .file_io import lock_exclusive
import json
import logging
import re
import time

import httpx

from .finder.job_key import board_employer
from .monid_connection import monid_available, monid_connected
from .monid_people import EMAIL, MONID_ORIGIN, PROFILE, SEARCH, MonidError, MonidPeople
from .profile_facts import profile_facts
from .profile_projection import application_evidence, usable
from .recruiter_cache import cached_profile
from .recruiter_identity import current_identity, identity, posting_company, posting_identity, proof
from .recruiter_ranking import (clean, employer_match, linkedin_url, manager_title, profile_person, rank,
                                search_people, shared_evidence, verified_email)
from .store import now
from .tracker_followups import business_days_after, local_zone
from .tailoring_keywords import extract_keywords

KIND = 'recruiter_lookup'
OUTREACH = 'recruiter_outreach'
EMAIL_PROOF = 'Monid reports this work email as verified.'
SEND_LIMITS = {SEARCH: 30, PROFILE: 30, EMAIL: 30}
LOOKUP_FIELDS = ('status', 'job_id', 'company', 'job_title', 'contacts', 'shared_background', 'message',
                 'calls', 'cost_usd')


def lookup_preferences(store, scope):
    return store.get(scope, 'settings', KIND) or {}


def draft_context(job, facts):
    names = application_evidence(facts).get('first_name', [])
    skills = [f['value'] for f in facts if f['key'].startswith('skills.') and usable(f)
              and re.fullmatch(r"[\w+#./& -]{2,35}", f['value'])
              and not re.search(r'\b(no|not|never|without|learning|studying)\b', f['value'], re.I)]
    weights = extract_keywords(job, named_terms=skills) if skills else {}
    skill = max(weights, key=weights.get, default='')
    evidence = ''
    if skill:
        for fact in facts:
            if not fact['key'].startswith('experience.') or '.bullet.' not in fact['key'] or not usable(fact):
                continue
            text = fact['value']
            if not isinstance(text, str) or re.search(r'\b(no|not|never|without|learning|studying)\b', text, re.I):
                continue
            match = re.search(rf'(?<!\w)(?:(?:daily|weekly|monthly) )?{re.escape(skill)} (?:reporting|analysis|development|testing|automation|integration)\b', text, re.I)
            if not match:
                continue
            role_key = fact['key'].split('.bullet.', 1)[0]
            company = next((row['value'] for row in facts if row['key'] == role_key + '.company' and usable(row)), '')
            evidence = clean(match[0] + (f' at {company}' if company else ''), 120)
            break
    return {'signature': clean(names[0]['value'], 60) if names else '', 'skill': skill, 'evidence': evidence}


def outreach(task, person, intent=None):
    if intent is None:
        intent = 'manager' if person['kind'] == 'hiring_manager' else 'recruiter'
    context = task.get('draft_context', {})
    name = person['name'].split()[0]
    role, company = task['job_title'], task['company']
    greeting = f"Hi {name}, I’m interested in the {role} role at {company}."
    skill = context.get('skill')
    evidence = context.get('evidence', '')
    interest = f" The work with {skill} caught my eye." if skill else ''
    fact = f" I’ve done {evidence}." if evidence else interest
    templates = {
        'recruiter': f"{greeting}{fact} Are you the right person to ask about the team’s hiring process?",
        'manager': f"{greeting}{interest} What would you want someone in this role to tackle first?",
        'connection': f"Hi {name}, I’m interested in the {role} role at {company}. My {evidence} connects to it. Could we connect?" if evidence
                      else f"{greeting}{fact} Could we connect?",
        'referral': f"{greeting}{fact} If a referral seems appropriate, would you be open to discussing it?",
        'follow-up': f"Hi {name}, I applied for the {role} role at {company}. Is there an update on the hiring timeline?",
        'thank-you': f"Hi {name}, thank you for taking the time to interview me for the {role} role at {company}. I appreciate it. What are the next steps?",
        'contact follow-up': f"Hi {name}, I’m following up on my note about the {role} role at {company}. Is there anything else I can share?",
    }
    if intent not in templates:
        raise ValueError('Choose a supported outreach intent.')
    signature = f"\n\nThanks,\n{context['signature']}" if context.get('signature') else ''
    draft = templates[intent] + signature
    if intent == 'connection' and len(draft) >= 300:
        draft = f"Hi {clean(name, 30)}, I’m interested in {clean(role, 100)} at {clean(company, 90)}. Could we connect?"
    return draft


def confirmed_contact(store, scope, job_id, linkedin):
    task = store.get(scope, KIND, job_id)
    if task and task.get('employer'):
        for person in task.get('contacts', []):
            if person.get('linkedin_url') == linkedin and person.get('confirmed') and person.get('draft'):
                return task, person
    return None


def update_outreach(store, scope, job_id, linkedin, status):
    key = json.dumps([job_id, linkedin])
    previous = store.get(scope, OUTREACH, key) or {}
    sent = previous.get('sent_at') or now()
    due = business_days_after(datetime.fromisoformat(sent).astimezone(local_zone(store, scope)).date())
    store.put(scope, OUTREACH, key, {'outreach_status': status, 'sent_at': sent,
                                    'follow_up_date': due if status == 'sent' else None})
    return lookup_view(store, scope, job_id)


def enqueue(store, scope, job_id, job, *, enabled=True, company_url=''):
    job_id = str(job_id)
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT payload FROM records WHERE scope=? AND kind=? AND id=?',
                         (scope, KIND, job_id)).fetchone()
        previous = json.loads(row['payload']) if row else {}
        if not enabled:
            if previous.get('enabled'):
                db.execute('''UPDATE records SET payload=json_set(payload, '$.enabled', json('false'))
                              WHERE scope=? AND kind=? AND id=?''', (scope, KIND, job_id))
            return
        if not monid_available() or not monid_connected(store.app_path.parent):
            return
        company = posting_company(job)
        title = clean(job.get('title'))
        if not company or not title or board_employer(company):
            return
        employer = posting_identity(job)
        if not employer or 'tenant' in employer:
            employer = identity(company_url) or previous.get('employer') or employer
        if (previous.get('revision') and previous['employer'] == employer
                and previous['status'] not in ('needs_company', 'no_match')):
            record = previous
            if record['status'] == 'error':
                record.update(status='queued', stage=record.pop('retry_stage', 'search'), ready_at=0)
                record.pop('message', None)
                record.pop('tries', None)
            elif record['enabled']:
                return
        else:
            priority = job.get('overall', job.get('score', 0))
            if not isinstance(priority, (int, float)) or isinstance(priority, bool):
                priority = 0
            record = dict(job_id=job_id, company=company, job_title=title, status='queued', employer=employer,
                          priority=priority,
                          job={'company': company, 'title': title, 'location': clean(job.get('location')),
                               'team': clean(job.get('department')) or clean(job.get('category'))},
                          draft_context=draft_context(job, profile_facts(store, scope, db=db)),
                          calls=previous.get('calls', 0), cost_usd=previous.get('cost_usd', 0),
                          stage='search', ready_at=0, contacts=[], shared_background=[])
            if not employer:
                record.update(status='needs_company', stage=None,
                              message='Add the employer’s website or LinkedIn company page to search.')
        record.update(enabled=True, revision=uuid4().hex, updated_at=now())
        db.execute('''INSERT INTO records VALUES (?,?,?,?,?)
            ON CONFLICT(scope,kind,id) DO UPDATE SET payload=excluded.payload, created_at=excluded.created_at''',
            (scope, KIND, job_id, json.dumps(record), record['updated_at']))


def connection_dates(store, scope):
    return {row['id']: row['connected_at'] for row in store.all(scope, 'linkedin_connection')}


def outreach_records(store, scope):
    return {row['id']: row for row in store.all(scope, OUTREACH)}


def public_lookup(row, settings, connection, dates, statuses):
    result = {field: row[field] for field in LOOKUP_FIELDS if field in row}
    result['enabled'] = row.get('enabled', False)
    result['needs_proof'] = 'tenant' in (row.get('employer') or {})
    if 'employer' not in row:
        result.update(status='no_match', contacts=[], shared_background=[],
                      message='This older lookup did not verify the company. Run a new lookup to check it.')
        return result
    if not settings.get('shared_background'):
        result['shared_background'] = []
    for contact in result['contacts']:
        if contact.get('confirmed') and (record := statuses.get(json.dumps([row['job_id'], contact['linkedin_url']]))):
            contact.update({key: record[key] for key in ('outreach_status', 'sent_at', 'follow_up_date')})
        if date := dates.get(linkedin_url(contact['linkedin_url'])):
            contact['connected_at'] = date
        if not settings.get('verify_work_email') and contact.pop('verified_email', None):
            contact['evidence'] = [line for line in contact['evidence'] if line != EMAIL_PROOF]
    if not result['enabled']:
        result.update(status='paused', message='Recruiter lookup is turned off.')
    elif row.get('stage') and connection.get('message'):
        result.update(status='paused', message=connection['message'])
    return result


def lookup_view(store, scope, job_id):
    row = store.get(scope, KIND, str(job_id))
    if row:
        return public_lookup(row, lookup_preferences(store, scope),
                             store.get(scope, KIND + '_connection', 'status') or {}, connection_dates(store, scope),
                             outreach_records(store, scope))
    return None


def list_lookups(store, scope):
    settings = lookup_preferences(store, scope)
    connection = store.get(scope, KIND + '_connection', 'status') or {}
    dates = connection_dates(store, scope)
    statuses = outreach_records(store, scope)
    return [public_lookup(row, settings, connection, dates, statuses) for row in store.all(scope, KIND)]


class EmployerMismatch(Exception):
    pass


class LookupPaused(Exception):
    pass


class WaitForBudget(Exception):
    def __init__(self, retry_at, message):
        super().__init__(message)
        self.retry_at = retry_at


class RecruiterWorker:
    def __init__(self, store, scope, *, clock=time.time):
        self.store, self.scope, self.clock = store, scope, clock
        self.cache = {}
        self.identity = None
        self.retry_times = {}
        self.halted_reason = None
        published_connection = store.get(scope, KIND + '_connection', 'status') or {}
        self.pause_reason = published_connection.get('message')

    def connection_state(self, message):
        if message != self.pause_reason:
            self.store.put(self.scope, KIND + '_connection', 'status', {'message': message})
            self.pause_reason = message

    def save(self, task):
        task['updated_at'] = now()
        with self.store.db() as db:
            return db.execute('''UPDATE records SET payload=? WHERE scope=? AND kind=? AND id=?
                AND json_extract(payload,'$.enabled') AND json_extract(payload,'$.revision')=?''',
                (json.dumps(task), self.scope, KIND, task['job_id'], task['revision'])).rowcount

    def next_task(self):
        with self.store.db() as db:
            row = db.execute('''SELECT payload FROM records WHERE scope=? AND kind=?
                AND json_extract(payload,'$.employer') IS NOT NULL
                AND json_extract(payload,'$.enabled')
                AND json_extract(payload,'$.stage') IS NOT NULL AND json_extract(payload,'$.ready_at')<=?
                ORDER BY CASE WHEN json_extract(payload,'$.stage') IN ('shared','shared_profile') THEN 2
                    WHEN json_extract(payload,'$.stage')='fallback' THEN 1 ELSE 0 END,
                    COALESCE(json_extract(payload,'$.priority'),0) DESC,
                    json_extract(payload,'$.updated_at'), id LIMIT 1''',
                (self.scope, KIND, self.clock())).fetchone()
        return json.loads(row['payload']) if row else None

    def reserve(self, tool, task=None):
        stamp = self.clock()
        instant = datetime.fromtimestamp(stamp, UTC)
        midnight = instant.replace(hour=0, minute=0, second=0, microsecond=0)
        day = midnight.date().isoformat()
        tomorrow = (midnight + timedelta(days=1)).timestamp()
        with self.store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            if task:
                updated = db.execute('''UPDATE records SET payload=json_set(payload, '$.calls', ?)
                    WHERE scope=? AND kind=? AND id=? AND json_extract(payload,'$.enabled')
                    AND json_extract(payload,'$.revision')=?''',
                    (task['calls'] + 1, self.scope, KIND, task['job_id'], task['revision']))
                if not updated.rowcount:
                    raise LookupPaused
            rows = db.execute('''SELECT id,payload FROM records WHERE scope=? AND kind='monid_quota'
                AND id>=? ORDER BY id''', (self.scope, (midnight - timedelta(days=1)).date().isoformat())).fetchall()
            ledger = {row['id']: json.loads(row['payload']) for row in rows}
            quota = ledger.get(day, {})
            calls = quota.setdefault(tool, [])
            if len(calls) >= SEND_LIMITS[tool]:
                label = {SEARCH: 'searches', PROFILE: 'profile checks', EMAIL: 'work email checks'}[tool]
                raise WaitForBudget(tomorrow, f'You’ve used all {SEND_LIMITS[tool]} free {label} today. '
                                              'Lookup resumes at midnight UTC.')
            limit, seconds, tools = (3, 60, (EMAIL,)) if tool == EMAIL else (50, 3600, (SEARCH, PROFILE))
            recent = sorted(ts for bucket in ledger.values() for kind in tools
                            for ts in bucket.get(kind, []) if ts > stamp - seconds)
            if len(recent) >= limit:
                raise WaitForBudget(recent[-limit] + seconds, 'Waiting for the free Monid rate limit to reset.')
            calls.append(stamp)
            db.execute('''INSERT INTO records VALUES (?, 'monid_quota', ?, ?, ?)
                ON CONFLICT(scope,kind,id) DO UPDATE SET payload=excluded.payload''',
                (self.scope, day, json.dumps(quota), now()))
            db.execute("DELETE FROM records WHERE scope=? AND kind IN ('monid_search','monid_profile') AND json_extract(payload,'$.day')<?",
                       (self.scope, day))
            db.execute("DELETE FROM records WHERE scope=? AND kind='monid_quota' AND id<?", (self.scope, (midnight - timedelta(days=1)).date().isoformat()))

    def call(self, task, api, endpoint, body):
        key = (endpoint, tuple(sorted(body.items())))
        stamp = self.clock()
        self.cache = {k: pair for k, pair in self.cache.items() if pair[0] > stamp}
        if key in self.cache:
            return self.cache[key][1]
        if self.halted_reason:
            raise MonidError(self.halted_reason, stop=True)
        retry_at, message = self.retry_times.get(endpoint, (0, ''))
        if retry_at > stamp:
            raise WaitForBudget(retry_at, message)
        self.reserve(endpoint, task)
        task['calls'] = task.get('calls', 0) + 1
        try:
            output = api.run(endpoint, body)
        except MonidError as exc:
            task['cost_usd'] = exc.cost_usd
            if exc.rate_limited:
                self.retry_times[endpoint] = (exc.retry_at, str(exc))
            if exc.stop:
                self.halted_reason = str(exc)
            raise
        if endpoint == EMAIL or 'keywords' in body:
            self.cache[key] = stamp + 24 * 3600, output
        return output

    def search(self, task, api, title):
        company = task['company']
        day = datetime.fromtimestamp(self.clock(), UTC).date().isoformat()
        cache_id = json.dumps([company.casefold(), title])
        cached = self.store.get(self.scope, 'monid_search', cache_id)
        if cached and cached['day'] == day:
            return cached['people']
        output = self.call(task, api, SEARCH, {'company': company, 'title': title})
        people = search_people(output)
        self.store.put(self.scope, 'monid_search', cache_id, {'day': day, 'people': people})
        return people

    @staticmethod
    def stop(task):
        if task['contacts']:
            task['status'] = 'found'
        else:
            task['status'] = 'no_match'
            if task.get('unverified'):
                task['message'] = 'We couldn’t verify that a recruiter currently works for this company. No draft was created.'
        task['stage'] = None
        for temporary in ('candidates', 'shared_candidate', 'background', 'tries'):
            task.pop(temporary, None)

    def background(self, company):
        result = []
        for fact in profile_facts(self.store, self.scope):
            if not usable(fact) or not isinstance(fact['value'], str):
                continue
            key, value = fact['key'], clean(fact['value'], 100)
            if value and key.startswith('education.') and key.endswith('.school'):
                result.append(('school', value))
            if value and key.startswith('experience.') and key.endswith('.company') and not employer_match(value, company):
                result.append(('employer', value))
        return list(dict.fromkeys(result))

    def verify(self, task, api, url, *, show_email=False):
        """Keep the search hit when a profile is unavailable. Reject conflicting evidence."""
        day = datetime.fromtimestamp(self.clock(), UTC).date().isoformat()
        output = cached_profile(self.store, self.scope, day, url, lambda: self.call(task, api, PROFILE, {'url': url}))
        current = profile_person(output, url)
        if not current:
            return None
        if current['company'] and not employer_match(current['company'], task['company']):
            raise EmployerMismatch
        employer = task['employer']
        actual = current_identity(output)
        match = proof(employer, actual)
        if not match and actual.keys() & employer.keys():
            raise EmployerMismatch
        if not current['company'] or (task['stage'] == 'profile' and not current['title']):
            return None
        if show_email or (not match and 'domain' in employer):
            data = self.call(task, api, EMAIL, {'url': url})
            work = data.get('employer') if isinstance(data, dict) else None
            if isinstance(work, dict):
                name = clean(work.get('name'))
                if name and not employer_match(name, task['company']):
                    raise EmployerMismatch
                domain = identity(work.get('domain'))
                if 'domain' in employer and 'domain' in domain and not proof(employer, domain):
                    raise EmployerMismatch
                match = match or proof(employer, domain)
                if show_email and match and (email := verified_email(data, task['company'], employer.get('domain'))):
                    current['verified_email'] = email
        return {**current, 'profile_checked': True, 'matched_employer': match}

    def update_contact(self, task, current, settings):
        job = task['job']
        matches = rank(job, [current])
        if not matches:
            raise EmployerMismatch
        contact = matches[0][1]
        contact['confirmed'] = bool(current['matched_employer'])
        if contact['confirmed']:
            contact['evidence'].insert(0, f"Current employer matches {current['matched_employer']}.")
            if email := current.get('verified_email'):
                contact['verified_email'] = email
                contact['evidence'].append(EMAIL_PROOF)
            contact['draft'] = outreach(task, contact)
            if settings.get('shared_background'):
                evidence = shared_evidence(current, self.background(job['company']), job['company'])
                if evidence:
                    person = {k: current[k] for k in ('name', 'title', 'linkedin_url')}
                    task['shared_background'].append({**person, 'evidence': evidence})
        task['contacts'] = [contact if row['linkedin_url'] == current['linkedin_url'] else row
                            for row in task['contacts']]
        task['contacts'].sort(key=lambda row: not row['confirmed'])

    def advance(self, task, api, settings):
        stage, job = task['stage'], task['job']
        if stage in ('search', 'fallback'):
            title = 'Recruiter' if stage == 'search' else task['fallback_title']
            ranked = rank(job, self.search(task, api, title))
            if not ranked:
                self.fallback(task, settings)
                return
            task['contacts'] = [dict(contact, confirmed=False) for _, contact, _ in ranked]
            if 'tenant' in task['employer']:
                task['message'] = 'The job board identifies the company by name only. Add its website to check profiles.'
                self.stop(task)
                return
            task['candidates'] = [contact['linkedin_url'] for contact in task['contacts']]
            task['stage'] = 'profile'
        elif stage == 'profile':
            url, *others = task['candidates']
            try:
                current = self.verify(task, api, url, show_email=settings.get('verify_work_email'))
                if current:
                    self.update_contact(task, current, settings)
            except EmployerMismatch:
                task['contacts'] = [row for row in task['contacts'] if row['linkedin_url'] != url]
            if others:
                task['candidates'] = others
            elif task['contacts']:
                self.finish_contacts(task, settings)
            else:
                task['unverified'] = True
                self.fallback(task, settings)
        elif stage == 'shared':
            if not settings.get('shared_background'):
                self.stop(task)
                return
            background = self.background(job['company'])
            if background:
                _, query = background[0]
                output = self.call(task, api, SEARCH, {'company': job['company'], 'keywords': query})
                excluded = {row['linkedin_url'] for row in task['contacts']}
                candidates = [row for row in search_people(output) if row['linkedin_url'] not in excluded
                              and employer_match(row['company'], job['company'])]
                if candidates:
                    task.update(stage='shared_profile', shared_candidate=candidates[0]['linkedin_url'], background=background)
                    return
            self.stop(task)
        elif stage == 'shared_profile':
            if settings.get('shared_background'):
                url = task['shared_candidate']
                try:
                    current = self.verify(task, api, url)
                except EmployerMismatch:
                    current = None
                if current and current['matched_employer']:
                    evidence = shared_evidence(current, task['background'], job['company'])
                    if evidence:
                        task['shared_background'] = [{**{k: current[k] for k in ('name', 'title', 'linkedin_url')},
                                                      'evidence': evidence}]
            self.stop(task)

    def fallback(self, task, settings):
        prior = task.get('fallback_title')
        title = 'Talent Acquisition' if not prior else manager_title(task['job']) if prior == 'Talent Acquisition' else ''
        if title and (not prior or settings.get('shared_background') or settings.get('verify_work_email')):
            task.update(stage='fallback', fallback_title=title)
        else:
            self.finish_contacts(task, settings)

    def finish_contacts(self, task, settings):
        if 'tenant' not in task['employer'] and settings.get('shared_background') and not task['shared_background']:
            task['stage'] = 'shared'
        else:
            self.stop(task)

    def tick(self, api, task=None):
        settings = lookup_preferences(self.store, self.scope)
        if self.pause_reason or not (task := task or self.next_task()):
            return False
        if not task.get('enabled'):
            return False
        if not settings.get('shared_background'):
            task['shared_background'] = []
        task.update(status='searching', ready_at=0)
        task.pop('message', None)
        if not self.save(task):
            return False
        try:
            self.advance(task, api, settings)
            task.pop('tries', None)
        except LookupPaused:
            return False
        except WaitForBudget as exc:
            task.update(status='waiting', ready_at=exc.retry_at, message=str(exc))
        except MonidError as exc:
            if exc.reconnect:
                self.connection_state(str(exc))
            elif exc.retry_at and task.get('tries', 0) < 2:
                task.update(status='waiting', ready_at=exc.retry_at, message=str(exc), tries=task.get('tries', 0) + 1)
            else:
                task.update(status='error', message=str(exc), retry_stage=task['stage'], stage=None)
        self.save(task)
        return True


def run_worker(store, scope, stop):
    from .monid_connection import credential_path, monid_headers

    if not monid_available():
        return
    worker = RecruiterWorker(store, scope)
    with (store.app_path.parent / 'recruiter-worker.lock').open('a', encoding='utf-8') as lease:
        try:
            lock_exclusive(lease, blocking=False)
        except BlockingIOError:
            return
        while not stop.is_set():
            try:
                if task := worker.next_task():
                    headers = monid_headers(store.app_path.parent)
                    if not headers:
                        worker.identity = None
                        worker.connection_state('Connect Monid in Settings to resume.')
                    else:
                        try:
                            revision = credential_path(store.app_path.parent).stat().st_mtime_ns
                        except FileNotFoundError:
                            revision = None
                        identity = tuple(sorted(headers.items())), revision
                        if identity != worker.identity:
                            worker.identity = identity
                            worker.cache.clear()
                            worker.retry_times.clear()
                            worker.halted_reason = None
                            worker.connection_state(None)
                        if not worker.pause_reason:
                            with httpx.Client(base_url=MONID_ORIGIN, headers=headers, timeout=65, trust_env=False) as client:
                                worker.tick(MonidPeople(client, wait=stop.wait), task)
                            continue
            except Exception as exc:
                # Never report provider credentials or payloads to the server log.
                logging.getLogger(__name__).warning('Recruiter lookup worker error (%s)', type(exc).__name__)
            stop.wait(1)
