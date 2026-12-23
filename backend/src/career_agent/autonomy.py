"""Candidate-owned application policy and the daily submission guard."""
from datetime import datetime
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import Field

from .letter_policy import get_policy
from .models import StrictModel
from .submission_mode import submit_enabled
from .store import now


ACTIVE_FILL = ('filling', 'awaiting_answer', 'awaiting_verification', 'captcha_pending')


class PolicyBlocked(ValueError):
    pass


class DailyLimit(PolicyBlocked):
    pass


class ApplyPolicy(StrictModel):
    daily_apply_cap: int = Field(default=10, ge=0, strict=True)
    autonomy_level: Literal['approve_every', 'auto_ready', 'auto_threshold'] = 'approve_every'


def read_policy(store, scope):
    saved = store.get(scope, 'settings', 'apply_policy') or {}
    if 'daily_apply_cap' not in saved and store.get(scope, 'settings', 'finder_profile'):
        weekly = store.get(scope, 'settings', 'weekly_target')
        if weekly:
            saved['daily_apply_cap'] = (weekly['limit'] + 6) // 7
    return ApplyPolicy(**{k: saved[k] for k in ApplyPolicy.model_fields if k in saved}).model_dump()


def save_policy(store, scope, *, daily_apply_cap, autonomy_level):
    policy = ApplyPolicy(daily_apply_cap=daily_apply_cap, autonomy_level=autonomy_level).model_dump()
    store.put(scope, 'settings', 'apply_policy', policy)
    return policy


def require_capacity(store, db, scope, *, reserved_id=None):
    """Check inside the same BEGIN IMMEDIATE that records filling or claims a dispatch.

    A live fill reserves its place even across midnight. Definite failures and dry
    runs free it. An unconfirmed dispatch holds a place for the day it left.
    """
    cap = read_policy(store, scope)['daily_apply_cap']
    tz = ZoneInfo(store.preferences(scope)['timezone'])
    today = datetime.fromisoformat(now()).astimezone(tz).date()

    def is_today(stamp):
        return stamp and datetime.fromisoformat(stamp).astimezone(tz).date() == today

    occupied = set()
    pending = set()
    rows = db.execute("""SELECT id, kind, json_extract(payload,'$.status') AS status,
        json_extract(payload,'$.submitted_at') AS submitted,
        json_extract(payload,'$.authorized_submit') AS authorized,
        coalesce(json_extract(payload,'$.claimed_at'), json_extract(payload,'$.updated_at'), created_at) AS stamp
        FROM records WHERE scope=? AND kind IN ('application','submission_attempt')""", (scope,))
    for row in rows:
        status = row['status']
        if row['kind'] == 'submission_attempt':
            counts = status not in ('confirmed', 'verification_pending') and is_today(row['stamp'])
        elif row['submitted']:
            counts = is_today(row['submitted'])
        elif status == 'verification_pending':
            # The application supersedes any earlier claim for the same dispatch.
            pending.add(row['id'])
            continue
        elif status in ACTIVE_FILL:
            counts = row['authorized']
        else:
            counts = status in ('submitted', 'applied', 'submission_unconfirmed') and is_today(row['stamp'])
        if counts:
            occupied.add(row['id'])
    occupied.difference_update(pending)
    occupied.discard(reserved_id)
    if len(occupied) >= cap:
        raise DailyLimit('Daily application cap reached. Check your settings or wait until tomorrow.')


def require_automatic(store, db, scope, card):
    from .finder.queue import engine_criteria, saved_settings

    if submit_enabled(store.app_path.parent):
        raise PolicyBlocked('Use Apply to approve this employer submission.')
    mode = read_policy(store, scope)['autonomy_level']
    if mode == 'approve_every':
        raise PolicyBlocked('Manual approval is required.')
    if mode == 'auto_threshold':
        row = db.execute('SELECT overall,search_id FROM finder_jobs WHERE scope=? AND id=?',
                         (scope, card['finder_id'])).fetchone()
        if not row or row['overall'] is None or row['overall'] < engine_criteria(
                saved_settings(store, scope, row['search_id'])).apply_threshold:
            raise PolicyBlocked('The Finder score does not meet the application threshold.')


def require_dispatch(store, scope, card):
    """Policy can change while a browser is queued or waiting on a wizard step."""
    if card.get('letter_revision') != get_policy(store, scope).revision:
        raise PolicyBlocked('Your cover letter changed. Review this application again.')
    if card.get('automatic') and card.get('authorized_submit'):
        raise PolicyBlocked('Use Apply to approve this employer submission.')
    if card.get('automatic') or card['authorized_submit']:
        with store.db() as db:
            if card.get('automatic'):
                require_automatic(store, db, scope, card)
            require_capacity(store, db, scope, reserved_id=card['id'])
