import pytest

from career_agent.autonomy import DailyLimit, require_capacity, save_policy
from career_agent.store import Store, now


SCOPE = 'local-candidate'


@pytest.fixture
def store(tmp_path):
    store = Store(tmp_path)
    save_policy(store, SCOPE, daily_apply_cap=1, autonomy_level='approve_every')
    return store


def attempt(store, key, phase):
    store.put(SCOPE, 'submission_attempt', key, dict(status=phase, phase=phase, claimed_at=now()))


@pytest.mark.parametrize('phase', [None, 'verification_pending', 'claimed', 'dispatching'])
def test_pending_leaves_the_only_slot_free(store, phase):
    if phase:
        attempt(store, 'pending', phase)
    store.put(SCOPE, 'application', 'pending',
              dict(status='verification_pending', updated_at=now(), authorized_submit=True))
    with store.db() as db:
        require_capacity(store, db, SCOPE)


def test_pending_attempt_alone_leaves_capacity(store):
    attempt(store, 'pending', 'verification_pending')
    with store.db() as db:
        require_capacity(store, db, SCOPE)


@pytest.mark.parametrize('status, phase', [
    ('submitted', 'confirmed'),
    ('filling', None),
    ('awaiting_verification', None),
    ('submission_unconfirmed', None),
    (None, 'claimed'),
    (None, 'dispatching'),
    (None, 'uncertain'),
])
def test_other_submissions_still_hold_the_slot(store, status, phase):
    store.put(SCOPE, 'application', 'pending', dict(status='verification_pending', updated_at=now()))
    if status:
        store.put(SCOPE, 'application', 'other', dict(
            status=status, updated_at=now(), authorized_submit=True,
            submitted_at=now() if status == 'submitted' else None))
    if phase:
        attempt(store, 'other', phase)
    with store.db() as db, pytest.raises(DailyLimit):
        require_capacity(store, db, SCOPE, reserved_id='pending')
