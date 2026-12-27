"""Local application preparation and evidence-labelled outcome tracking.

No browser navigation, form filling, model call or external submission happens here.
Original documents and every preparation revision remain immutable. Tracker events
are appended atomically with status updates; retries use client idempotency keys.
"""
import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal, TypedDict
from pydantic import Field, StrictBool, field_validator
from .models import StrictModel
from .search_policy import posting_identity
from .store import now, ident

OutcomeStatus = Literal['submitted', 'interview', 'offer', 'accepted', 'rejected', 'withdrawn']
LetterVoice = Literal['direct', 'warm', 'formal']
MILESTONES = ('submitted', 'interview', 'offer', 'accepted', 'rejected')
TRANSITIONS = {
    'needs_input': {'submitted', 'withdrawn'}, 'prepared': {'submitted', 'withdrawn'},
    'submitted': {'interview', 'offer', 'rejected', 'withdrawn'},
    'interview': {'interview', 'offer', 'rejected', 'withdrawn'},
    'offer': {'accepted', 'rejected', 'withdrawn'},
    'needs_manual': {'submitted','withdrawn'}, 'dry_run_filled': {'submitted','withdrawn'},
    'verification_pending': {'submitted'}, 'submission_unconfirmed': {'submitted'},
    'accepted': set(), 'rejected': set(), 'withdrawn': set(),
}


class AnnualSalary(StrictModel):
    amount: int = Field(ge=0)
    currency: str = Field(pattern=r'^[A-Z]{3}$')


class AnswerPreferences(TypedDict, total=False):
    willing_any_location: StrictBool
    accept_compensation: StrictBool
    agree_acknowledgements: StrictBool
    no_referrals: StrictBool
    no_conflicts: StrictBool
    draft_unverified: StrictBool
    criminal_history: StrictBool
    ever_held_clearance: StrictBool
    over_18: StrictBool
    gpa: str
    preferred_name: str
    languages: str
    address_type: str


class ApplicationProfile(StrictModel):
    first_name: str = Field(default='', max_length=100)
    last_name: str = Field(default='', max_length=100)
    email: str = Field(default='', max_length=254)
    phone: str = Field(default='', max_length=80)
    phone_country: str = Field(default='', max_length=100)
    phone_country_code: str = Field(default='', max_length=10)
    location: str = Field(default='', max_length=200)
    street_address: str = Field(default='', max_length=200)
    city: str = Field(default='', max_length=100)
    state: str = Field(default='', max_length=100)
    postal_code: str = Field(default='', max_length=30)
    linkedin_url: str = Field(default='', max_length=500)
    country: str = Field(default='', max_length=100)
    github_url: str = Field(default='', max_length=500)
    portfolio_url: str = Field(default='', max_length=500)
    website: str = Field(default='', max_length=500)
    current_company: str = Field(default='', max_length=200)
    recent_company: str = Field(default='', max_length=200)
    current_title: str = Field(default='', max_length=200)
    start_date: str = Field(default='', pattern=r'^$|^\d{4}-\d{2}-\d{2}$')
    notice_period: str = Field(default='', max_length=200)
    # A search floor does not authorize quoting that figure to an employer.
    salary_expectation: AnnualSalary | None = None
    cover_letters: bool | None = None
    cover_letter_voice: str | None = Field(default=None, max_length=4000)
    willing_to_relocate: bool | None = None
    has_restrictive_agreement: bool | None = None
    # These facts apply only to the specified work country.
    work_countries: list[str] | None = Field(default=None, max_length=50)
    work_authorization: dict[str, bool] = Field(default_factory=dict, max_length=50)
    visa_sponsorship: dict[str, bool] = Field(default_factory=dict, max_length=50)
    answer_preferences: AnswerPreferences = Field(default_factory=dict)
    eeo: dict[str, str] = Field(default_factory=dict, max_length=25)
    answers: dict[str, str] = Field(default_factory=dict, max_length=40)

    @field_validator('first_name', 'last_name', 'email', 'phone', 'phone_country', 'phone_country_code', 'location')
    @classmethod
    def clean(cls, value):
        return value.strip()

    @field_validator('email')
    @classmethod
    def valid_email(cls, value):
        if value and not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', value):
            raise ValueError('Enter a valid email address')
        return value

    @field_validator('answers')
    @classmethod
    def bounded_answers(cls, value):
        if any(not k.strip() or len(k) > 200 or len(v) > 2000 for k, v in value.items()):
            raise ValueError('Answer labels must be 1–200 characters and answers at most 2000')
        return value


