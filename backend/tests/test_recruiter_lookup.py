from collections import Counter
from datetime import UTC, datetime
import json
from pathlib import Path

import httpx
import pytest

from career_agent.monid_people import EMAIL, MONID_ORIGIN, PROFILE, SEARCH, MonidError, MonidPeople
from career_agent.recruiter_lookup import RecruiterWorker, WaitForBudget, enqueue, list_lookups, lookup_view
from career_agent.recruiter_ranking import verified_email
from career_agent.store import Store, now

SCOPE = 'local-candidate'
JOB = {'company': 'Example Studio', 'title': 'Backend Platform Engineer', 'location': 'Chicago, IL'}
URL = 'https://www.linkedin.com/in/platform-placeholder'
OTHER_URL = 'https://www.linkedin.com/in/recruiter-placeholder'
FIXTURE = Path(__file__).parent / 'fixtures' / 'monid_people_contract.json'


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


def test_yes_enqueues_once_and_off_switch_pauses(tmp_path):
    store = Store(tmp_path)
    enqueue(store, SCOPE, 1, JOB)
    assert lookup_view(store, SCOPE, 1) is None
    store.put(SCOPE, 'settings', 'recruiter_lookup', {'enabled': True})
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        enqueue(store, SCOPE, 1, JOB, db=db)
        enqueue(store, SCOPE, 1, {**JOB, 'title': 'Another role'}, db=db)
    assert list_lookups(store, SCOPE) == [{'job_id': '1', 'company': JOB['company'], 'job_title': JOB['title'],
                                           'status': 'queued', 'contacts': [], 'shared_background': []}]
    assert list_lookups(store, 'another-workspace') == []
    store.put(SCOPE, 'settings', 'recruiter_lookup', {'enabled': False})
    assert lookup_view(store, SCOPE, 1)['status'] == 'paused'
    assert not RecruiterWorker(store, SCOPE).tick(None)


def test_lookup_ranks_relevant_employer_checks_profile_and_reuses_queries(tmp_path):
    store = connected(tmp_path)
    recording = json.loads(FIXTURE.read_text())
    calls = Counter()

    def transport(request):
        endpoint, inputs = request_payload(request)
        calls[endpoint] += 1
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
    assert calls == {SEARCH: 1, PROFILE: 1, EMAIL: 1}
    for i in (1, 2):
        result = lookup_view(store, SCOPE, i)
        assert result['status'] == 'found'
        lead, second = result['contacts']
        assert lead['linkedin_url'] == URL and second['linkedin_url'] == OTHER_URL
        assert lead['verified_email'] == 'taylor@example.test'
        assert lead['confidence'] == 'likely' and second['confidence'] == 'possible'
        assert 'Monid reports this work email as verified.' in lead['evidence']


def test_reroutes_from_stale_employer_to_hiring_manager(tmp_path):
    store = connected(tmp_path)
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
                                       'currentCompany': JOB['company'], 'linkedinUrl': manager_url})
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
                                       'education': [{'school': 'Example Polytechnic'}]})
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
        worker.reserve('jobs')
        worker.reserve(SEARCH)
    for _ in range(20):
        worker.reserve(PROFILE)
    for _ in range(3):
        worker.reserve(EMAIL)
    worker = RecruiterWorker(store, SCOPE, clock=lambda: stamp)
    for tool, delay in [('jobs', 15), (SEARCH, 15), (PROFILE, 3600), (EMAIL, 60)]:
        with pytest.raises(WaitForBudget) as exc:
            worker.reserve(tool)
        assert exc.value.retry_at - stamp == delay
    stamp += 15
    worker.reserve('jobs')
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
        for _ in range(6):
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
