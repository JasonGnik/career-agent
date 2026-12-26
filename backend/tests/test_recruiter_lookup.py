from collections import Counter
from datetime import UTC, date, datetime
import json
from pathlib import Path

import httpx
import pytest

from career_agent.monid_people import EMAIL, MONID_ORIGIN, PROFILE, SEARCH, MonidError, MonidPeople
from career_agent.recruiter_lookup import (RecruiterWorker, WaitForBudget, draft_context, enqueue,
                                           list_lookups, lookup_view, outreach)
from career_agent.recruiter_ranking import manager_title, rank, verified_email
from career_agent.tracker_followups import business_days_after
from career_agent.store import Store, now

SCOPE = 'local-candidate'
JOB = {'company': 'Example Studio', 'company_url': 'https://www.example.test/', 'title': 'Backend Platform Engineer', 'location': 'Chicago, IL'}
URL = 'https://www.linkedin.com/in/platform-placeholder'
OTHER_URL = 'https://www.linkedin.com/in/recruiter-placeholder'
FIXTURE = Path(__file__).parent / 'fixtures' / 'monid_people_contract.json'


def test_outreach_intents_use_grounded_evidence_and_connection_note_stays_short():
    task = {'company': 'Northstar Labs', 'job_title': 'Data Analyst',
            'draft_context': {'signature': 'Jordan', 'skill': 'SQL',
                              'evidence': 'weekly SQL reporting at Cedar Analytics'}}
    recruiter = {'name': 'Avery Chen', 'kind': 'recruiter'}
    manager = {'name': 'Morgan Lee', 'kind': 'hiring_manager'}
    assert 'weekly SQL reporting at Cedar Analytics' in outreach(task, recruiter)
    assert 'a referral' in outreach(task, recruiter, 'referral')
    assert 'Could we connect?' in outreach(task, recruiter, 'connection')
    long = dict(task, job_title='Senior Engineer ' * 15, company='Example ' * 18)
    assert len(outreach(long, recruiter, 'connection')) < 300
    assert outreach(task, manager) == outreach(task, manager, 'manager')
    assert 'The work with SQL caught my eye. What would you want someone in this role to tackle first?' in outreach(task, manager, 'manager')
    assert 'I applied' in outreach(task, recruiter, 'follow-up')
    assert 'thank you' in outreach(task, recruiter, 'thank-you').lower()
    assert 'following up on my note' in outreach(task, recruiter, 'contact follow-up')


def test_marking_contact_sent_sets_five_business_day_reminder(tmp_path):
    store = connected(tmp_path)
    linkedin = 'https://www.linkedin.com/in/avery-example'
    store.put(SCOPE, 'recruiter_lookup', '42', {
        'job_id': '42', 'company': 'Example Studio', 'job_title': 'Engineer', 'enabled': True,
        'status': 'found', 'employer': {'domain': 'example.test'}, 'contacts': [
            {'name': 'Avery Chen', 'title': 'Recruiter', 'kind': 'recruiter', 'confidence': 'likely',
             'linkedin_url': linkedin, 'confirmed': True, 'evidence': [], 'draft': 'Hi Avery'}],
        'shared_background': []})
    from fastapi.testclient import TestClient
    from career_agent.api import create_app

    client = TestClient(create_app(tmp_path))
    stale = store.get(SCOPE, 'recruiter_lookup', '42')
    payload = {'linkedin_url': linkedin}
    assert 'Could we connect?' in client.post('/recruiters/42/draft', json={**payload, 'intent': 'connection'}).json()['draft']
    for url, body in [('draft', {'intent': 'manager'}), ('contact-status', {'status': 'sent'})]:
        assert client.post('/recruiters/42/' + url, json={**body, 'linkedin_url': OTHER_URL}).status_code == 404
    path = '/recruiters/42/contact-status'
    sent = client.post(path, json={**payload, 'status': 'sent'}).json()['contacts'][0]
    assert sent['outreach_status'] == 'sent' and sent['follow_up_date']
    assert business_days_after(date(2026, 12, 25)) == '2027-01-01'
    store.put(SCOPE, 'recruiter_lookup', '42', stale)
    assert client.get('/recruiters').json()[0]['contacts'][0] == sent
    replied = client.post(path, json={**payload, 'status': 'replied'}).json()['contacts'][0]
    assert replied['outreach_status'] == 'replied' and replied['follow_up_date'] is None
    assert replied['sent_at'] == sent['sent_at']


def test_priority_and_specialist_matches(tmp_path):
    store = connected(tmp_path)
    for score in [23, 90, 46]:
        enqueue(store, SCOPE, score, dict(JOB, overall=score))
    assert RecruiterWorker(store, SCOPE).next_task()['job_id'] == '90'
    job = dict(JOB, title='Implementation Consultant')
    assert manager_title(job) == 'Implementation Manager'
    people = [dict(name='Example', title=title, company=JOB['company'], location='', headline='', linkedin_url=str(i))
              for i, title in enumerate(['Implementation Manager', 'Sales Recruiter', 'Recruiting Coordinator',
                                         'Technical Recruiter', 'Director of Implementation Services'])]
    assert {person['title'] for _, person, _ in rank(job, people)} == {
        'Implementation Manager', 'Technical Recruiter', 'Director of Implementation Services'}