class PrepareApplicationRequest(StrictModel):
    job_id: str = Field(min_length=1, max_length=200)
    document_id: str | None = Field(default=None, max_length=200)


class RefreshApplicationRequest(StrictModel):
    expected_version: int = Field(ge=1)
    document_id: str | None = Field(default=None, max_length=200)


class UserReportEvidence(StrictModel):
    kind: Literal['user_report'] = 'user_report'
    text: str = Field(min_length=1, max_length=2000)
    url: str | None = Field(default=None, max_length=2000)

    @field_validator('text')
    @classmethod
    def nonblank(cls, value):
        if not value.strip(): raise ValueError('Evidence must describe what was observed')
        return value.strip()

    @field_validator('url')
    @classmethod
    def valid_url(cls, value):
        if value is not None and not re.match(r'^https?://[^\s]+$', value):
            raise ValueError('Evidence URL must be an HTTP or HTTPS link')
        return value


class GmailEvidence(StrictModel):
    kind: Literal['gmail']
    message_id: str = Field(pattern=r'^[a-zA-Z0-9_-]{1,94}$')
    classification: Literal['rejection', 'interview_invite', 'confirmation', 'application_viewed', 'other_status_update']
    received_ms: int = Field(gt=0)


ApplicationEvidence = UserReportEvidence | GmailEvidence
GMAIL_OUTCOME = {'interview_invite': 'interview', 'rejection': 'rejected'}


class ApplicationEventRequest(StrictModel):
    status: OutcomeStatus
    note: str = Field(default='', max_length=2000)
    idempotency_key: str = Field(min_length=1, max_length=100)
    evidence: ApplicationEvidence | None = None


def save_application_profile(store, scope, profile):
    parsed = ApplicationProfile.model_validate(profile).model_dump()
    from .profile_facts import save_compatibility_profile
    return save_compatibility_profile(store, scope, parsed)


def get_application_profile(store, scope):
    from .profile_facts import profile_facts
    from .profile_projection import project_application
    return project_application(profile_facts(store, scope))


def letter_tone(style):
    for tone in ('formal', 'warm'):
        if tone in (style or '').lower().split():
            return tone
    return 'direct'


def save_letter_settings(store, scope, values):
    from .profile_facts import _manual_fact, _replace

    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        profile = get_application_profile(store, scope)
        for key, value in values.items():
            if value != profile[key]:
                _replace(db, scope, _manual_fact('application.' + key, value), now())


def _original(store, document):
    original = document.get('original_file') or {}
    key = original.get('storage_key', '')
    # A path, symlink, changed file, or a metadata-only entry is never upload-ready.
    if not isinstance(key, str) or not key or Path(key).name != key: return None
    path = store.app_path.parent / 'uploads' / key
    if path.is_symlink() or not path.is_file(): return None
    if path.stat().st_size > 5_000_000: return None
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != original.get('sha256'): return None
    return {k: original[k] for k in ('storage_key', 'sha256', 'size', 'media_type') if k in original}


def _resume(store, scope, document_id=None):
    documents = store.all(scope, 'document')
    document = store.get(scope, 'document', document_id) if document_id else next(iter(documents), None)
    if not document:
        if document_id: raise ValueError('Resume not found in this candidate scope')
        return None
    text = document.get('text', '')
    original = _original(store, document)
    return {'source_id': document['id'], 'name': document['name'], 'text': text,
            'text_sha256': hashlib.sha256(text.encode()).hexdigest(),
            'original_file': original, 'original_available': bool(original)}


