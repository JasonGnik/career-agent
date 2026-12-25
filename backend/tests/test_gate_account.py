import hashlib

import pytest

from career_agent.workday_accounts import WorkdayAccount


def test_shorter_password_policy_only_changes_unsubmitted_reservations(tmp_path):
    class Password:
        def get_attribute(self, name):
            return 'password'

        def fill(self, value):
            self.length = len(value)
            self.digest = hashlib.sha256(value.encode()).digest()

    account = WorkdayAccount(tmp_path, 'careers.example.org', 'candidate@example.org')
    field = Password()
    account.fill_password([field], creating=True)
    assert field.length == 24
    with pytest.raises(ValueError):
        account.fill_password([field], creating=True, length=8)
    account.fill_password([field], creating=True, length=18)
    assert field.length == 18
    saved = field.digest
    account.fill_password([field], creating=True, length=18)
    assert field.digest == saved
    account.mark('registration_pending')
    with pytest.raises(ValueError):
        account.fill_password([field], creating=True)
    account.fill_password([field], creating=False)
    assert field.digest == saved