def test_draft_evidence_stays_with_the_job_and_fact():
    facts = [dict(key=key, value=value, confidence=1, status='active') for key, value in [
        ('skills.sql', 'SQL'), ('experience.1.company', 'Example'), ('experience.2.company', 'Sample'),
        ('experience.2.bullet.1', 'Built monthly SQL reporting.')]]
    job = dict(JOB, description='SQL required.')
    assert draft_context(job, facts)['evidence'] == 'monthly SQL reporting at Sample'
    facts[-1]['value'] = 'Used SQL without building weekly SQL reporting.'
    assert draft_context(job, facts)['evidence'] == ''
    assert draft_context(JOB, facts)['skill'] == ''


@pytest.fixture(autouse=True)
def fixture_key(monkeypatch):
    monkeypatch.setenv('MONID_API_KEY', 'fixture-only')


def connected(tmp_path):
    store = Store(tmp_path)
    store.put(SCOPE, 'settings', 'recruiter_lookup', {'enabled': True})
    return store


def envelope(endpoint, output=None, status=200):
    return httpx.Response(status, json={'endpoint': endpoint, 'provider': 'sft', 'status': 'COMPLETED',
                                    'providerResponse': {'httpStatus': status}, 'output': output,
                                    'billing': {'reportedCost': {'value': 0, 'unit': 'MICRO_DOLLAR', 'currency': 'USD'}}})


def request_payload(request):
    assert request.url == MONID_ORIGIN + '/v1/run'
    assert request.method == 'POST'
    assert request.headers['authorization'] == 'Bearer fixture-only'
    body = json.loads(request.content)
    assert set(body) == {'provider', 'endpoint', 'input', 'maxCost'}
    assert body['provider'] == 'sft' and type(body['maxCost']) is int and body['maxCost'] == 0
    assert set(body['input']) == {'body'}
    return body['endpoint'], body['input']['body']


def api_for(transport):
    return httpx.Client(base_url=MONID_ORIGIN, transport=httpx.MockTransport(transport),
                        headers={'Authorization': 'Bearer fixture-only'})


def test_switch_is_per_job_and_stale_worker_cannot_restart_it(tmp_path):
    store = connected(tmp_path)
    enqueue(store, SCOPE, 1, JOB, enabled=False)
    assert lookup_view(store, SCOPE, 1) is None
    enqueue(store, SCOPE, 1, JOB)
    worker = RecruiterWorker(store, SCOPE)
    task = worker.next_task()
    enqueue(store, SCOPE, 1, JOB)
    assert worker.next_task() == task
    enqueue(store, SCOPE, 1, JOB, enabled=False)
    assert lookup_view(store, SCOPE, 1)['status'] == 'paused'
    assert not worker.tick(None, task)
    assert not worker.tick(None)
    enqueue(store, SCOPE, 1, JOB)
    assert not worker.tick(None, task)
    assert worker.next_task()['job_id'] == '1'
    assert list_lookups(store, 'another-workspace') == []


def test_lookup_ranks_relevant_employer_checks_profile_and_reuses_queries(tmp_path):
    store = connected(tmp_path)
    store.put(SCOPE, 'settings', 'recruiter_lookup', {'enabled': True, 'verify_work_email': True})
    recording = json.loads(FIXTURE.read_text())
    calls = Counter()

    def transport(request):
        endpoint, inputs = request_payload(request)
        calls[endpoint] += 1
        if inputs.get('url') == OTHER_URL:
            return envelope(endpoint, status=404)
        assert inputs == recording['calls'][endpoint]['input']
        return httpx.Response(200, json=recording['calls'][endpoint]['response'])

    enqueue(store, SCOPE, 1, JOB)
    enqueue(store, SCOPE, 2, {**JOB, 'title': 'Platform Systems Engineer'})
    worker = RecruiterWorker(store, SCOPE)
    with api_for(transport) as client:
        api = MonidPeople(client)
        for _ in range(6):
            assert worker.tick(api)
        assert not worker.tick(api)
        with pytest.raises(ValueError, match='approved free people endpoint'):
            api.run('/email/send', {})
    assert calls == {SEARCH: 1, PROFILE: 2, EMAIL: 1}
    for i in (1, 2):
        result = lookup_view(store, SCOPE, i)
        assert result['status'] == 'found'
        lead, extra = result['contacts']
        assert lead['confirmed'] and not extra['confirmed'] and 'draft' not in extra
        assert lead['linkedin_url'] == URL
        assert lead['verified_email'] == 'taylor@example.test'
        assert lead['confidence'] == 'likely'
        assert 'Monid reports this work email as verified.' in lead['evidence']
    store.put(SCOPE, 'settings', 'recruiter_lookup', {'enabled': True, 'verify_work_email': False})
    for result in list_lookups(store, SCOPE):
        contact = result['contacts'][0]
        assert contact['draft'] and 'verified_email' not in contact
        assert 'Monid reports this work email as verified.' not in contact['evidence']


