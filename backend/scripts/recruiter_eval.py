"""Replay synthetic Monid responses or explicitly try a real key with public jobs."""
import argparse
from collections import Counter
from datetime import UTC, datetime
from getpass import getpass
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from unittest.mock import patch
import time

import httpx

from career_agent.monid_people import EMAIL, FREE_ENDPOINTS, MONID_ORIGIN, PROFILE, SEARCH, MonidPeople
from career_agent.recruiter_lookup import RecruiterWorker, enqueue, lookup_view
from career_agent.store import Store

SCOPE = 'recruiter-evaluation'
DEFAULT_FIXTURE = Path(__file__).resolve().parents[1] / 'tests/fixtures/recruiter_eval.json'
ACTIVE = {'queued', 'searching', 'waiting', 'paused'}


def fixture_transport(dataset):
    calls = Counter()

    def respond(request):
        assert request.method == 'POST' and request.url == MONID_ORIGIN + '/v1/run'
        payload = json.loads(request.content)
        assert payload['provider'] == 'sft' and payload['maxCost'] == 0
        endpoint, body = payload['endpoint'], payload['input']['body']
        calls[endpoint] += 1
        if endpoint == SEARCH:
            output = dataset['search'].get(body['company'], {}).get(body['title'])
        elif endpoint == PROFILE:
            output = dataset['profiles'].get(body['url'])
        elif endpoint == EMAIL:
            output = dataset['emails'].get(body['url'])
        else:
            raise AssertionError('An unexpected endpoint was requested.')
        return httpx.Response(200 if output else 404, json={
            'runId': 'synthetic-run', 'provider': 'sft', 'endpoint': endpoint, 'status': 'COMPLETED',
            'providerResponse': {'httpStatus': 200 if output else 404}, 'output': output,
            'billing': {'reportedCost': {'value': 0, 'currency': 'USD', 'unit': 'MICRO_DOLLAR'}},
        })

    return httpx.MockTransport(respond), calls


def normalized(value):
    return ''.join(re.findall(r'\w+', value.casefold()))


def score(cases, results):
    contacts = [result['contacts'][0] if result and result['contacts'] else None for result in results]
    labeled = [(case, contact) for case, contact in zip(cases, contacts, strict=True) if case.get('expected_names')]
    return {
        'jobs': len(cases), 'jobs_labeled': len(labeled), 'jobs_with_contact': sum(bool(c) for c in contacts),
        'labeled_jobs_with_contact': sum(bool(c) for _, c in labeled),
        'top_contact_matches': sum(
            bool(c and normalized(c['name']) in {normalized(name) for name in case['expected_names']})
            for case, c in labeled),
        'jobs_with_verified_work_email': sum(bool(c and c.get('verified_email')) for c in contacts),
        'job_statuses': dict(Counter(result['status'] if result else 'missing' for result in results)),
    }


def execute(cases, client, *, offline):
    if not 1 <= len(cases) <= 10:
        raise ValueError('Run one to ten public job cases at a time.')
    with TemporaryDirectory(prefix='career-monid-eval-') as scratch:
        store = Store(Path(scratch))
        store.put(SCOPE, 'settings', 'recruiter_lookup', {'enabled': True, 'shared_background': False})
        worker = RecruiterWorker(store, SCOPE, clock=lambda: clock)
        clock = datetime(2026, 12, 16, 12, tzinfo=UTC).timestamp() if offline else time.time()
        started = time.monotonic()
        job_ids = [str(i) for i in range(len(cases))]
        for job_id, case in zip(job_ids, cases, strict=True):
            with patch.dict(os.environ, MONID_API_KEY='evaluation-only'):
                enqueue(store, SCOPE, job_id, case['job'])
        api = MonidPeople(client)
        for _ in range(len(cases) * 12):
            if not offline:
                clock = time.time()
            if worker.tick(api):
                continue
            pending = [row['ready_at'] for row in store.all(SCOPE, 'recruiter_lookup') if row.get('stage')]
            if not pending:
                break
            delay = min(pending) - clock
            if delay > 75 or (not offline and time.monotonic() - started > 300):
                break
            if offline:
                clock = min(pending) + .001
            else:
                time.sleep(max(.05, delay + .001))
        results = [lookup_view(store, SCOPE, i) for i in job_ids]
        counters = Counter()
        for ledger in store.all(SCOPE, 'monid_quota'):
            counters.update({key: len(ledger[key]) for key in FREE_ENDPOINTS if key in ledger})
        return results, dict(counters)


