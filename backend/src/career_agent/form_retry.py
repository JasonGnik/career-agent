"""Pace public schema reads on the single application worker, never browser fills."""
import json
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime

import httpx

from .config import settings
from .store import now

SLOT = timedelta(seconds=10)
MIN_GAP = timedelta(seconds=5)
MAX_RETRIES = 4


class FormWait(Exception):
    def __init__(self, ats, retry_at, *, refused=False):
        self.ats = ats
        self.retry_at = retry_at.isoformat()
        self.refused = refused


def retry_time(stamp, delay, header):
    deadline = stamp + timedelta(seconds=delay)
    try:
        requested = (stamp + timedelta(seconds=int(header)) if header.isdecimal()
                     else parsedate_to_datetime(header).astimezone(stamp.tzinfo))
        return max(deadline, requested)
    except (ValueError, TypeError, OverflowError):
        return deadline


def pause(store, scope, ats, header='', previous=30):
    delay = min(900, previous * 2)
    due = retry_time(datetime.fromisoformat(now()), delay, header)
    store.put(scope, 'form_limit', ats, dict(delay=delay, due=due.isoformat(), tail=(due + SLOT).isoformat()))
    return due


def reserve_slot(store, scope, ats):
    limit = store.get(scope, 'form_limit', ats)
    if not limit:
        return 30
    stamp = datetime.fromisoformat(now())
    tail = datetime.fromisoformat(limit['tail'])
    if stamp < datetime.fromisoformat(limit['due']):
        store.put(scope, 'form_limit', ats, dict(delay=limit['delay'], due=limit['due'], tail=(tail + SLOT).isoformat()))
        raise FormWait(ats, tail)
    if stamp > tail + timedelta(minutes=5):
        store.remove(scope, 'form_limit', ats)
        return 30
    store.put(scope, 'form_limit', ats, dict(delay=30, due=(stamp + MIN_GAP).isoformat(),
                                            tail=max(tail, stamp + SLOT).isoformat()))
    return limit['delay']


def read_schema(store, scope, posting, reader):
    ats = posting.ats
    previous = reserve_slot(store, scope, ats)
    try:
        return reader(posting)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 429:
            due = pause(store, scope, ats, exc.response.headers.get('Retry-After', ''), previous)
            raise FormWait(ats, due, refused=True) from None
        raise ValueError(f'{ats.capitalize()} application form request returned HTTP {exc.response.status_code}.') from None


def legacy_failure(card):
    """Only failures from superseded dry-run and schema readers qualify."""
    if (not card.get('version') or card.get('status') != 'needs_manual' or card.get('submitted_at')
            or card.get('authorized_submit') or card.get('submit_clicked') or card.get('offline')):
        return None
    ats = card.get('job', {}).get('ats')
    reason = card.get('reason')
    if not card.get('accepted_at'):
        if ats in ('ashby', 'greenhouse', 'lever') and reason == f'{ats.capitalize()} application form request returned HTTP 429.':
            return 'limited'
        if ats == 'greenhouse' and reason == 'Prepare stopped (ValidationError).':
            return 'prepare'
        return None
    if card.get('authorized_submit') is not False or card.get('submit_clicked') is not False:
        return None
    if ats == 'ashby' and reason == 'Employer form could not be verified against the approved card.':
        return 'prepare'
    if card.get('attachment_mode') == 'placeholder' and (
            (ats == 'ashby' and reason == 'Dry run blocked the Ashby upload. The attachment could not be verified.')
            or (ats == 'lever' and reason == 'The employer reported an upload or resume parsing failure.')):
        return 'restore'


def recover_preparations(store):
    from .apply_deck import enqueue_prep

    online = settings(store.app_path.parent)['CAREER_ALLOW_LIVE'] == '1'
    with store.db() as db:
        rows = db.execute("""SELECT scope, payload FROM records WHERE kind='apply_card'
            AND json_extract(payload,'$.status')='needs_manual'""").fetchall()
    for scope, data in rows:
        card = json.loads(data)
        recovery = legacy_failure(card)
        if not recovery or (not online and recovery != 'restore'):
            continue
        if recovery == 'limited' and not store.get(scope, 'form_limit', card['job']['ats']):
            pause(store, scope, card['job']['ats'])
        try:
            enqueue_prep(store, scope, card['finder_id'], retry=True, from_review=True, recover_version=card['version'])
        except ValueError:
            continue