def test_reroutes_from_stale_employer_to_hiring_manager(tmp_path):
    store = connected(tmp_path)
    store.put(SCOPE, 'settings', 'recruiter_lookup', {'enabled': True, 'verify_work_email': True})
    enqueue(store, SCOPE, 1, JOB)
    manager_url = 'https://www.linkedin.com/in/manager-placeholder'
    attempted = []

    def transport(request):
        endpoint, inputs = request_payload(request)
        attempted.append((endpoint, inputs))
        if endpoint == SEARCH and inputs['title'] == 'Recruiter':
            return envelope(endpoint, {'people': [{'name': 'First Fixture', 'title': 'Technical Recruiter',
                                                  'company': JOB['company'], 'linkedinUrl': URL}]})
        if endpoint == SEARCH and inputs['title'] == 'Engineering Manager':
            return envelope(endpoint, [{'name': 'Manager Fixture', 'title': 'Backend Engineering Manager',
                                        'company': JOB['company'], 'linkedinUrl': manager_url}])
        if endpoint == PROFILE:
            if inputs['url'] == URL:
                return envelope(endpoint, {'name': 'First Fixture', 'currentTitle': 'Technical Recruiter',
                                           'currentCompany': 'Rest of the World'})
            return envelope(endpoint, {'name': 'Manager Fixture', 'currentTitle': 'Backend Engineering Manager',
                                       'currentCompany': JOB['company'], 'companyDomain': 'example.test', 'linkedinUrl': manager_url})
        return envelope(endpoint, status=404)

    worker = RecruiterWorker(store, SCOPE)
    with api_for(transport) as client:
        while worker.tick(MonidPeople(client)):
            assert len(attempted) <= 6
    contact = lookup_view(store, SCOPE, 1)['contacts'][0]
    assert contact['kind'] == 'hiring_manager' and contact['linkedin_url'] == manager_url
    assert 'verified_email' not in contact and attempted[-1] == (EMAIL, {'url': manager_url})


def test_shared_background_requires_opt_in_and_profile_evidence(tmp_path):
    store = connected(tmp_path)
    store.put(SCOPE, 'settings', 'recruiter_lookup', {'enabled': True, 'shared_background': True})
    with store.db() as db:
        db.execute("""INSERT INTO profile_facts VALUES ('demo-school',?,'education','education.example.school',?,
            'user_edit','synthetic','Example Polytechnic',1,'active',?,?)""",
            (SCOPE, json.dumps('Example Polytechnic'), now(), now()))
    enqueue(store, SCOPE, 1, JOB)

    def transport(request):
        endpoint, inputs = request_payload(request)
        if endpoint == SEARCH and inputs.get('keywords') == 'Example Polytechnic':
            return envelope(endpoint, [{'name': 'Alumni Fixture', 'title': 'Designer', 'company': JOB['company'],
                                        'linkedinUrl': OTHER_URL}])
        if endpoint == PROFILE and inputs['url'] == OTHER_URL:
            return envelope(endpoint, {'name': 'Alumni Fixture', 'currentTitle': 'Designer', 'currentCompany': JOB['company'],
                                       'companyDomain': 'example.test', 'education': [{'school': 'Example Polytechnic'}]})
        return envelope(endpoint, status=404)

    worker = RecruiterWorker(store, SCOPE)
    with api_for(transport) as client:
        for _ in range(5):
            assert worker.tick(MonidPeople(client))
        assert not worker.tick(MonidPeople(client))
    result = lookup_view(store, SCOPE, 1)
    assert result['status'] == 'no_match' and not result['contacts']
    assert result['shared_background'][0]['evidence'] == ['Shared school: Example Polytechnic.']
    store.put(SCOPE, 'settings', 'recruiter_lookup', {'enabled': True, 'shared_background': False})
    assert lookup_view(store, SCOPE, 1)['shared_background'] == []


def test_verification_uses_boolean_and_matching_work_employer_domain():
    work = {'email': 'tay@example.test', 'verified': True, 'employer': {'name': 'Example Studio', 'domain': 'example.test'}}
    assert verified_email(work, JOB['company']) == work['email']
    assert not verified_email({**work, 'verified': 'true'}, JOB['company'])
    assert not verified_email({**work, 'email': 'tay@other.test'}, JOB['company'])
    assert not verified_email(work, 'A different employer')
    assert not verified_email({**work, 'email': 'tay@gmail.com',
                               'employer': {**work['employer'], 'domain': 'gmail.com'}}, JOB['company'])