def _missing(profile, resume):
    fields = [k for k in ('first_name', 'last_name', 'email') if not profile.get(k)]
    if not resume: fields.append('resume')
    elif not resume.get('original_available'): fields.append('original_resume_file')
    return fields


def _write(db, scope, kind, id, payload, stamp):
    db.execute('INSERT INTO records VALUES (?,?,?,?,?) ON CONFLICT(scope,kind,id) DO UPDATE SET payload=excluded.payload',
               (scope, kind, id, json.dumps(payload), stamp))


def _payload(row):
    return {'id': row['id'], **json.loads(row['payload']), 'created_at': row['created_at']}


def prepare_application(store, scope, job_id, document_id=None):
    """Idempotently freeze one job/resume/profile; preparing is not applying."""
    job = store.get(scope, 'job', job_id)
    if not job or job.get('is_fixture'): raise ValueError('Choose an observed job')
    store.assert_job_usable(scope, job)
    if job.get('availability') in ('closed', 'unavailable'): raise ValueError('Job is no longer available')
    identity = posting_identity(job.get('url', '')) or 'job:' + job_id
    app_id = 'app:' + hashlib.sha256(identity.encode()).hexdigest()[:24]
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        prior_rows = db.execute("SELECT * FROM records WHERE scope=? AND kind='application'", (scope,)).fetchall()
        for prior_row in prior_rows:
            prior = _payload(prior_row)
            if prior['id'] == app_id or prior.get('job_id') == job_id or (prior.get('url') and posting_identity(prior['url']) == identity):
                return prior
        profile, resume = get_application_profile(store, scope), _resume(store, scope, document_id)
        missing = _missing(profile, resume)
        stamp = now()
        status = 'needs_input' if missing else 'prepared'
        event = {'id': ident(), 'status': status, 'occurred_at': stamp, 'origin': 'preparation',
                 'note': 'Base resume and profile snapshot prepared; no external action taken.', 'evidence': None}
        payload = {'job_id': job_id, 'url': job.get('url', ''), 'job': {k: job.get(k) for k in ('id', 'title', 'company', 'url', 'description')},
                   'status': status, 'base_resume': resume, 'profile': profile, 'missing_fields': missing,
                   'version': 1, 'updated_at': stamp, 'events': [event],
                   'capability': 'preparation_and_manual_tracking',
                   'limitations': ['Employer form has not been inspected or filled.',
                                   'Employer-specific questions and accepted resume formats still need verification.']}
        _write(db, scope, 'application_revision', app_id + ':1', {'application_id': app_id, **payload}, stamp)
        _write(db, scope, 'application', app_id, payload, stamp)
    return {'id': app_id, **payload, 'created_at': stamp}


def refresh_application(store, scope, id, expected_version, document_id=None):
    """Explicitly create a new preparation revision without rewriting history."""
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute("SELECT * FROM records WHERE scope=? AND kind='application' AND id=?", (scope, id)).fetchone()
        if not row: raise ValueError('Application not found')
        current = _payload(row)
        if db.execute("SELECT 1 FROM records WHERE scope=? AND kind='submission_attempt' AND id=?", (scope,id)).fetchone():
            raise ValueError('An existing submission attempt requires receipt reconciliation')
        if current['status'] not in ('prepared', 'needs_input'): raise ValueError('A submitted or closed application cannot be re-prepared')
        if current['version'] != expected_version: raise ValueError('Preparation changed; reload before refreshing')
        job = store.get(scope, 'job', current['job_id'])
        if not job: raise ValueError('Job not found')
        store.assert_job_usable(scope, job)
        if job.get('availability') in ('closed', 'unavailable'): raise ValueError('Job is no longer available')
        original_id = (current.get('base_resume') or {}).get('source_id')
        profile = get_application_profile(store, scope)
        resume = _resume(store, scope, document_id or original_id)
        missing, stamp = _missing(profile, resume), now()
        status = 'needs_input' if missing else 'prepared'
        event = {'id': ident(), 'status': status, 'occurred_at': stamp, 'origin': 'preparation',
                 'note': 'User refreshed preparation from current profile and chosen resume.', 'evidence': None}
        payload = {k: v for k, v in current.items() if k not in ('id', 'created_at')}
        payload.update(job={k:job.get(k) for k in ('id','title','company','url','description')}, url=job.get('url',''),
                       profile=profile, base_resume=resume, missing_fields=missing, status=status,
                       version=current['version'] + 1, updated_at=stamp, events=[*current['events'], event])
        _write(db, scope, 'application_revision', id + ':' + str(payload['version']), {'application_id': id, **payload}, stamp)
        _write(db, scope, 'application', id, payload, stamp)
    return {'id': id, **payload, 'created_at': current['created_at']}


