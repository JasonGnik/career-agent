import hashlib
from datetime import datetime, timedelta, timezone
import pytest
from career_agent.store import Store
from career_agent.applications import (save_application_profile, prepare_application,
    refresh_application, record_application_event, tracker_summary, get_application_profile,
    application_view)

SCOPE = 'local-candidate'
PROFILE = {'first_name': 'Test', 'last_name': 'Candidate', 'email': 'test@example.com'}


def setup(tmp_path, original=True):
    store = Store(tmp_path)
    store.put(SCOPE, 'job', 'job1', {'title': 'Project Coordinator', 'company': 'Example',
        'url': 'https://www.linkedin.com/jobs/view/123456789/', 'availability': 'page_checked',
        'description': 'Coordinate project delivery and updates.'})
    doc = {'name': 'resume.txt', 'text': 'Coordinated customer onboarding projects.'}
    if original:
        path = tmp_path / 'uploads' / 'file1.txt'
        path.parent.mkdir(); path.write_bytes(doc['text'].encode())
        doc['original_file'] = {'storage_key': 'file1.txt', 'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
                                'size': path.stat().st_size, 'media_type': 'text/plain'}
    store.put(SCOPE, 'document', 'resume1', doc)
    save_application_profile(store, SCOPE, PROFILE)
    return store


def submitted(store, id, key='submit'):
    return record_application_event(store, SCOPE, id, 'submitted', idempotency_key=key,
        evidence={'kind': 'user_report', 'text': 'Employer showed application received.'})


def test_prepare_is_not_an_application_and_preserves_base_resume(tmp_path):
    store = setup(tmp_path)
    app = prepare_application(store, SCOPE, 'job1')
    assert app['status'] == 'prepared' and not app['missing_fields']
    assert app['base_resume']['original_available']
    assert app['capability'] == 'preparation_and_manual_tracking'
    assert tracker_summary(store, SCOPE)['totals']['submitted'] == 0
    store.put(SCOPE, 'document', 'resume2', {'name': 'different.txt', 'text': 'A different later resume.'})
    save_application_profile(store, SCOPE, {**PROFILE, 'first_name': 'New'})
    again = prepare_application(store, SCOPE, 'job1', 'resume2')
    assert again['id'] == app['id'] and again['profile']['first_name'] == 'Test'
    assert again['base_resume']['source_id'] == 'resume1'


def test_same_linkedin_posting_with_tracking_url_cannot_duplicate(tmp_path):
    store = setup(tmp_path)
    first = prepare_application(store, SCOPE, 'job1')
    store.put(SCOPE, 'job', 'alias', {'title': 'Other scraped title', 'url': 'https://www.linkedin.com/jobs/view/role-name-123456789/?trackingId=abc'})
    second = prepare_application(store, SCOPE, 'alias')
    assert first['id'] == second['id']
    assert len(store.all(SCOPE, 'application')) == 1


