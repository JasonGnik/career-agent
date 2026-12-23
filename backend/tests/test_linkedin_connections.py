from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from career_agent.api import LOCAL_SCOPE, create_app
from career_agent.gmail_receipts import watch_receipts
from career_agent.google_tools import GoogleTools
from career_agent.linkedin_connections import sync_connections
from career_agent.store import Store

PROFILE = 'https://www.linkedin.com/in/example-recruiter'
SENDER = 'Taylor Example via LinkedIn <invitations@linkedin.com>'


def recruiter(store, key='1', *, profile=PROFILE, company='Example Studio'):
    store.put(LOCAL_SCOPE, 'recruiter_lookup', key, dict(
        job_id=key, status='found', employer={}, company=company, job_title='Designer', shared_background=[],
        contacts=[dict(name='Taylor Example', linkedin_url=profile, draft='Hi Taylor')]))


def test_acceptance_on_saved_jobs_without_an_application(tmp_path, tracker_gmail):
    client = TestClient(create_app(tmp_path))
    store = client.app.state.store
    recruiter(store)
    recruiter(store, '2')
    recruiter(store, '3', profile=PROFILE + '-other')
    received = (datetime.now(UTC) - timedelta(days=12)).replace(microsecond=0)
    tracker_gmail.add(SENDER, 'Start a conversation with your new connection', '''
        <p>Taylor Example has accepted your invitation. Let's start a conversation.</p>
        <a href="https://www.linkedin.com/comm/in/Example-Recruiter/?trk=private-value">Message</a>
        <p>People you may know</p><a href="https://www.linkedin.com/in/example-recruiter-other">Taylor Example</a>
        ''', mime='text/html', received=received)

    for expected in (1, 0):
        result = client.post('/applications/sync-gmail').json()
        assert result.get('connected', 0) == expected
        contacts = {job['job_id']: job['contacts'][0] for job in client.get('/recruiters').json()}
        assert contacts['1']['connected_at'] == contacts['2']['connected_at'] == received.isoformat()
        assert contacts['1']['draft'] == 'Hi Taylor'
        assert 'connected_at' not in contacts['3']
    connection, = store.all(LOCAL_SCOPE, 'linkedin_connection')
    assert set(connection) == {'id', 'connected_at', 'created_at'}
    assert connection['id'] == PROFILE
    assert 'from:linkedin.com' in tracker_gmail.queries[0] and '-in:sent' in tracker_gmail.queries[0]


def test_name_needs_company_and_a_unique_profile(tmp_path, tracker_gmail):
    store = Store(tmp_path)
    recruiter(store)
    recruiter(store, '2', profile=PROFILE + '-other', company='Example Labs')
    tracker_gmail.add('LinkedIn <connections@linkedin.com>', 'TAYLOR EXAMPLE accepted your connection request',
                      'Taylor Example\nRecruiter at Example Labs')
    watch_receipts(store, LOCAL_SCOPE, SimpleNamespace(wait=bool))
    assert store.get(LOCAL_SCOPE, 'linkedin_connection', PROFILE + '-other')
    assert not store.get(LOCAL_SCOPE, 'linkedin_connection', PROFILE)


@pytest.mark.parametrize('subject', [
    'Taylor accepted your invitation to connect', 'You and Taylor Example are now connected',
    'You’re now connected with Taylor Example', 'Invitation accepted', 'Taylor Example accepted your LinkedIn invitation',
])
def test_identifies_one_known_profile_by_link(tmp_path, tracker_gmail, subject):
    store = Store(tmp_path)
    recruiter(store)
    tracker_gmail.add('LinkedIn <notifications@linkedin.com>', subject, PROFILE + '/?trk=example')
    assert sync_connections(store, LOCAL_SCOPE, GoogleTools(tmp_path), None) == (1, False)
    assert store.get(LOCAL_SCOPE, 'linkedin_connection', PROFILE)