def record_application_event(store, scope, id, status, note='', idempotency_key='', evidence=None):
    request = ApplicationEventRequest(status=status, note=note, idempotency_key=idempotency_key, evidence=evidence)
    application, _ = _append_event(store, scope, id, request)
    if status == 'submitted':
        from .submitted_voice import flush_submissions
        flush_submissions(store, scope)
    return application


def _append_event(store, scope, id, request: ApplicationEventRequest | GmailEvidence):
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute("SELECT * FROM records WHERE scope=? AND kind='application' AND id=?", (scope, id)).fetchone()
        if not row: raise ValueError('Application not found')
        current = _payload(row)
        previous = 'submitted' if current['status'] == 'applied' else current['status']
        if isinstance(request, GmailEvidence):
            request = ApplicationEventRequest(status=GMAIL_OUTCOME.get(request.classification, previous),
                                              idempotency_key='gmail:' + request.message_id, evidence=request)
        args = request.model_dump()
        status = request.status
        mail = request.evidence if isinstance(request.evidence, GmailEvidence) else None
        if mail:
            args['evidence']['text'] = mail.classification.replace('_', ' ')
        for prior in current.get('events', []):
            if prior.get('idempotency_key') == args['idempotency_key']:
                if any(prior.get(k) != args[k] for k in ('status', 'note', 'evidence')):
                    raise ValueError('Idempotency key was already used for a different update')
                return current, False
        instant = datetime.now(timezone.utc)
        stamp = occurred_at = instant.isoformat()
        if mail:
            seen = db.execute("SELECT payload FROM records WHERE scope=? AND kind='gmail_message' AND id=?",
                              (scope, mail.message_id)).fetchone()
            if seen:
                if json.loads(seen['payload'])['application_id'] != id:
                    raise ValueError('Gmail message was already recorded on another application')
                return current, False
            if not current.get('submitted_at') or previous not in ('submitted', 'interview'):
                raise ValueError('Gmail can only update active, submitted applications')
            if status != GMAIL_OUTCOME.get(mail.classification, previous):
                raise ValueError('Gmail classification does not support this change')
            last = datetime.fromisoformat(current.get('updated_at') or current['submitted_at'])
            if not int(last.timestamp() * 1000) <= mail.received_ms <= int(instant.timestamp() * 1000):
                raise ValueError('Gmail update is outside the active application window')
            occurred_at = datetime.fromtimestamp(mail.received_ms / 1000, timezone.utc).isoformat()
            _write(db, scope, 'gmail_message', mail.message_id, {'application_id': id}, stamp)
        elif status not in TRANSITIONS.get(previous, set()):
            raise ValueError(f"Cannot change {current['status']} to {status}")
        elif status == 'submitted' and not args['evidence']:
            raise ValueError('Submission requires your report of a completed external application; preparing is not submitting')
        event = {'id': ident(), **args, 'occurred_at': occurred_at, 'origin': 'gmail' if mail else 'user_report'}
        payload = {k: v for k, v in current.items() if k not in ('id', 'created_at')}
        payload.update(status=status, updated_at=occurred_at, events=[*current.get('events', []), event])
        if status == 'submitted' and not mail:
            payload['submitted_at'] = stamp
            if current['status'] in ('verification_pending', 'submission_unconfirmed'):
                card_row = db.execute("SELECT payload FROM records WHERE scope=? AND kind='apply_card' AND id=?",
                                      (scope, id)).fetchone()
                if card_row and (card := json.loads(card_row[0]))['status'] == current['status']:
                    card.update(status=status, reason='', updated_at=stamp, version=card['version'] + 1)
                    payload['version'] = card['version']
                    _write(db, scope, 'apply_card', id, card, stamp)
                    _write(db, scope, 'pending_voice', id, {}, stamp)
        _write(db, scope, 'application', id, payload, stamp)
        if status == "interview" and (not mail or mail.classification == "interview_invite"):
            _write(db, scope, "tracker_followup", id, {}, stamp)
    return {'id': id, **payload, 'created_at': current['created_at']}, True


