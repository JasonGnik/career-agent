import hashlib

import pytest

from career_agent.api import LOCAL_SCOPE as scope
from career_agent.apply_deck import decide, enqueue_prep, execute_deck
from career_agent.deck_offline import seed
from career_agent.finder.backlog import Backlog
from career_agent.portable import export_profile, import_profile
from career_agent.receipts import KIND, save_receipt
from career_agent.store import Store, ident, now


@pytest.fixture
def store(tmp_path):
    store = Store(tmp_path / 'deck-offline')
    Backlog(store, scope)
    seed(store, scope)
    return store


def dry_run(store, refresh=False):
    enqueue_prep(store, scope, 1, offline=True, refresh=refresh)
    card = execute_deck(store, store.claim())
    decide(store, scope, 1, action='accept', version=card['version'])
    result = execute_deck(store, store.claim())
    assert result['status'] == 'dry_run_filled', result.get('reason')
    return result


def test_retry_and_export(store, tmp_path):
    result = dry_run(store)
    first, = store.all(scope, KIND)
    assert first['mode'] == 'dry_run' and first['dispatched_at'] is None
    assert first['approved_at'] == result['accepted_at'] and first['final_url']
    for row in result['readback']:
        field = next(f for f in first['fields'] if f['id'] == row['id'])
        assert field['readback_value'] == row['value']
        assert field['approved_value'] == result['answers'][row['id']]['value']
        assert field['source'] == result['answers'][row['id']]['source']
        assert field['sha256'] == row.get('sha256')
    dry_run(store, refresh=True)
    with store.db() as db:
        db.execute("DELETE FROM records WHERE kind='apply_card'")
    checkpoint = tmp_path / 'checkpoint.careerprofile'
    export_profile(store.app_path.parent, checkpoint, include_receipts=False)
    import_profile(checkpoint, tmp_path / 'cloud')
    assert not Store(tmp_path / 'cloud').all(scope, KIND)
    assert not (tmp_path / 'cloud' / 'submission-receipts').exists()
    archive = tmp_path / 'test.careerprofile'
    export_profile(store.app_path.parent, archive)
    target = tmp_path / 'restored'
    import_profile(archive, target)
    second, original = Store(target).all(scope, KIND)
    assert original == first and original['id'] != second['id']
    for receipt in (original, second):
        shot = target / 'submission-receipts' / (receipt['id'] + '.png')
        assert hashlib.sha256(shot.read_bytes()).hexdigest() == receipt['screenshot']['sha256']


@pytest.mark.parametrize('status', ['submitted', 'submission_unconfirmed', 'verification_pending'])
def test_live_result(store, status):
    card = dict(finder_id=1, job=dict(company='Fixture', title='Engineer'), authorized_submit=True,
                accepted_at=now(), apply_run_id=ident())
    result = dict(dispatched_at=now(), submit_clicked=True, evidence={'text': 'Fixture confirmation'})
    with store.db() as db:
        save_receipt(db, scope, card, result, status, None)
    receipt, = store.all(scope, KIND)
    assert receipt['mode'] == 'live' and receipt['final_status'] == status
    assert receipt['dispatched_at'] == result['dispatched_at']
    assert receipt['evidence'] == result['evidence']


def test_interrupted_attempt(store):
    enqueue_prep(store, scope, 1, offline=True)
    card = execute_deck(store, store.claim())
    decide(store, scope, 1, action='accept', version=card['version'])
    run = store.claim()
    store.recover()
    store.recover()
    receipt, = store.all(scope, KIND)
    assert receipt['id'] == run['id'] and receipt['final_status'] == 'needs_manual'
    assert receipt['dispatched_at'] is None and receipt['screenshot'] is None
    assert receipt['fields'][0]['approved_value'] and receipt['fields'][0]['readback_status'] is None

def test_private_receipt_and_persistent_flags(store):
    from fastapi.testclient import TestClient
    from career_agent.api import create_app

    dry_run(store)
    root = store.app_path.parent
    client = TestClient(create_app(root))
    summary, = client.get('/applications/history').json()['receipts']
    assert summary['flag_count'] == 0 and 'fields' not in summary
    path = '/tracker/receipts/' + summary['id']
    receipt = client.get(path).json()
    assert receipt['application_id'] == 'finder-1'
    shot = client.get(path + '/screenshot')
    assert shot.headers['cache-control'] == 'no-store'
    assert shot.content == client.get('/apply-deck/1/screenshot').content
    assert hashlib.sha256(shot.content).hexdigest() == receipt['screenshot']['sha256']
    assert client.post(path + '/flags', json={'field_id': 'missing'}).status_code == 422
    for key in (None, 'first', 'first'):
        flags = client.post(path + '/flags', json={'field_id': key, 'note': 'Check this'}).json()
    assert [flag['field_id'] for flag in flags] == [None, 'first']
    client = TestClient(create_app(root))
    assert client.get(path).json() == {**receipt, 'flags': flags}
    assert client.get('/applications/history').json()['receipts'][0]['flag_count'] == 2
    file = root / 'submission-receipts' / (receipt['id'] + '.png')
    file.write_bytes(b'changed')
    assert client.get(path + '/screenshot').status_code == 409
    file.unlink()
    file.symlink_to(root / 'application.db')
    assert client.get(path + '/screenshot').status_code == 404
    store.put('other', KIND, 'private', receipt)
    assert client.get('/tracker/receipts/private').status_code == 404
    assert client.post('/tracker/receipts/private/flags', json={}).status_code == 404
