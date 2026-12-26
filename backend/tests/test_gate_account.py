import hashlib
import json
import os
from pathlib import Path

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


class PasswordField:
    def get_attribute(self, name):
        return 'password'

    def fill(self, value):
        self.value = value


def test_account_vault_survives_restart_and_isolates_workspaces(tmp_path):
    host, email = 'careers.example.org', 'candidate@example.org'
    first, second = PasswordField(), PasswordField()
    account = WorkdayAccount(tmp_path, host, email)
    with account.signing_in():
        account.fill_password([first], creating=True)
        account.mark('registration_pending')
    reopened = WorkdayAccount(tmp_path, host, email.upper())
    assert reopened.status() == 'registration_pending'
    reopened.fill_password([second], creating=False)
    assert first.value == second.value
    for path in tmp_path.rglob('*'):
        if path.is_file():
            if os.name != 'nt':
                assert path.stat().st_mode & 0o077 == 0
            assert host not in path.name
            assert all(value.encode() not in path.read_bytes() for value in (host, email, first.value))
    with pytest.raises(ValueError, match='different profile'):
        WorkdayAccount(tmp_path, host, 'another@example.org').status()
    other = tmp_path / 'other'
    other.mkdir()
    assert WorkdayAccount(other, host, email).status() is None


def test_legacy_vault_migrates_on_first_read_without_losing_other_tenants(tmp_path):
    hosts = ['one.example.org', 'two.example.org']
    email = 'candidate@example.org'
    records = {host: dict(email=email, password='example-' + host, status='signed_in') for host in hosts}
    path = WorkdayAccount(tmp_path, hosts[0], email).path
    path.write_text(json.dumps(records))
    assert WorkdayAccount(tmp_path, hosts[0], email).status() == 'signed_in'
    assert email.encode() not in path.read_bytes()
    for host in hosts:
        field = PasswordField()
        WorkdayAccount(tmp_path, host, email).fill_password([field], creating=False)
        assert field.value == records[host]['password']


@pytest.mark.parametrize('damage', ['key', 'ciphertext'])
def test_cannot_silently_replace_an_unreadable_vault(tmp_path, damage):
    account = WorkdayAccount(tmp_path, 'careers.example.org', 'candidate@example.org')
    account.fill_password([], creating=True)
    key, = tmp_path.rglob('*.key')
    if damage == 'key':
        key.unlink()
    else:
        payload = json.loads(account.path.read_text())
        token = payload['token']
        payload['token'] = token[:42] + ('X' if token[42] != 'X' else 'Y') + token[43:]
        account.path.write_text(json.dumps(payload))
    before = account.path.read_bytes()
    with pytest.raises(ValueError, match='vault'):
        account.fill_password([], creating=True)
    assert account.path.read_bytes() == before
    if damage == 'key':
        assert not key.exists()


def test_readiness_reuses_the_app_vault_across_postings_without_a_ledger(tmp_path, monkeypatch):
    from career_agent.generic_application import parse_deck_posting
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / 'evals/readiness'))
    from candidate import account_for

    url = 'https://example.taleo.net/careersection/200/jobdetail.ftl?job='
    email = 'candidate@example.org'
    first, second = PasswordField(), PasswordField()
    with account_for(tmp_path, parse_deck_posting(url + '01'), email) as account:
        account.fill_password([first], creating=True)
        account.mark('signed_in')
    with account_for(tmp_path, parse_deck_posting(url + '02'), email) as account:
        assert account.status() == 'signed_in'
        account.fill_password([second], creating=False)
    assert first.value == second.value
    assert not (tmp_path / 'ledger.jsonl').exists()
