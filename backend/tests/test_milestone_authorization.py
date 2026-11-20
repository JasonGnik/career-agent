import pytest
from career_agent.store import Store


def test_increment_preserves_history_and_does_not_stack_unused_credit(tmp_path):
    store = Store(tmp_path)
    store.start_experiment_budget(1)
    charge = store.reserve('s', 'r', .2, 9, 1)
    store.settle('s', charge, .1)
    first = store.authorize_milestone('drafts-1', 3, 'Explicit user approval')
    assert first['cap_usd'] == pytest.approx(3.1)
    assert store.experiment_budget()['remaining_usd'] == pytest.approx(3)
    again = Store(tmp_path).authorize_milestone('drafts-1', 3, 'retry')
    assert again == first
    assert store.usage('s')['actual'] == .1
    held = store.reserve('s', 'next-run', .2, 9, 1)
    current = store.experiment_budget()['current_milestone']
    assert current['authorized_usd'] == 3
    assert current['actual_usd'] == 0
    assert current['remaining_usd'] == pytest.approx(2.8)
    store.settle('s', held, .05)
    assert store.experiment_budget()['current_milestone']['actual_usd'] == pytest.approx(.05)
    assert store.experiment_budget()['current_milestone']['remaining_usd'] == pytest.approx(2.95)
    with pytest.raises(ValueError):
        store.authorize_milestone('drafts-1', 4, 'changed')


def test_explicit_increment_preserves_uncertain_reservation(tmp_path):
    store = Store(tmp_path)
    store.start_experiment_budget(1)
    charge = store.reserve('s', 'r', .2, 9, 1)
    store.authorize_milestone('next', 3, 'approval')
    state = store.experiment_budget()
    assert state['reserved_usd'] == pytest.approx(.2)
    assert state['remaining_usd'] == pytest.approx(2.8)
    store.settle('s', charge, .1)
    assert store.experiment_budget()['remaining_usd'] == pytest.approx(2.9)


def test_increment_cannot_override_pricing_review(tmp_path):
    store = Store(tmp_path)
    store.start_experiment_budget(1)
    store.pause_experiment_budget('Reported charge exceeded reservation; pricing review required')
    with pytest.raises(ValueError):
        store.authorize_milestone('next', 3, 'approval')
    assert store.experiment_budget()['status'] == 'paused'