def sync_gmail(store, scope, *, receipts_since=None, page_token=None):
    from .google_tools import GoogleTools
    from .linkedin_connections import sync_connections

    google = GoogleTools(store.app_path.parent)
    result = dict(updated=0, unmatched=[], skipped=0, truncated=False)
    if receipts_since is not None and not google.status(refresh=False)['connected']:
        return result
    since_ms = int(receipts_since.timestamp() * 1000) if receipts_since is not None else None
    applications = []
    active = set()
    seen = set()
    for row in list_applications(store, scope):
        job = row.get('job') or {}
        if row.get('submitted_at') and job.get('company') and job.get('title'):
            submitted = int(datetime.fromisoformat(row['submitted_at']).timestamp() * 1000)
            applications.append((row['id'], submitted, job['company'], job['title']))
            if receipts_since is not None:
                gmail = [event['evidence'] for event in row.get('events', [])
                         if event.get('origin') == 'gmail' and event.get('evidence')]
                seen.update(evidence.get('message_id') for evidence in gmail)
                if row['status'] in ('submitted', 'applied', 'interview'):
                    active.add(row['id'])
    updates = []
    try:
        if applications and (since_ms is None or active):
            options = {} if since_ms is None else dict(since_ms=since_ms, seen=seen, pages=4, page_token=page_token)
            updates, next_page = google.tracker_messages(applications, **options)
            result['truncated'] = bool(next_page)
            if since_ms is not None:
                result['next_page'] = next_page
    except Exception:
        raise ValueError('Could not read Gmail. Check your Google connection and try again.') from None
    for update in updates:
        key = update.pop('application_id')
        if receipts_since is not None and (key not in active or update['classification'] == 'other_status_update'):
            continue
        if not key:
            result['unmatched'].append(update['message_id'])
            continue
        try:
            _, changed = _append_event(store, scope, key, GmailEvidence(kind='gmail', **update))
        except ValueError:
            result['skipped'] += 1
            continue
        result['updated' if changed else 'skipped'] += 1
    if not page_token:
        try:
            connected, truncated = sync_connections(store, scope, google, since_ms)
        except Exception:
            raise ValueError('Could not check LinkedIn connections in Gmail. Try syncing again.') from None
        if connected:
            result['connected'] = connected
        result['truncated'] |= truncated
    return result


def application_view(store, scope, id):
    return store.get(scope, 'application', id)


def list_applications(store, scope):
    return store.all(scope, 'application')


def offer_posting(job):
    from .ats_schema import parse_deck_posting
    from .deck_answers import posting_salary

    source = parse_deck_posting(job.get('employer_url') or job.get('url'))
    if not source:
        return {}
    url = source.apply_url
    if source.ats in ('lever', 'ashby'):
        url = url.rsplit('/', 1)[0]
    # Aggregator pay fields can be estimates. Only quote the posting text for those.
    salary = job.get('salary') if job.get('route') in ('ats_board_seed', 'job_link', 'public_boards') else None
    return {'url': url, 'salary': posting_salary({'salary': salary, 'description': job.get('description')}) or None}