def test_sticky_daily_and_rolling_rate_limits(tmp_path):
    store = connected(tmp_path)
    stamp = datetime(2026, 12, 17, 23, 59, 45, tzinfo=UTC).timestamp()
    worker = RecruiterWorker(store, SCOPE, clock=lambda: stamp)
    for _ in range(30):
        worker.reserve(SEARCH)
    for _ in range(20):
        worker.reserve(PROFILE)
    for _ in range(3):
        worker.reserve(EMAIL)
    worker = RecruiterWorker(store, SCOPE, clock=lambda: stamp)
    for tool, delay in [(SEARCH, 15), (PROFILE, 3600), (EMAIL, 60)]:
        with pytest.raises(WaitForBudget) as exc:
            worker.reserve(tool)
        assert exc.value.retry_at - stamp == delay
    stamp += 15
    with pytest.raises(WaitForBudget):
        worker.reserve(EMAIL)
    with pytest.raises(WaitForBudget):
        worker.reserve(SEARCH)
    stamp += 45
    worker.reserve(EMAIL)


def test_paid_response_stops_further_network_calls(tmp_path):
    store = connected(tmp_path)
    enqueue(store, SCOPE, 1, JOB)
    enqueue(store, SCOPE, 2, {**JOB, 'company': 'Second Company'})
    requests = []

    def transport(request):
        requests.append(request_payload(request))
        return httpx.Response(400, json={'errorCode': 'MAX_COST_EXCEEDED'})

    worker = RecruiterWorker(store, SCOPE)
    with api_for(transport) as client:
        assert worker.tick(MonidPeople(client))
        assert worker.tick(MonidPeople(client))
    assert len(requests) == 1
    assert [row['status'] for row in list_lookups(store, SCOPE)] == ['error', 'error']


def test_provider_rate_limit_waits_without_spamming_other_jobs(tmp_path):
    store = connected(tmp_path)
    enqueue(store, SCOPE, 1, JOB)
    enqueue(store, SCOPE, 2, {**JOB, 'company': 'Second Company'})
    requests = []

    def transport(request):
        requests.append(request_payload(request))
        return httpx.Response(429, headers={'Retry-After': '75'})

    with api_for(transport) as client:
        worker = RecruiterWorker(store, SCOPE)
        assert worker.tick(MonidPeople(client))
        assert worker.tick(MonidPeople(client))
        assert not worker.tick(MonidPeople(client))
    assert len(requests) == 1
    assert [row['status'] for row in list_lookups(store, SCOPE)] == ['waiting', 'waiting']


def test_async_run_polls_once_and_checks_provider_status():
    calls = []

    def transport(request):
        calls.append(request.method)
        if request.method == 'POST':
            assert request_payload(request) == (PROFILE, {'url': URL})
            return httpx.Response(202, json={'status': 'RUNNING', 'runId': 'fixture-run'})
        assert request.url.path == '/v1/runs/fixture-run'
        return envelope(PROFILE, status=404)

    with api_for(transport) as client:
        assert MonidPeople(client, wait=lambda _: None).run(PROFILE, {'url': URL}) is None
    assert calls == ['POST', 'GET']


def test_does_not_follow_redirect():
    def transport(request):
        request_payload(request)
        return httpx.Response(307, headers={'Location': 'https://example.test/credential-leak'})

    with api_for(transport) as client, pytest.raises(MonidError):
        MonidPeople(client).run(SEARCH, {'title': 'Recruiter'})


def test_auth_failure_pauses_all_jobs_until_reconnect_without_dropping_them(tmp_path):
    store = connected(tmp_path)
    for job_id in (1, 2):
        enqueue(store, SCOPE, job_id, JOB)
    requests = []

    def rejected(request):
        requests.append(request_payload(request))
        return httpx.Response(401, json={'errorCode': 'UNAUTHENTICATED'})

    worker = RecruiterWorker(store, SCOPE)
    with api_for(rejected) as client:
        assert worker.tick(MonidPeople(client))
        assert not worker.tick(MonidPeople(client))
    assert len(requests) == 1
    assert [row['status'] for row in list_lookups(store, SCOPE)] == ['paused', 'paused']
    worker.connection_state(None)
    with api_for(lambda req: envelope(request_payload(req)[0], status=404)) as client:
        for _ in range(4):
            assert worker.tick(MonidPeople(client))
    assert [row['status'] for row in list_lookups(store, SCOPE)] == ['no_match', 'no_match']


def test_gateway_404_cannot_masquerade_as_a_miss():
    with api_for(lambda req: httpx.Response(404, json={'errorCode': 'NOT_FOUND'})) as client:
        with pytest.raises(MonidError, match='could not start'):
            MonidPeople(client).run(SEARCH, {'title': 'Recruiter'})