def test_missing_original_and_profile_can_be_refreshed_without_overwriting_history(tmp_path):
    store = setup(tmp_path, original=False)
    save_application_profile(store, SCOPE, {})
    first = prepare_application(store, SCOPE, 'job1')
    assert first['status'] == 'needs_input'
    assert set(first['missing_fields']) == {'first_name', 'last_name', 'email', 'original_resume_file'}
    save_application_profile(store, SCOPE, PROFILE)
    doc = store.get(SCOPE, 'document', 'resume1')
    path = tmp_path / 'uploads' / 'new.pdf'; path.parent.mkdir(); path.write_bytes(b'%PDF example original')
    doc['original_file'] = {'storage_key': 'new.pdf', 'sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'size': path.stat().st_size, 'media_type': 'application/pdf'}
    store.put(SCOPE, 'document', 'resume1', doc)
    second = refresh_application(store, SCOPE, first['id'], expected_version=1)
    assert second['status'] == 'prepared' and second['version'] == 2
    assert not store.get(SCOPE, 'application_revision', first['id'] + ':1')['base_resume']['original_available']
    assert len(second['events']) == 2
    with pytest.raises(ValueError, match='changed'):
        refresh_application(store, SCOPE, first['id'], expected_version=1)


@pytest.mark.parametrize('kind', ['tampered', 'traversal', 'symlink'])
def test_original_file_must_be_local_unchanged_and_not_symlink(tmp_path, kind):
    store = setup(tmp_path)
    doc = store.get(SCOPE, 'document', 'resume1')
    if kind == 'tampered': (tmp_path / 'uploads/file1.txt').write_text('Changed')
    elif kind == 'traversal': doc['original_file']['storage_key'] = '../file1.txt'
    else:
        (tmp_path / 'uploads/link.txt').symlink_to(tmp_path / 'uploads/file1.txt')
        doc['original_file']['storage_key'] = 'link.txt'
    store.put(SCOPE, 'document', 'resume1', doc)
    app = prepare_application(store, SCOPE, 'job1')
    assert not app['base_resume']['original_available']
    assert 'original_resume_file' in app['missing_fields']


def test_submitted_requires_user_evidence_and_is_idempotent(tmp_path):
    store = setup(tmp_path); app = prepare_application(store, SCOPE, 'job1')
    with pytest.raises(ValueError, match='report'):
        record_application_event(store, SCOPE, app['id'], 'submitted', idempotency_key='bad')
    first = submitted(store, app['id']); second = submitted(store, app['id'])
    assert first == second
    assert len(second['events']) == 2 and second['events'][-1]['origin'] == 'user_report'
    with pytest.raises(ValueError, match='different update'):
        record_application_event(store, SCOPE, app['id'], 'interview', idempotency_key='submit')
    with pytest.raises(ValueError, match='cannot be re-prepared'):
        refresh_application(store, SCOPE, app['id'], expected_version=1)


def test_invalid_transition_never_changes_state(tmp_path):
    store = setup(tmp_path); app = prepare_application(store, SCOPE, 'job1')
    with pytest.raises(ValueError, match='Cannot change'):
        record_application_event(store, SCOPE, app['id'], 'accepted', idempotency_key='offer')
    assert application_view(store, SCOPE, app['id'])['status'] == 'prepared'
    submitted(store, app['id'])
    record_application_event(store, SCOPE, app['id'], 'rejected', idempotency_key='no')
    with pytest.raises(ValueError, match='Cannot change'):
        record_application_event(store, SCOPE, app['id'], 'offer', idempotency_key='late')


def test_tracker_counts_first_interview_and_no_response_separately(tmp_path):
    store = setup(tmp_path); first = prepare_application(store, SCOPE, 'job1')
    submitted(store, first['id'])
    record_application_event(store, SCOPE, first['id'], 'interview', idempotency_key='round1')
    record_application_event(store, SCOPE, first['id'], 'interview', idempotency_key='round2')
    record_application_event(store, SCOPE, first['id'], 'offer', idempotency_key='offer')
    record_application_event(store, SCOPE, first['id'], 'accepted', idempotency_key='yes')
    store.put(SCOPE, 'job', 'job2', {'title': 'Coordinator', 'url': 'https://example.com/job/2'})
    second = prepare_application(store, SCOPE, 'job2'); second = submitted(store, second['id'])
    second['submitted_at'] = (datetime.now(timezone.utc) - timedelta(days=21)).isoformat()


    second['submitted_at'] = (datetime.now(timezone.utc) - timedelta(days=22)).isoformat()
    second['events'][-1]['occurred_at'] = second['submitted_at']
    store.put(SCOPE, 'application', second['id'], {k: v for k, v in second.items() if k not in ('id','created_at')})
    summary = tracker_summary(store, SCOPE)
    assert summary['totals'] == {'submitted': 2, 'interview': 1, 'offer': 1, 'accepted': 1, 'rejected': 0}
    assert summary['no_response'] == 1
    assert summary['series'][-1]['submitted'] == 2 and summary['series'][-1]['interview'] == 1
    assert summary['current']['accepted'] == 1


def test_candidate_scope_and_job_quality_are_enforced(tmp_path):
    store = setup(tmp_path)
    with pytest.raises(ValueError, match='observed job'): prepare_application(store, 'other', 'job1')
    with pytest.raises(ValueError, match='Resume not found'): prepare_application(store, SCOPE, 'job1', 'missing')
    store.put(SCOPE, 'job', 'job1', {'url': 'https://example.com/jobs/1', 'review_status': 'blocked'})
    with pytest.raises(ValueError, match='blocked'): prepare_application(store, SCOPE, 'job1')
    assert not store.all(SCOPE, 'application')
    assert get_application_profile(store, 'other')['email'] == ''


def test_closed_posting_cannot_be_prepared(tmp_path):
    store = setup(tmp_path)
    store.put(SCOPE, 'job', 'job1', {'url': 'https://example.com/jobs/1', 'availability': 'closed'})
    with pytest.raises(ValueError, match='no longer'): prepare_application(store, SCOPE, 'job1')


def test_profile_validation_does_not_infer_sensitive_answers(tmp_path):
    store = setup(tmp_path)
    with pytest.raises(ValueError): save_application_profile(store, SCOPE, {**PROFILE, 'email': 'not-an-email'})
    assert get_application_profile(store, SCOPE)['answers'] == {}


@pytest.fixture
def tracker(tmp_path):
    from fastapi.testclient import TestClient
    from career_agent.api import create_app

    app = create_app(tmp_path)
    return app.state.store, TestClient(app)


def tracked_application(store, key, company='Example Co', title='Project Coordinator', status='submitted'):
    stamp = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
    store.put(SCOPE, 'application', key, {
        'job': {'company': company, 'title': title}, 'status': status, 'submitted_at': stamp,
        'updated_at': stamp, 'events': [{'status': 'submitted', 'occurred_at': stamp}]})
    return stamp


@pytest.mark.parametrize(('sender', 'subject', 'body', 'classification', 'status'), [
    ('no-reply@greenhouse-mail.io', 'Thank you for applying to Example Co!',
     'We have received your application for Project Coordinator.', 'confirmation', 'submitted'),
    ('no-reply@hire.lever.co', 'Your application to Example Co',
     'Thanks for applying to the Project Coordinator position. If we do not move forward, we will notify you.', 'confirmation', 'submitted'),
    ('notifications@ashbyhq.com', 'Interview invitation • Example Co',
     'Please choose a time to meet our team for the Project Coordinator role.', 'interview_invite', 'interview'),
    ('notifications@ashbyhq.com', 'Your application to Example Co',
     'If you are available, please schedule an interview for the Project Coordinator role.', 'interview_invite', 'interview'),
    ('example@myworkday.com', 'Update on your application at Example Co',
     'Thank you for applying for R-100 Project Coordinator. We have decided not to move forward with your application.',
     'rejection', 'rejected'),
    ('LinkedIn Jobs <jobs-noreply@linkedin.com>', 'Your application was sent to Example Co',
     '<div>Project <b>Coordinator</b></div><div>Example Co</div><div>Applied just now</div>',
     'confirmation', 'submitted'),
    ('jobs-noreply@linkedin.com', 'Your application was sent to Example Co',
     'Project Coordinator • Example Co', 'confirmation', 'submitted'),
    ('jobs-noreply@linkedin.com', 'Your application was viewed by Example Co',
     'Project Coordinator • Example Co', 'application_viewed', 'submitted'),
    ('jobs-noreply@linkedin.com', 'Your application to Example Co',
     'Thank you for your interest in the Project Coordinator position at Example Co. '
     'Unfortunately, your application was not selected to move forward.', 'rejection', 'rejected'),
], ids=['greenhouse', 'lever', 'ashby', 'ashby-availability', 'workday', 'linkedin-html', 'linkedin-easy-apply', 'linkedin-view', 'linkedin-rejection'])
def test_tracker_mail_templates(tracker, tracker_gmail, sender, subject, body, classification, status):
    store, client = tracker
    stamp = tracked_application(store, 'target')
    tracked_application(store, 'other', title='UX Designer')
    tracker_gmail.add(sender, subject, body + ' private-reference', mime='text/html')
    result = client.post('/applications/sync-gmail').json()
    assert result['updated'] == 1 and not result['unmatched']
    history = client.get('/applications/history').json()
    rows = {row['id']: row for row in history['applications']}
    assert rows['target']['submitted_at'] == stamp
    assert rows['target']['status'] == status
    saved = store.get(SCOPE, 'application', 'target')
    assert saved['events'][-1]['evidence']['classification'] == classification
    assert rows['target']['events'][-1]['evidence']['classification'] == classification
    assert len(rows['other']['events']) == 1
    assert history['application_tracker']['totals']['submitted'] == 2
    assert 'private-reference' not in repr((history, result, saved))
    assert client.post('/applications/sync-gmail').json()['updated'] == 0


def test_watcher_keeps_tracking_after_confirmation(tracker, tracker_gmail):
    from types import SimpleNamespace
    from career_agent.gmail_receipts import watch_receipts

    store, client = tracker
    tracked_application(store, 'target')
    start = datetime.now(timezone.utc) - timedelta(minutes=10)
    for index, subject in enumerate(['Your application was sent to Example Co',
                                    'Example Co viewed your application',
                                    'Your application to Example Co']):
        body = 'Project Coordinator'
        if index == 2:
            body += ' • Unfortunately, we will not be moving forward with your application.'
        tracker_gmail.add('jobs-noreply@linkedin.com', subject, body, received=start + timedelta(minutes=index))
        watch_receipts(store, SCOPE, SimpleNamespace(wait=bool))
    row, = client.get('/applications/history').json()['applications']
    assert row['status'] == 'rejected'
    assert [e['evidence']['classification'] for e in row['events'][1:]] == [
        'confirmation', 'application_viewed', 'rejection']


def test_sync_gmail_orders_updates_preserves_submissions_and_retries(tracker, fake_gmail):
    store, client = tracker
    stamp = tracked_application(store, 'one')
    tracked_application(store, 'two', title='UX Designer')
    subject = 'Example Co • Project Coordinator'
    received = datetime.now(timezone.utc) - timedelta(hours=12)
    for hours, text in [(3, 'We are pursuing other candidates. Private code 123456'),
                        (2, 'We invite you to interview'), (1, 'Application update'),
                        (0, 'Thank you for applying')]:
        fake_gmail.add('sender@example.org', subject, text, received=received + timedelta(hours=hours))
    result = client.post('/applications/sync-gmail').json()
    assert result == dict(updated=4, skipped=0, unmatched=[], truncated=False)
    assert 'after:' in fake_gmail.queries[0] and '-in:sent' in fake_gmail.queries[0]
    row = application_view(store, SCOPE, 'one')
    assert row['status'] == 'rejected' and row['submitted_at'] == stamp
    assert '123456' not in repr((row, result))
    assert [(e['origin'], e['evidence']['kind'], e['evidence']['message_id'],
             e['evidence']['classification'], e['status']) for e in row['events'][1:]] == [
        ('gmail', 'gmail', '3', 'confirmation', 'submitted'),
        ('gmail', 'gmail', '2', 'other_status_update', 'submitted'),
        ('gmail', 'gmail', '1', 'interview_invite', 'interview'),
        ('gmail', 'gmail', '0', 'rejection', 'rejected')]
    assert application_view(store, SCOPE, 'two')['status'] == 'submitted'
    assert tracker_summary(store, SCOPE)['totals'] == dict(submitted=2, interview=1, offer=0, rejected=1, accepted=0)
    assert client.post('/applications/sync-gmail').json()['updated'] == 0
    assert application_view(store, SCOPE, 'one') == row


def test_sync_gmail_reports_missing_ambiguous_and_pre_submission_matches(tracker, fake_gmail):
    store, client = tracker
    tracked_application(store, 'one')
    tracked_application(store, 'two')
    tracked_application(store, 'three', company='Sample')
    for subject in ['Project Coordinator', 'Sample', 'Example Co Project Coordinator',
                    'SampleX Project Coordinator', 'Sample Project CoordinatorPlus']:
        fake_gmail.add('sender@example.org', subject, 'Interview invitation')
    fake_gmail.add('sender@example.org', 'Sample Project Coordinator', 'Interview invitation',
                   received=datetime.now(timezone.utc) - timedelta(days=3))
    assert client.post('/applications/sync-gmail').json() == dict(
        updated=0, skipped=0, unmatched=['5', '0', '1', '2', '3', '4'], truncated=False)
    assert tracker_summary(store, SCOPE)['current'] == {'submitted': 3}


def test_sync_gmail_cannot_override_newer_manual_or_terminal_outcomes(tracker, fake_gmail):
    store, client = tracker
    tracked_application(store, 'one')
    tracked_application(store, 'two', title='Designer', status='withdrawn')
    record_application_event(store, SCOPE, 'one', 'interview', idempotency_key='manual')
    fake_gmail.add('sender@example.org', 'Example Co Project Coordinator', 'Application was unsuccessful',
                   received=datetime.now(timezone.utc) - timedelta(hours=1))
    fake_gmail.add('sender@example.org', 'Example Co Designer', 'Interview invitation')
    assert client.post('/applications/sync-gmail').json()['skipped'] == 2
    assert tracker_summary(store, SCOPE)['current'] == {'interview': 1, 'withdrawn': 1}


def test_gmail_event_requires_message_id_and_cannot_create_a_submission(tracker):
    store, client = tracker
    store.put(SCOPE, 'application', 'one', {'status': 'prepared', 'events': []})
    path = '/applications/one/events'
    received_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    evidence = dict(kind='gmail', classification='confirmation', received_ms=received_ms)
    body = dict(status='submitted', idempotency_key='first', evidence=evidence)
    assert client.post(path, json=body).status_code == 422
    evidence['message_id'] = 'msg'
    assert client.post(path, json=body).status_code == 409
    tracked_application(store, 'one')
    evidence['classification'] = 'interview_invite'
    body['status'] = 'interview'
    first = client.post(path, json=body).json()
    assert first['status'] == 'interview' and first['events'][-1]['origin'] == 'gmail'
    assert client.post(path, json=body).json() == first
    assert client.post(path, json={**body, 'idempotency_key': 'again'}).json() == first
    tracked_application(store, 'two')
    assert client.post('/applications/two/events', json=body).status_code == 409
    assert application_view(store, SCOPE, 'two')['status'] == 'submitted'


def test_sync_gmail_no_submissions_and_reader_error(tracker, monkeypatch):
    from career_agent.google_tools import GoogleTools

    store, client = tracker
    def unavailable(*args):
        raise RuntimeError('private provider details')

    monkeypatch.setattr(GoogleTools, 'service', unavailable)
    assert client.post('/applications/sync-gmail').json()['updated'] == 0
    tracked_application(store, 'one')
    response = client.post('/applications/sync-gmail')
    assert response.status_code == 502 and 'private provider details' not in response.text


def test_legacy_applications_keep_their_submission_date_and_allow_outcomes(tracker, fake_gmail):
    store, client = tracker
    stamp = (datetime.now(timezone.utc) - timedelta(days=21)).isoformat()


    stamp = (datetime.now(timezone.utc) - timedelta(days=22)).isoformat()
    for key in ('manual', 'mail'):
        store.put(SCOPE, 'application', key, {
            'job': {'company': key, 'title': 'Analyst'}, 'status': 'applied', 'submitted_at': stamp})
    before = tracker_summary(store, SCOPE)
    assert before['no_response'] == 2
    assert before['totals']['submitted'] == before['daily'][0]['submitted'] == 2
    assert before['daily'][0]['date'] == datetime.fromisoformat(stamp).astimezone().date().isoformat()
    response = client.post('/applications/manual/events', json={'status': 'offer', 'idempotency_key': 'one'})
    assert response.json()['status'] == 'offer'
    fake_gmail.add('sender@example.org', 'Mail Analyst', 'Thank you for applying')
    assert client.post('/applications/sync-gmail').json()['updated'] == 1
    after = tracker_summary(store, SCOPE)
    assert after['no_response'] == 1
    assert after['daily'] == before['daily']


def test_tracker_followups_save_next_action_and_schedule_next_reminder(tracker):
    store, client = tracker
    tracked_application(store, 'follow-up')
    tracked_application(store, 'terminal', status='rejected')
    initial = client.get('/applications/history').json()['followups']
    assert len(initial) == 1
    assert client.post('/tracker/follow-ups/terminal/sent').status_code == 404
    for date in ('2025-04-04', '2099-02-31'):
        assert client.put('/tracker/follow-ups/follow-up', json={
            'next_action': 'Check application status', 'due_date': date}).status_code == 422
    assert initial[0]['application_id'] == 'follow-up'
    assert initial[0]['next_action'] == 'Send follow-up'
    assert initial[0]['due_date']
    saved = client.put('/tracker/follow-ups/follow-up', json={
        'next_action': 'Check application status', 'due_date': '2099-01-02'})
    assert saved.status_code == 200
    assert saved.json()['next_action'] == 'Check application status'
    assert client.get('/applications/history').json()['followups'][0]['due_date'] == '2099-01-02'
    sent = client.post('/tracker/follow-ups/follow-up/sent')
    assert sent.status_code == 200
    assert sent.json()['next_action'] == 'Wait for response'
    assert sent.json()['sent_at']
    assert client.get('/applications/history').json()['followups'][0]['sent_at'] == sent.json()['sent_at']
    assert sent.json()['due_date'] > datetime.now(timezone.utc).date().isoformat()


def test_history_keeps_outcomes_without_private_materials(tmp_path):
    from fastapi.testclient import TestClient
    from career_agent.api import create_app

    store = setup(tmp_path)
    application = prepare_application(store, SCOPE, 'job1')
    submitted(store, application['id'])
    client = TestClient(create_app(tmp_path))
    history = client.get('/applications/history').json()
    row, = history['applications']
    assert row['job'] == {'title': 'Project Coordinator', 'company': 'Example'}
    assert row['events'][-1]['status'] == 'submitted'
    assert 'text' not in row['events'][-1]['evidence']
    assert not {'form_preview', 'profile', 'base_resume'} & row.keys()
    assert history['application_tracker'] == tracker_summary(store, SCOPE)


def test_import_history_is_atomic_deduplicated_and_preserves_outcomes(tracker):
    store, client = tracker
    old = (datetime.now().date() - timedelta(days=22)).isoformat()
    recent = (datetime.now().date() - timedelta(days=20)).isoformat()
    text = f'company,role,date\n"Test, Inc",Engineer,{old}\nSample,Analyst,{recent}\n'
    assert client.post('/applications/import', json={'csv_text': text + 'broken'}).status_code == 422
    assert not store.all(SCOPE, 'application')
    assert client.post('/applications/import', json={'csv_text': text}).json() == {'added': 2}
    summary = tracker_summary(store, SCOPE)
    assert summary['totals']['submitted'] == sum(day['submitted'] for day in summary['daily']) == 2
    assert summary['no_response'] == 1
    key, = summary['no_response_ids']
    assert store.get(SCOPE, 'application', key)['job']['company'] == 'Test, Inc'
    assert not store.all(SCOPE, 'job')
    assert not store.all(SCOPE, 'submission_attempt')
    record_application_event(store, SCOPE, key, 'offer', idempotency_key='offer')
    record_application_event(store, SCOPE, key, 'accepted', idempotency_key='accepted')
    assert client.post('/applications/import', json={'csv_text': text}).json() == {'added': 0}
    assert tracker_summary(store, SCOPE)['current'] == {'accepted': 1, 'submitted': 1}


def test_tracker_counts_legacy_status_without_inventing_an_interview(tmp_path):
    store = Store(tmp_path)
    for status in ['applied', 'interview', 'offer', 'rejected', 'dry_run_filled']:
        store.put(SCOPE, 'application', status, {'status': status})
    summary = tracker_summary(store, SCOPE)
    assert summary['totals'] == dict(submitted=4, interview=1, offer=1, accepted=0, rejected=1)
    assert sum(day['submitted'] for day in summary['daily']) == 4


def test_legacy_submission_event_uses_first_recorded_date_for_no_reply(tmp_path):
    old = (datetime.now(timezone.utc) - timedelta(days=22)).isoformat()
    row = dict(id='old', status='submitted', created_at=datetime.now(timezone.utc).isoformat(),
               events=[dict(status='submitted', occurred_at=old)])
    result = tracker_summary(Store(tmp_path), SCOPE, rows=[row])
    assert result['no_response_ids'] == ['old']
    assert result['daily'] == [dict(date=datetime.fromisoformat(old).astimezone().date().isoformat(),
                                    submitted=1, dry_run_filled=0)]


def test_tracker_accepts_local_submission_dates(tmp_path):
    row = dict(id='legacy', status='submitted', submitted_at='2020-01-01T12:00:00')
    summary = tracker_summary(Store(tmp_path), SCOPE, rows=[row])
    assert summary['no_response_ids'] == ['legacy']
    assert summary['daily'][0]['date'] == '2020-01-01'


def test_interview_starts_a_new_followup_cycle(tracker):
    store, client = tracker
    tracked_application(store, 'reply')
    assert client.post('/tracker/follow-ups/reply/sent').status_code == 200
    record_application_event(store, SCOPE, 'reply', 'interview', idempotency_key='first-interview')
    reminder, = client.get('/applications/history').json()['followups']
    assert reminder['sent_at'] is None
    assert reminder['next_action'] == 'Send follow-up'


def test_offer_history_only_exposes_posting_pay_and_canonical_source(tracker):
    store, client = tracker
    url = 'https://job-boards.greenhouse.io/example/jobs/123'
    for key, status, route, description in [
        ('direct', 'offer', 'ats_board_seed', ''),
        ('indexed', 'offer', 'freehire_search', 'Annual salary range: $90,000–$120,000 per year.'),
        ('unknown', 'offer', 'freehire_search', ''),
        ('accepted', 'accepted', 'ats_board_seed', ''),
    ]:
        store.put(SCOPE, 'application', key, dict(job_id=key, status=status, job=dict(
            company='Example', title='Data Analyst', route=route, employer_url=url + '?source=private',
            salary='USD 85,000–105,000 per year', description=description + ' Private background.')))
    rows = {r['id']: r['job'] for r in client.get('/applications/history').json()['applications']}
    assert rows['direct']['salary'] == 'USD 85,000–105,000 per year'
    assert rows['direct']['url'] == url
    assert rows['indexed']['salary'] == '$90,000–$120,000 per year'
    assert rows['unknown']['salary'] is None
    assert 'salary' not in rows['accepted']
    assert 'private' not in repr(rows).lower()
