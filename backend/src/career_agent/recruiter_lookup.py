"""Local recruiter research queue, independent of application preparation and fill."""
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from .file_io import lock_exclusive
import json
import logging
import re
import time

import httpx

from .finder.job_key import board_employer, employer_name
from .monid_connection import monid_available, monid_connected
from .monid_people import EMAIL, MONID_ORIGIN, PROFILE, SEARCH, MonidError, MonidPeople
from .profile_facts import profile_facts
from .profile_projection import application_evidence, usable
from .recruiter_cache import cached_profile
from .recruiter_identity import current_identity, identity, posting_identity, proof
from .recruiter_ranking import (clean, employer_match, linkedin_url, manager_title, profile_person, rank,
                                search_people, shared_evidence, verified_email)
from .store import now
from .tailoring_keywords import extract_keywords

KIND = 'recruiter_lookup'
EMAIL_PROOF = 'Monid reports this work email as verified.'
SEND_LIMITS = {SEARCH: 30, PROFILE: 30, EMAIL: 30}
LOOKUP_FIELDS = ('status', 'job_id', 'company', 'job_title', 'contacts', 'shared_background', 'message',
                 'calls', 'cost_usd')


def lookup_preferences(store, scope, *, db=None):
    if db is None:
        row = store.get(scope, 'settings', KIND)
    else:
        raw = db.execute("SELECT payload FROM records WHERE scope=? AND kind='settings' AND id=?",
                         (scope, KIND)).fetchone()
        row = json.loads(raw['payload']) if raw else None
    return row or {}


def draft_context(job, facts):
    evidence = application_evidence(facts)
    names = evidence.get('first_name', [])
    skills = [f['value'] for f in facts if f['key'].startswith('skills.') and usable(f)
              and re.fullmatch(r"[\w+#./& -]{2,35}", f['value'])
              and not re.search(r'\b(no|not|never|without|learning|studying)\b', f['value'], re.I)]
    weights = extract_keywords(job, named_terms=skills) if skills else {}
    return {'signature': clean(names[0]['value'], 60) if names else '',
            'skill': max(weights, key=weights.get, default='')}


def outreach(task, person):
    context = task.get('draft_context', {})
    name = person['name'].split()[0]
    greeting = f"Hi {name}, I’m interested in the {task['job_title']} role at {task['company']}."
    skill = context.get('skill')
    connection = f" The work with {skill} caught my eye." if skill else ''
    question = ('What would you want someone in this role to tackle first?' if person['kind'] == 'hiring_manager'
                else 'Are you the right person to talk to about the opening?')
    signature = f"\n\nThanks,\n{context['signature']}" if context.get('signature') else ''
    return f"{greeting}{connection} {question}{signature}"


def enqueue(store, scope, job_id, job, *, db=None, manual=False, company_url=''):
    company = employer_name(clean(job.get('company')), clean(job.get('employer')))
    title = clean(job.get('title'))
    if not company or not title or board_employer(company) or not monid_available():
        return
    job_id = str(job_id)
    with (store.db() if db is None else nullcontext(db)) as connection:
        automatic = lookup_preferences(store, scope, db=connection).get('enabled', False)
        if not manual and not automatic:
            return
        if not monid_connected(store.app_path.parent):
            return
        employer = posting_identity(job) or identity(company_url)
        record = dict(job_id=job_id, company=company, job_title=title, status='queued', manual=manual, employer=employer,
                      job={'company': company, 'title': title, 'location': clean(job.get('location')),
                           'team': clean(job.get('department')) or clean(job.get('category'))},
                      draft_context=draft_context(job, profile_facts(store, scope, db=connection)),
                      calls=0, cost_usd=0, stage='search', ready_at=0, updated_at=now(), contacts=[], shared_background=[])
        if not employer:
            record.update(status='needs_company', stage=None,
                          message='We couldn’t confirm the company from this posting. No contact or draft was saved.')
        connection.execute('''INSERT INTO records VALUES (?,?,?,?,?)
            ON CONFLICT(scope,kind,id) DO UPDATE SET payload=excluded.payload, created_at=excluded.created_at
            WHERE ? AND (json_extract(records.payload,'$.employer') IS NULL
                OR json_extract(records.payload,'$.status') IN ('needs_company','error','no_match')
                OR (NOT ? AND NOT json_extract(records.payload,'$.manual')
                    AND json_extract(records.payload,'$.stage') IS NOT NULL))''',
            (scope, KIND, job_id, json.dumps(record), record['updated_at'], manual, automatic))


