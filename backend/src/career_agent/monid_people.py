"""Free Monid People API. The allowlist and zero run cap are server-owned."""
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
import re
import time

import httpx

MONID_ORIGIN = 'https://api.monid.ai'
SEARCH = '/free/linkedin/search'
PROFILE = '/free/linkedin/enrich'
EMAIL = '/free/people/enrich'
FREE_ENDPOINTS = frozenset({SEARCH, PROFILE, EMAIL})


class MonidError(Exception):
    def __init__(self, message, *, retry_at=None, rate_limited=False, stop=False, reconnect=False, cost_usd=0):
        super().__init__(message)
        self.retry_at = retry_at
        self.rate_limited = rate_limited
        self.stop = stop
        self.reconnect = reconnect
        self.cost_usd = cost_usd


def retry_after(response):
    value = response.headers.get('Retry-After', '')
    try:
        delay = float(value) if value.isdecimal() else (
            parsedate_to_datetime(value).astimezone(UTC) - datetime.now(UTC)).total_seconds()
    except (ValueError, TypeError, OverflowError):
        delay = 60
    return time.time() + max(60, delay)


class MonidPeople:
    def __init__(self, client, *, wait=time.sleep):
        self.client = client
        self.wait = wait

    def run(self, endpoint, inputs):
        if endpoint not in FREE_ENDPOINTS:
            raise ValueError('Choose an approved free people endpoint.')
        try:
            response = self.client.post('/v1/run', json={
                'provider': 'sft', 'endpoint': endpoint, 'maxCost': 0, 'input': {'body': inputs},
            })
            run = self.read(response)
            for _ in range(5):
                if run.get('status') not in {'READY', 'RUNNING', 'STOPPING'}:
                    break
                run_id = run.get('runId')
                if not isinstance(run_id, str) or not re.fullmatch(r'[\w-]{1,80}', run_id, re.ASCII):
                    raise MonidError('Monid sent an invalid run ID.')
                self.wait(1)
                response = self.client.get(f'/v1/runs/{run_id}')
                run = self.read(response)
        except httpx.HTTPError:
            raise MonidError('Could not reach Monid. This lookup is waiting to retry.', retry_at=time.time() + 60) from None
        if run.get('status') == 'BLOCKED':
            raise MonidError('Monid stopped this call at the free spending limit.', stop=True)
        if run.get('status') != 'COMPLETED' or run.get('provider') != 'sft' or run.get('endpoint') != endpoint:
            raise MonidError('Monid did not complete this contact search.')
        billing = run.get('billing', {})
        charges = [run['cost']] if 'cost' in run else []
        if isinstance(billing, dict):
            charges.extend(billing[key] for key in ('actualCost', 'reportedCost') if key in billing)
        if not charges or not isinstance(billing, dict) or any(
            not isinstance(c, dict) or c.get('currency') != 'USD' or type(c.get('value')) not in (int, float)
            for c in charges
        ):
            raise MonidError('Monid returned unreadable billing information. Contact lookup has stopped.',
                             stop=True, cost_usd=None)
        for charge in charges:
            if charge['value'] != 0:
                divisor = {'MICRO_DOLLAR': 1_000_000, 'CENT': 100, 'DOLLAR': 1}.get(charge.get('unit', 'DOLLAR'))
                raise MonidError('Monid reported a charge. Contact lookup has stopped.', stop=True,
                                 cost_usd=charge['value'] / divisor if divisor else None)
        metadata = run.get('providerResponse')
        status = metadata.get('httpStatus') if isinstance(metadata, dict) else None
        if status == 404:
            return None
        if status in (429, 503):
            raise MonidError('Monid is busy. This lookup is waiting to retry.', retry_at=retry_after(response),
                             rate_limited=status == 429)
        if not isinstance(status, int) or not 200 <= status < 300:
            raise MonidError('Monid could not return contact data.')
        return run.get('output')

    @staticmethod
    def read(response):
        status = response.status_code
        try:
            run = response.json()
        except (TypeError, ValueError):
            run = None
        # A completed synchronous run has the provider's HTTP status, even for a no-match 404.
        if isinstance(run, dict) and run.get('status') in {'COMPLETED', 'BLOCKED'}:
            return run
        if status in (401, 403):
            raise MonidError('Reconnect Monid in Settings to continue.', reconnect=True)
        code = run.get('errorCode') if isinstance(run, dict) else None
        if code == 'FREE_LOOKUPS_USED':
            tomorrow = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
            raise MonidError('Monid’s free daily limit is reached. Resumes at midnight UTC.',
                             retry_at=tomorrow.timestamp(), rate_limited=True)
        if status in (429, 503):
            raise MonidError('Monid is busy. This lookup is waiting to retry.', retry_at=retry_after(response),
                             rate_limited=status == 429)
        if status == 402 or code == 'MAX_COST_EXCEEDED':
            raise MonidError('Monid stopped this call at the free spending limit.', stop=True)
        if status not in (200, 202):
            raise MonidError('Monid could not start this contact lookup.')
        if not isinstance(run, dict):
            raise MonidError('Monid returned an unreadable response.')
        return run