def tracker_history(store, scope):
    from .receipts import receipt_summaries
    from .tracker_followups import next_actions
    from .google_tools import GoogleTools

    rows = list_applications(store, scope)
    applications = []
    for row in rows:
        item = {key: row[key] for key in ('id', 'job_id', 'status', 'version', 'cost_usd',
                                           'submitted_at', 'updated_at', 'created_at') if key in row}
        job = row.get('job') or {}
        item['job'] = {key: job.get(key) or '' for key in ('company', 'title')}
        if row.get('status') == 'offer':
            item['job'].update(offer_posting(job))
        item['events'] = []
        for event in row.get('events', []):
            entry = {key: event.get(key) for key in ('id', 'status', 'occurred_at', 'origin')}
            if evidence := event.get('evidence'):
                entry['evidence'] = {key: evidence.get(key) for key in ('kind', 'url')}
                if evidence.get('kind') == 'gmail':
                    entry['evidence']['classification'] = evidence.get('classification')
            item['events'].append(entry)
        applications.append(item)
    gmail_connected = GoogleTools(store.app_path.parent).status(refresh=False)['connected']
    return dict(applications=applications, receipts=receipt_summaries(store, scope),
                application_tracker=tracker_summary(store, scope, rows=rows),
                followups=next_actions(store, scope, applications),
                gmail_connected=gmail_connected)


def tracker_summary(store, scope, no_response_days=21, *, rows=None):
    """Cumulative first milestones, plus age-based no response (never rejection)."""
    if not isinstance(no_response_days, int) or not 1 <= no_response_days <= 365:
        raise ValueError('No-response window must be 1–365 days')
    if rows is None:
        rows = list_applications(store, scope)
    totals = {k: 0 for k in MILESTONES}
    current, increments = {}, {}
    instant = datetime.now(timezone.utc)
    daily = {}
    no_response = []
    for row in rows:
        status = row.get('status', 'needs_input')
        current[status] = current.get(status, 0) + 1
        seen = set()
        events = row.get('events', [])
        submitted_at = row.get('submitted_at')
        if submitted_at:
            events = [dict(status='submitted', occurred_at=submitted_at), *events]
        elif status in (*MILESTONES, 'applied') and row.get('created_at'):
            events = [*events, dict(status='submitted', occurred_at=row['created_at'])]
        if status in MILESTONES and (last_update := row.get('updated_at') or row.get('created_at')):
            events = [*events, dict(status=status, occurred_at=last_update)]
        for event in events:
            if event.get('origin') == 'gmail' and (event.get('evidence') or {}).get('classification') not in GMAIL_OUTCOME:
                continue
            milestone = event.get('status')
            if milestone in seen or (milestone not in totals and milestone != 'dry_run_filled'):
                continue
            seen.add(milestone)
            if milestone == 'submitted':
                submitted_at = event['occurred_at']
            stamp = datetime.fromisoformat(event['occurred_at']).astimezone().date().isoformat()
            if milestone in ('submitted', 'dry_run_filled'):
                daily.setdefault(stamp, dict(submitted=0, dry_run_filled=0))[milestone] += 1
                if milestone == 'dry_run_filled':
                    continue
            increments.setdefault(stamp, {k: 0 for k in MILESTONES})[milestone] += 1
            totals[milestone] += 1
        if status in ('submitted', 'applied') and submitted_at and datetime.fromisoformat(submitted_at).astimezone() <= instant - timedelta(days=no_response_days):
            no_response.append(row['id'])
    running, series = {k: 0 for k in MILESTONES}, []
    for date in sorted(increments):
        for key in running: running[key] += increments[date][key]
        series.append({'date': date, **running})
    return {'daily': [dict(date=k, **daily[k]) for k in sorted(daily)],
            'cost_usd': sum(r.get('cost_usd', 0) for r in rows), 'totals': totals, 'current': current, 'no_response': len(no_response), 'no_response_ids': no_response,
            'no_response_days': no_response_days, 'series': series, 'timezone': 'local',
            'counting': 'First milestone per application. Submissions use employer confirmation or a manual report. No response counts aged pending applications.'}