def connection_dates(store, scope):
    return {row['id']: row['connected_at'] for row in store.all(scope, 'linkedin_connection')}


def public_lookup(row, settings, connection, dates):
    result = {field: row[field] for field in LOOKUP_FIELDS if field in row}
    if 'employer' not in row:
        result.update(status='no_match', contacts=[], shared_background=[],
                      message='This older lookup did not verify the company. Run a new lookup to check it.')
        return result
    if not settings.get('shared_background'):
        result['shared_background'] = []
    for contact in result['contacts']:
        if date := dates.get(linkedin_url(contact['linkedin_url'])):
            contact['connected_at'] = date
        if not settings.get('verify_work_email') and contact.pop('verified_email', None):
            contact['evidence'] = [line for line in contact['evidence'] if line != EMAIL_PROOF]
    if not row.get('manual') and not settings.get('enabled') and row.get('stage'):
        result.update(status='paused', message='Recruiter lookup is turned off.')
    elif row.get('stage') and connection.get('message'):
        result.update(status='paused', message=connection['message'])
    return result


def lookup_view(store, scope, job_id):
    row = store.get(scope, KIND, str(job_id))
    if row:
        return public_lookup(row, lookup_preferences(store, scope),
                             store.get(scope, KIND + '_connection', 'status') or {}, connection_dates(store, scope))
    return None