def test_unrelated_mail_and_ambiguous_contacts_are_ignored(tmp_path, tracker_gmail):
    store = Store(tmp_path)
    google = GoogleTools(tmp_path)
    assert sync_connections(store, LOCAL_SCOPE, google, None) == (0, False)
    assert not tracker_gmail.queries
    recruiter(store)
    subject = 'Taylor Example accepted your invitation to connect'
    tracker_gmail.add('invitations@linkedin.com.invalid', subject, PROFILE)
    tracker_gmail.add(SENDER, 'Taylor Example invited you to connect', PROFILE)
    tracker_gmail.add(SENDER, subject, 'Taylor Example')
    tracker_gmail.add(SENDER, subject, 'Example Studios')
    suggestions = f'<p>People you may know</p><a href="{PROFILE}">Taylor Example</a>'
    tracker_gmail.add('notifications@linkedin.com', 'Taylor accepted your invitation to connect',
                      '<a href="https://linkedin.com/in/taylor-other">Taylor Other</a>' + suggestions, mime='text/html')
    tracker_gmail.add('notifications@linkedin.com', 'Start a conversation with your new connection',
                      suggestions, mime='text/html')
    tracker_gmail.add(SENDER, 'Taylor Example accepted your invitation to follow Example Studio', PROFILE)
    tracker_gmail.add(SENDER, subject, 'Recruiter at Other Studio. People you may know: Recruiter at Example Studio')
    tracker_gmail.add(SENDER, subject, PROFILE + '-unknown at Example Studio')
    tracker_gmail.add(SENDER, subject, 'https://linkedin.com.invalid/in/example-recruiter')
    tracker_gmail.add(SENDER, 'Someone Else accepted your invitation', 'People you may know: ' + PROFILE)
    tracker_gmail.add(SENDER, 'You are now connected with Someone Else', PROFILE)
    tracker_gmail.add(SENDER, subject, PROFILE, received=datetime.now(UTC) - timedelta(days=2))
    since = int((datetime.now(UTC) - timedelta(days=1)).timestamp() * 1000)
    assert sync_connections(store, LOCAL_SCOPE, google, since) == (0, False)
    recruiter(store, '2', profile=PROFILE + '-other')
    tracker_gmail.add(SENDER, subject, 'Talent Partner at Example Studio')
    assert sync_connections(store, LOCAL_SCOPE, google, since) == (0, False)
    assert store.all(LOCAL_SCOPE, 'linkedin_connection') == []


@pytest.mark.parametrize(('subject', 'body', 'company'), [
    ('You are now connected with Taylor Example Smith', 'Taylor Example Smith, Recruiter at Example Studio', 'Example Studio'),
    ('Jean Taylor Example accepted your invitation', 'Recruiter at Example Studio', 'Example Studio'),
    ('Taylor Example accepted your invitation', 'Recruiter at Other Studio. This email was intended for Alex (Engineer at Example Studio).', 'Example Studio'),
    ('Taylor Example accepted your invitation', 'Recruiter at Other Studio. View profile on LinkedIn', 'LinkedIn'),
])
def test_name_and_employer_must_belong_to_the_new_connection(tmp_path, fake_gmail, subject, body, company):
    store = Store(tmp_path)
    recruiter(store, company=company)
    fake_gmail.add(SENDER, subject, body)
    assert sync_connections(store, LOCAL_SCOPE, GoogleTools(tmp_path), None) == (0, False)


def test_employer_in_html_headline_is_enough_with_full_name(tmp_path, tracker_gmail):
    store = Store(tmp_path)
    recruiter(store)
    tracker_gmail.add(SENDER, 'Taylor Example has accepted your invitation',
                      '<p>Taylor Example</p><p>Recruiter at Example Studio</p><p>Message</p>', mime='text/html')
    assert sync_connections(store, LOCAL_SCOPE, GoogleTools(tmp_path), None) == (1, False)


def test_employer_in_headline_takes_precedence_over_linkedin_branding(tmp_path, fake_gmail):
    store = Store(tmp_path)
    recruiter(store, company='LinkedIn')
    recruiter(store, '2', profile=PROFILE + '-other', company='Other Studio')
    fake_gmail.add(SENDER, 'Taylor Example accepted your invitation',
                   '<p>Recruiter at Other Studio</p><a href="https://www.linkedin.com/">LinkedIn</a>', mime='text/html')
    assert sync_connections(store, LOCAL_SCOPE, GoogleTools(tmp_path), None) == (1, False)
    assert store.get(LOCAL_SCOPE, 'linkedin_connection', PROFILE + '-other')
    assert not store.get(LOCAL_SCOPE, 'linkedin_connection', PROFILE)


def test_brand_prefix_in_snippet_does_not_hide_profile(tmp_path, fake_gmail):
    store = Store(tmp_path)
    recruiter(store)
    fake_gmail.add('LinkedIn <notifications@linkedin.com>', 'Start a conversation with your new connection',
                   f'<a href="{PROFILE}">Taylor Example</a> accepted your invitation', mime='text/html')
    fake_gmail.messages['0']['snippet'] = 'LinkedIn Taylor Example accepted your invitation'
    assert sync_connections(store, LOCAL_SCOPE, GoogleTools(tmp_path), None) == (1, False)