def wallet(client):
    response = client.get('/v1/wallet/balance')
    if response.status_code != 200:
        return None
    balance = response.json().get('balance', {})
    return balance.get('value') if balance.get('currency') == 'USD' else None


def verify_free_contract(client):
    for endpoint in sorted(FREE_ENDPOINTS):
        response = client.post('/v1/inspect', json={'provider': 'sft', 'endpoint': endpoint})
        if response.status_code != 200:
            raise ValueError(f'Monid could not inspect {endpoint} (HTTP {response.status_code}).')
        tool = response.json()
        price = tool.get('price', {})
        amount = price.get('amount')
        if isinstance(amount, dict):
            amount = amount.get('value')
        if (tool.get('provider') != 'sft' or tool.get('endpoint') != endpoint or tool.get('method') != 'POST'
                or price.get('type') != 'PER_CALL' or type(amount) not in (int, float) or amount != 0):
            raise ValueError(f'{endpoint} no longer matches the documented free contract.')
        schema = tool.get('input', {}).get('body', {})
        fields = schema.get('properties', {})
        wanted = {'title', 'company'} if endpoint == SEARCH else {'url'}
        if fields and not wanted <= fields.keys():
            raise ValueError(f'{endpoint} no longer advertises the expected input fields.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live', action='store_true', help='Use a real Monid key for free calls only.')
    parser.add_argument('--labels', type=Path, help='Use your own cases JSON. Live mode reads only its cases field.')
    args = parser.parse_args()
    dataset = json.loads(args.labels.read_text()) if args.labels else None
    if args.live:
        cases = dataset['cases'] if dataset else [{'job': {'company': 'Ashby', 'company_url': 'https://www.ashbyhq.com', 'title': 'Software Engineer'}}]
        key = os.getenv('MONID_API_KEY') or getpass('Paste your Monid connection code: ').strip()
        if not key:
            raise SystemExit('A Monid connection code is required.')
        try:
            with httpx.Client(base_url=MONID_ORIGIN, headers={'Authorization': f'Bearer {key}'},
                              timeout=65, trust_env=False) as client:
                verify_free_contract(client)
                before = wallet(client)
                results, counters = execute(cases, client, offline=False)
                after = wallet(client)
        except httpx.HTTPError:
            raise SystemExit('Could not reach Monid.') from None
        except ValueError as exc:
            raise SystemExit(str(exc)) from None
        report = {'mode': 'live', 'wallet_change_usd': round(after - before, 6) if None not in (before, after) else None}
    else:
        dataset = dataset or json.loads(DEFAULT_FIXTURE.read_text())
        cases = dataset['cases']
        transport, requests = fixture_transport(dataset)
        with httpx.Client(base_url=MONID_ORIGIN, transport=transport) as client:
            results, counters = execute(cases, client, offline=True)
        assert counters == requests
        report = {'mode': 'synthetic contract replay', 'wallet_change_usd': 0, 'live_calls': 0}
    report.update(score(cases, results), calls=counters,
                  cases=[{'company': case['job']['company'], 'role': case['job']['title'],
                          'status': result['status'] if result else 'missing',
                          **({'message': result['message']} if result and result.get('message') else {}),
                          'verified_email': bool(result and result['contacts'] and result['contacts'][0].get('verified_email'))}
                         for case, result in zip(cases, results, strict=True)])
    print(json.dumps(report, indent=2))
    if set(report['job_statuses']) & (ACTIVE | {'error', 'missing'}) or report['wallet_change_usd'] not in (0, None):
        raise SystemExit(1)


if __name__ == '__main__':
    main()