def list_lookups(store, scope):
    settings = lookup_preferences(store, scope)
    connection = store.get(scope, KIND + '_connection', 'status') or {}
    dates = connection_dates(store, scope)
    return [public_lookup(row, settings, connection, dates) for row in store.all(scope, KIND)]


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
        self.store.put(self.scope, KIND, task['job_id'], task)

    def next_task(self):
        automatic = lookup_preferences(self.store, self.scope).get('enabled', False)
        with self.store.db() as db:
            row = db.execute('''SELECT payload FROM records WHERE scope=? AND kind=?
                AND json_extract(payload,'$.employer') IS NOT NULL
                AND (? OR json_extract(payload,'$.manual'))
                AND json_extract(payload,'$.stage') IS NOT NULL AND json_extract(payload,'$.ready_at')<=?
                ORDER BY CASE WHEN json_extract(payload,'$.stage') IN ('shared','shared_profile') THEN 2
                    WHEN json_extract(payload,'$.stage')='fallback' THEN 1 ELSE 0 END,
                    json_extract(payload,'$.updated_at'), id LIMIT 1''',
                (self.scope, KIND, automatic, self.clock())).fetchone()
        return json.loads(row['payload']) if row else None

    def reserve(self, tool):
        stamp = self.clock()
        instant = datetime.fromtimestamp(stamp, UTC)
        midnight = instant.replace(hour=0, minute=0, second=0, microsecond=0)
        day = midnight.date().isoformat()
        tomorrow = (midnight + timedelta(days=1)).timestamp()
        with self.store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            rows = db.execute('''SELECT id,payload FROM records WHERE scope=? AND kind='monid_quota'
                AND id>=? ORDER BY id''', (self.scope, (midnight - timedelta(days=1)).date().isoformat())).fetchall()
            ledger = {row['id']: json.loads(row['payload']) for row in rows}
            quota = ledger.get(day, {})
            calls = quota.setdefault(tool, [])
            if len(calls) >= SEND_LIMITS[tool]:
                raise WaitForBudget(tomorrow, 'Free daily lookup limit reached. Resumes at midnight UTC.')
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
        if (retry_at := self.retry_times.get(endpoint, 0)) > stamp:
            raise WaitForBudget(retry_at, 'Waiting for Monid to accept more free calls.')
        self.reserve(endpoint)
        task['calls'] = task.get('calls', 0) + 1
        try:
            output = api.run(endpoint, body)
        except MonidError as exc:
            task['cost_usd'] = exc.cost_usd
            if exc.rate_limited:
                self.retry_times[endpoint] = exc.retry_at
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
    def stop(task, *, error=None):
        if task['contacts']:
            task['status'] = 'found'
        elif task['shared_background']:
            task['status'] = 'no_match'
            error = error or 'No recruiter or hiring manager matched this role.'
        else:
            task['status'] = 'error' if error else 'no_match'
        if error:
            task['message'] = str(error)
        elif task.get('unverified') and not task['contacts']:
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
        day = datetime.fromtimestamp(self.clock(), UTC).date().isoformat()
        output = cached_profile(self.store, self.scope, day, url, lambda: self.call(task, api, PROFILE, {'url': url}))
        current = profile_person(output, url)
        if not current or not employer_match(current['company'], task['company']):
            return None
        employer = task['employer']
        actual = current_identity(output.get('profile', output))
        match = proof(employer, actual)
        if not match and actual.keys() & employer.keys():
            return None
        if show_email or (not match and 'domain' in employer):
            data = self.call(task, api, EMAIL, {'url': url})
            work = data.get('employer') if isinstance(data, dict) else None
            if isinstance(work, dict):
                name = clean(work.get('name'))
                if name and not employer_match(name, task['company']):
                    return None
                domain = identity(work.get('domain'))
                if 'domain' in employer and 'domain' in domain and not proof(employer, domain):
                    return None
                match = match or proof(employer, domain)
                if show_email and match and (email := verified_email(data, task['company'], employer.get('domain'))):
                    current['verified_email'] = email
        if match:
            return {**current, 'profile_checked': True, 'matched_employer': match}
        return None

    def advance(self, task, api, settings):
        stage, job = task['stage'], task['job']
        if stage in ('search', 'fallback'):
            title = 'Recruiter' if stage == 'search' else task['fallback_title']
            ranked = rank(job, self.search(task, api, title))
            if ranked:
                task['candidates'] = [row['linkedin_url'] for _, _, row in ranked[:3]]
                task['stage'] = 'profile'
            else:
                self.fallback(task, settings)
        elif stage == 'profile':
            url, *others = task['candidates']
            current = self.verify(task, api, url, show_email=settings.get('verify_work_email'))
            confirmed = rank(job, [current]) if current else []
            if not confirmed:
                task['unverified'] = True
                if others:
                    task['candidates'] = others
                else:
                    self.fallback(task, settings)
                return
            contact = confirmed[0][1]
            contact['evidence'].insert(0, f"Current employer matches {current['matched_employer']}.")
            if email := current.get('verified_email'):
                contact['verified_email'] = email
                contact['evidence'].append(EMAIL_PROOF)
            task['contacts'] = [contact]
            if settings.get('shared_background'):
                evidence = shared_evidence(current, self.background(job['company']), job['company'])
                if evidence:
                    task['shared_background'] = [{**{k: current[k] for k in ('name', 'title', 'linkedin_url')},
                                                  'evidence': evidence}]
            self.finish_contacts(task, settings)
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
                current = self.verify(task, api, url)
                if current:
                    evidence = shared_evidence(current, task['background'], job['company'])
                    if evidence:
                        task['shared_background'] = [{**{k: current[k] for k in ('name', 'title', 'linkedin_url')},
                                                      'evidence': evidence}]
            self.stop(task)

    def fallback(self, task, settings):
        prior = task.get('fallback_title')
        title = 'Talent Acquisition' if not prior else manager_title(task['job']) if prior == 'Talent Acquisition' else ''
        if title and (settings.get('shared_background') or settings.get('verify_work_email')):
            task.update(stage='fallback', fallback_title=title)
        else:
            self.finish_contacts(task, settings)

    def finish_contacts(self, task, settings):
        if settings.get('shared_background') and not task['shared_background']:
            task['stage'] = 'shared'
        else:
            self.stop(task)

    def tick(self, api, task=None):
        settings = lookup_preferences(self.store, self.scope)
        if self.pause_reason or not (task := task or self.next_task()):
            return False
        if not task.get('manual') and not settings.get('enabled'):
            return False
        if not settings.get('shared_background'):
            task['shared_background'] = []
        task.update(status='searching', ready_at=0)
        task.pop('message', None)
        self.save(task)
        try:
            self.advance(task, api, settings)
            task.pop('tries', None)
        except WaitForBudget as exc:
            task.update(status='waiting', ready_at=exc.retry_at, message=str(exc))
        except MonidError as exc:
            if exc.reconnect:
                self.connection_state(str(exc))
            elif exc.retry_at and task.get('tries', 0) < 2:
                task.update(status='waiting', ready_at=exc.retry_at, message=str(exc), tries=task.get('tries', 0) + 1)
            else:
                self.stop(task, error=exc)
        for person in task['contacts']:
            person['draft'] = outreach(task, person)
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
