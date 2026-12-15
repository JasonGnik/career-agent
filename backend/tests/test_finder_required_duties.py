from datetime import date

import pytest
from pydantic import ValidationError

from career_agent.finder.decision import decide
from career_agent.finder.freehire import opening
from career_agent.finder.options import Selections, derive, migrate
from career_agent.finder.preferences import FinderPreferences
from career_agent.finder.queue import save_settings, saved_settings
from career_agent.store import Store


def test_required_duties_are_opt_in_and_owner_scoped(tmp_path):
    store = Store(tmp_path)
    selected = Selections(required_duties=['direct_reports'])
    with store.db() as db:
        save_settings(db, 'one', selected)
    criteria = derive(saved_settings(store, 'one'))
    assert migrate(criteria).required_duties == ['direct_reports']
    assert not saved_settings(store, 'two').required_duties
    for invalid in (['daily_operations'] * 2, ['unknown']):
        with pytest.raises(ValidationError):
            Selections(required_duties=invalid)


def test_unconfirmed_scope_is_visible():
    job = opening(dict(title='Coordinator', company='Dawn', location='Remote',
                       url='https://example.org/job/1', description='Plan weekly outreach.'))
    assert job
    config = derive(Selections(required_duties=['direct_reports']))
    result = decide(job, config, date(2026, 1, 1), FinderPreferences())
    assert result.decision == 'maybe'
    assert 'direct reports' in result.reason.lower()