def test_shared_employer_needs_evidence_that_work_ended():
    from career_agent.recruiter_ranking import shared_evidence

    background = [('employer', 'Prior Studio')]
    profile = {'education': [], 'experience': [{'company': 'Prior Studio', 'endDate': None}]}
    assert shared_evidence(profile, background, 'Example Studio') == []
    profile['experience'][0]['endDate'] = '2021-12'
    assert shared_evidence(profile, background, 'Example Studio') == ['Shared past employer: Prior Studio.']
    profile['experience'][0]['isCurrent'] = True
    assert shared_evidence(profile, background, 'Example Studio') == []


def test_outreach_is_opt_in_and_disconnecting_prevents_queueing(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from career_agent.api import create_app

    client = TestClient(create_app(tmp_path))
    path = '/recruiters/preferences'
    store = Store(tmp_path)
    state = client.put(path, json={'enabled': True})
    assert state.json()['connected'] and not state.json()['enabled'] and 'fixture-only' not in state.text
    monkeypatch.delenv('MONID_API_KEY')
    assert not client.get(path).json()['enabled']
    assert client.put(path, json={'enabled': True}).status_code == 409
    enqueue(store, SCOPE, 1, JOB)
    assert list_lookups(store, SCOPE) == []


def test_search_once_per_company_across_restarts_draft_per_job(tmp_path):
    from fastapi.testclient import TestClient
    from career_agent.api import create_app

    store = connected(tmp_path)
    with store.db() as db:
        for key, value in [('identity.first_name', 'Rae'), ('skills.python', 'Python')]:
            db.execute("""INSERT INTO profile_facts VALUES (?,?,?,?,?,
                'user_edit','synthetic',?,1,'active',?,?)""",
                (key, SCOPE, key.split('.')[0], key, json.dumps(value), value, now(), now()))
    calls = []
    recording = json.loads(FIXTURE.read_text())['calls'][SEARCH]
    def transport(request):
        endpoint, body = request_payload(request)
        calls.append((endpoint, body))
        if endpoint == PROFILE:
            profile = next(person for person in recording['response']['output']['people']
                           if (person.get('linkedinUrl') or person.get('profile_url')) == body['url'])
            return envelope(PROFILE, {**profile, 'companyDomain': 'example.test'})
        return httpx.Response(200, json=recording['response'])

    with api_for(transport) as client:
        for i, job in enumerate([{**JOB, 'description': 'Python required.'},
                                 {**JOB, 'title': 'Product Designer'}]):
            enqueue(store, SCOPE, i, job)
            worker = RecruiterWorker(store, SCOPE)
            while worker.tick(MonidPeople(client)):
                assert len(calls) <= 3
    assert calls == [(SEARCH, recording['input']), (PROFILE, {'url': URL}), (PROFILE, {'url': OTHER_URL})]
    first, second = (lookup_view(store, SCOPE, key) for key in (0, 1))
    assert first['cost_usd'] == second['cost_usd'] == 0
    assert first['calls'] == 3 and second['calls'] == 0
    assert first['contacts'][0]['linkedin_url'] == URL
    assert second['contacts'][0]['linkedin_url'] == OTHER_URL
    draft = first['contacts'][0]['draft']
    assert draft.startswith('Hi Taylor,') and 'Backend Platform Engineer' in draft
    assert 'Example Studio' in draft and 'Python' in draft and draft.endswith('Rae')
    assert 'Product Designer' in second['contacts'][0]['draft']
    assert 'Python' not in second['contacts'][0]['draft']
    state = TestClient(create_app(tmp_path)).get('/recruiters/preferences').json()
    assert state['searches_used'] == 1 and state['search_limit'] == 30


def test_cap_blocks_new_searches_but_cached_contacts_still_work(tmp_path):
    store = connected(tmp_path)
    stamp = datetime(2026, 12, 17, 23, 59, 45, tzinfo=UTC).timestamp()
    worker = RecruiterWorker(store, SCOPE, clock=lambda: stamp)
    for _ in range(29):
        worker.reserve(SEARCH)
    calls = []
    def transport(request):
        calls.append(request_payload(request))
        if calls[-1][0] == PROFILE:
            return envelope(PROFILE, {'name': 'Quinn Fixture', 'title': 'Engineering Manager',
                                      'company': JOB['company'], 'companyDomain': 'example.test'})
        return envelope(SEARCH, {'people': [{'name': 'Quinn Fixture', 'title': 'Engineering Manager',
                                            'company': JOB['company'], 'profile_url': URL}]})
    with api_for(transport) as client:
        for i, job in enumerate([JOB, JOB, {**JOB, 'company': 'Second Company'}]):
            enqueue(store, SCOPE, i, job)
            assert worker.tick(MonidPeople(client))
            if i < 2:
                assert worker.tick(MonidPeople(client))
        assert len(calls) == 2
        assert lookup_view(store, SCOPE, 1)['contacts'][0]['kind'] == 'hiring_manager'
        waiting = lookup_view(store, SCOPE, 2)
        assert waiting['status'] == 'waiting' and 'midnight UTC' in waiting['message']
        assert not worker.tick(MonidPeople(client))
        stamp += 15
        assert worker.tick(MonidPeople(client))
        assert len(calls) == 3


@pytest.mark.parametrize('field', ['cost', 'actualCost', 'reportedCost'])
def test_nonzero_reported_cost_is_recorded_and_stops_further_calls(tmp_path, field):
    store = connected(tmp_path)
    recording = json.loads(FIXTURE.read_text())['calls'][SEARCH]['response']
    if field == 'cost':
        recording['cost']['value'] = 0.0005
    else:
        recording['billing'][field] = {'currency': 'USD', 'unit': 'MICRO_DOLLAR', 'value': 500}
    calls = []
    def transport(request):
        calls.append(request_payload(request))
        return httpx.Response(200, json=recording)
    worker = RecruiterWorker(store, SCOPE)
    with api_for(transport) as client:
        for i, job in enumerate([JOB, {**JOB, 'company': 'Second Company'}]):
            enqueue(store, SCOPE, i, job)
            assert worker.tick(MonidPeople(client))
    assert len(calls) == 1
    first = lookup_view(store, SCOPE, 0)
    assert first['status'] == 'error' and first['cost_usd'] == 0.0005
    assert lookup_view(store, SCOPE, 1)['calls'] == 0


def test_manual_lookup_is_scoped_deduplicated_and_independent_of_decisions(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from career_agent.api import create_app

    store = Store(tmp_path)
    client = TestClient(create_app(tmp_path))
    store.put(SCOPE, 'apply_card', 'finder-8', {'finder_id': 8, 'job': JOB, 'status': 'ready'})
    store.put('another-workspace', 'application', 'hidden', {'job': JOB})
    store.put(SCOPE, 'application', 'historic', {'job': JOB, 'status': 'submitted'})
    assert client.post('/recruiters/hidden', json={'enabled': True}).status_code == 404
    assert client.post('/recruiters/finder-8', json={'company': 'Injected'}).status_code == 422
    assert client.post('/recruiters/finder-8', json={'enabled': True}).json()['status'] == 'queued'
    assert client.post('/recruiters/finder-8', json={'enabled': True}).json()['job_id'] == '8'
    assert len(client.get('/recruiters').json()) == 1
    assert not client.get('/recruiters/preferences').json()['enabled']
    assert client.post('/recruiters/historic', json={'enabled': True}).json()['status'] == 'queued'
    assert store.get(SCOPE, 'apply_card', 'finder-8')['status'] == 'ready'
    assert store.get(SCOPE, 'application', 'historic')['status'] == 'submitted'
    assert not store.all(SCOPE, 'submission_attempt')
    worker = RecruiterWorker(store, SCOPE)
    with api_for(lambda req: envelope(request_payload(req)[0], status=404)) as provider:
        for _ in range(4):
            assert worker.tick(MonidPeople(provider))
        assert not worker.tick(MonidPeople(provider))
    assert [row['status'] for row in client.get('/recruiters').json()] == ['no_match', 'no_match']
    monkeypatch.delenv('MONID_API_KEY')
    assert client.post('/recruiters/historic', json={'enabled': True}).status_code == 409


def test_missing_posting_identity_costs_no_calls_and_hides_legacy_drafts(tmp_path):
    from fastapi.testclient import TestClient
    from career_agent.api import create_app

    store = connected(tmp_path)
    client = TestClient(create_app(tmp_path))
    job = dict(company='Example Studio', title='Engineer', url='https://freehire.me/jobs/123',
               description='We partner with Other Company. Contact jobs@other.test.')
    store.put(SCOPE, 'application', 'historic', {'job': job})
    store.put(SCOPE, 'recruiter_lookup', 'application:historic',
              dict(job_id='application:historic', company='Example Studio', job_title='Engineer', status='found', stage='email',
                   ready_at=0, contacts=[{'draft': 'wrong company'}], shared_background=[{'name': 'wrong company'}]))
    assert 'wrong company' not in client.get('/recruiters').text
    assert not RecruiterWorker(store, SCOPE).tick(None)
    path = '/recruiters/historic'
    state = client.post(path, json={'enabled': True}).json()
    assert state['status'] == 'needs_company' and not state['contacts']
    assert not RecruiterWorker(store, SCOPE).tick(None)
    assert client.post(path, json={'enabled': True, 'company_url': job['url']}).status_code == 422
    assert client.post(path, json={'enabled': True, 'company_url': 'https://www.example.test'}).json()['status'] == 'queued'


@pytest.mark.parametrize('domain', ['another.test', 'example.test.invalid', ''])
def test_namesake_and_past_employer_cannot_earn_a_draft(tmp_path, domain):
    store = connected(tmp_path)
    enqueue(store, SCOPE, 1, JOB)
    worker = RecruiterWorker(store, SCOPE)
    person = dict(name='Old Fixture', title='Recruiter', company=JOB['company'], linkedinUrl=URL)
    def transport(request):
        endpoint, body = request_payload(request)
        if endpoint == SEARCH:
            return envelope(SEARCH, [person] if body['title'] == 'Recruiter' else [])
        if endpoint == PROFILE:
            return envelope(PROFILE, {**person, 'experience': [
                dict(company=JOB['company'], companyDomain='example.test', endDate='2024')]})
        return envelope(EMAIL, {'employer': {'name': JOB['company'], 'domain': domain}})
    with api_for(transport) as client:
        assert worker.tick(MonidPeople(client))
        assert worker.tick(MonidPeople(client))
        if domain:
            assert worker.tick(MonidPeople(client))
    result = lookup_view(store, SCOPE, 1)
    if not domain:
        contact, = result['contacts']
        assert not contact['confirmed'] and 'draft' not in contact
        return
    assert result['status'] == 'no_match' and 'verify' in result['message']
    assert not result['contacts'] and not result['shared_background']


def test_domain_proof_does_not_save_email_when_disabled(tmp_path):
    store = connected(tmp_path)
    enqueue(store, SCOPE, 1, JOB)
    worker = RecruiterWorker(store, SCOPE)
    calls = json.loads(FIXTURE.read_text())['calls']
    calls[EMAIL]['response']['output']['employer']['name'] = None
    with api_for(lambda req: httpx.Response(200, json=calls[request_payload(req)[0]]['response'])) as client:
        assert worker.tick(MonidPeople(client))
        assert worker.tick(MonidPeople(client))
    contact = lookup_view(store, SCOPE, 1)['contacts'][0]
    assert 'example.test' in contact['evidence'][0] and 'draft' in contact
    assert 'taylor@' not in json.dumps(store.all(SCOPE, 'recruiter_lookup'))


def test_linkedin_identity_skips_namesake_and_needs_no_email_call(tmp_path):
    store = connected(tmp_path)
    job = {**JOB, 'company_url': 'https://linkedin.com/company/example-studio/about/'}
    enqueue(store, SCOPE, 1, job)
    worker = RecruiterWorker(store, SCOPE)
    calls = []
    def transport(request):
        endpoint, body = request_payload(request)
        calls.append(endpoint)
        if endpoint == SEARCH:
            return envelope(SEARCH, json.loads(FIXTURE.read_text())['calls'][SEARCH]['response']['output'])
        url = body['url']
        company = 'example-studio-2' if url == URL else 'example-studio'
        return envelope(PROFILE, {'name': 'Linked Fixture', 'title': 'Recruiter', 'currentCompany': {
            'name': JOB['company'], 'linkedinUrl': f'https://www.linkedin.com/company/{company}/'}})
    with api_for(transport) as client:
        while worker.tick(MonidPeople(client)):
            assert len(calls) <= 3
    contact, = lookup_view(store, SCOPE, 1)['contacts']
    assert contact['linkedin_url'] == OTHER_URL
    assert calls == [SEARCH, PROFILE, PROFILE]


def test_posting_domains_come_from_observed_first_party_evidence():
    from career_agent.recruiter_identity import posting_identity
    from career_agent.finder.freehire import opening
    from dataclasses import asdict

    job = opening(dict(company='Acme', title='Engineer', url='https://jobs.ashbyhq.com/acme/123',
                       company_website='https://www.joinacme.test/about'))
    assert posting_identity(asdict(job)) == {'domain': 'joinacme.test'}
    assert posting_identity(dict(company='Acme', description='Email jobs@acme.com.')) == {'domain': 'acme.com'}
    assert not posting_identity(dict(company='Acme', description='Email jobs@acme.com or jobs@acme.io.'))


def test_tenant_search_keeps_all_matches_then_confirms_within_daily_budget(tmp_path):
    store = connected(tmp_path)
    job = dict(company='northwind', title='Platform Engineer', description='Join North Wind today.',
               url='https://northwind.wd12.myworkdayjobs.com/jobs/123')
    people = [dict(name=f'Fixture {i}', title='Recruiter', company='North Wind',
                   linkedinUrl=f'https://www.linkedin.com/in/fixture-{i}') for i in range(12)]
    calls = Counter()
    def transport(request):
        endpoint, body = request_payload(request)
        calls[endpoint] += 1
        if endpoint == SEARCH:
            assert body['company'] == 'North Wind'
            return envelope(SEARCH, [*people, people[0], dict(people[1], company='Another Business')])
        assert endpoint == PROFILE
        return envelope(PROFILE, dict(name='Fixture', title='Recruiter', company='North Wind',
                                      companyDomain='northwind.test'))

    enqueue(store, SCOPE, 1, job)
    with api_for(transport) as client:
        worker = RecruiterWorker(store, SCOPE)
        api = MonidPeople(client)
        assert worker.tick(api) and not worker.tick(api)
        result = lookup_view(store, SCOPE, 1)
        assert result['needs_proof'] and len(result['contacts']) == 12
        assert all(not c['confirmed'] and 'draft' not in c for c in result['contacts'])
        assert calls == {SEARCH: 1}
        for _ in range(28):
            worker.reserve(PROFILE)
        enqueue(store, SCOPE, 1, job, company_url='northwind.test')
        for _ in range(4):
            assert worker.tick(api)
        result = lookup_view(store, SCOPE, 1)
        assert result['status'] == 'waiting' and '30 free profile checks' in result['message']
        assert not worker.tick(api)
        assert len(result['contacts']) == 12 and sum(c['confirmed'] for c in result['contacts']) == 2
        assert calls == {SEARCH: 1, PROFILE: 2} and result['calls'] == 3


def test_switch_off_during_profile_call_prevents_followup_and_stale_save(tmp_path):
    store = connected(tmp_path)
    enqueue(store, SCOPE, 1, JOB)
    person = dict(name='Fixture', title='Recruiter', company=JOB['company'], linkedinUrl=URL)
    def transport(request):
        endpoint, _ = request_payload(request)
        if endpoint == SEARCH:
            return envelope(SEARCH, [person])
        assert endpoint == PROFILE
        enqueue(store, SCOPE, 1, JOB, enabled=False)
        return envelope(PROFILE, person)
    with api_for(transport) as client:
        worker = RecruiterWorker(store, SCOPE)
        assert worker.tick(MonidPeople(client))
        worker.tick(MonidPeople(client))
        assert worker.next_task() is None
    result = lookup_view(store, SCOPE, 1)
    assert result['calls'] == 2
    assert not result['enabled'] and not result['contacts'][0]['confirmed']


def test_empty_search_tries_talent_acquisition_without_extra_settings(tmp_path):
    store = connected(tmp_path)
    titles = []
    def transport(request):
        endpoint, body = request_payload(request)
        if endpoint == SEARCH:
            titles.append(body['title'])
            if body['title'] == 'Recruiter':
                return envelope(SEARCH, [])
            return envelope(SEARCH, [dict(name='Example', title='Talent Partner', company=JOB['company'], linkedinUrl=URL)])
        assert endpoint == PROFILE
        return envelope(PROFILE, dict(name='Example', title='Talent Partner', company=JOB['company'],
                                      companyDomain='example.test'))
    with api_for(transport) as client:
        for key in (1, 2):
            enqueue(store, SCOPE, key, JOB)
            worker = RecruiterWorker(store, SCOPE)
            while worker.tick(MonidPeople(client)):
                assert len(titles) <= 2
            assert lookup_view(store, SCOPE, key)['contacts'][0]['confirmed']
    assert titles == ['Recruiter', 'Talent Acquisition']


def test_retry_keeps_proof_and_partial_results_without_repeating_checks(tmp_path):
    store = connected(tmp_path)
    job = dict(company=JOB['company'], title='Engineer', url='https://jobs.lever.co/example/42')
    people = [dict(name=f'Fixture {i}', company=JOB['company'], title='Recruiter',
                   linkedinUrl=f'https://www.linkedin.com/in/fixture-{i}') for i in range(4)]
    calls = []
    def transport(request):
        endpoint, body = request_payload(request)
        if endpoint == SEARCH:
            return envelope(SEARCH, people)
        assert endpoint == PROFILE
        i = int(body['url'][-1])
        calls.append(i)
        if calls == [0, 1]:
            return httpx.Response(500)
        details = dict(people[i], companyDomain='example.test')
        if i == 2:
            del details['company']
        if i == 3:
            del details['title']
        return envelope(PROFILE, details)

    with api_for(transport) as client:
        worker = RecruiterWorker(store, SCOPE)
        api = MonidPeople(client)
        enqueue(store, SCOPE, 1, job, company_url='example.test')
        while worker.tick(api):
            assert len(calls) <= 2
        result = lookup_view(store, SCOPE, 1)
        assert result['status'] == 'error' and len(result['contacts']) == 4
        assert result['contacts'][0]['confirmed']
        enqueue(store, SCOPE, 1, job)
        while worker.tick(api):
            assert len(calls) <= 5
        result = lookup_view(store, SCOPE, 1)
        assert result['status'] == 'found' and not result['needs_proof']
        assert [row['confirmed'] for row in result['contacts']] == [True, True, False, False]
        assert calls == [0, 1, 1, 2, 3]


def test_each_free_endpoint_refuses_call_31_across_restarts(tmp_path):
    store = connected(tmp_path)
    stamp = datetime(2026, 12, 17, 1, tzinfo=UTC).timestamp()
    for _ in range(30):
        worker = RecruiterWorker(store, SCOPE, clock=lambda: stamp)
        for endpoint in (SEARCH, PROFILE, EMAIL):
            worker.reserve(endpoint)
        stamp += 180
    for endpoint in (SEARCH, PROFILE, EMAIL):
        with pytest.raises(WaitForBudget, match='30 free .*midnight UTC'):
            RecruiterWorker(store, SCOPE, clock=lambda: stamp).reserve(endpoint)
