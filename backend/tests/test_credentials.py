import json
import secrets
from shutil import copytree
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet

from career_agent import config, credentials, monid_connection
from career_agent.google_tools import save_oauth_token
from career_agent.workday_accounts import WorkdayAccount


@pytest.fixture
def native(monkeypatch):
    entries = {}
    vault = SimpleNamespace(
        get_password=lambda service, user: entries.get((service, user)),
        set_password=lambda service, user, value: entries.update({(service, user): value}),
        delete_password=lambda service, user: entries.pop((service, user)),
    )
    monkeypatch.setattr(credentials, 'NATIVE', True)
    monkeypatch.setattr(credentials, 'backend', lambda: vault)
    monkeypatch.delenv('CAREER_CONFIG_ENV_ONLY', raising=False)
    return entries


def test_new_credentials_round_trip_outside_the_workspace(tmp_path, native):
    key = secrets.token_urlsafe()
    token = secrets.token_urlsafe(3000)
    config.save_provider(tmp_path, {'OPENAI_API_KEY': key, 'CAREER_RUN_CAP_USD': '2'})
    save_oauth_token(tmp_path / 'google', token)
    monid_connection.store_credential(tmp_path, {'key': key})
    account = WorkdayAccount(tmp_path, 'tenant.example', 'candidate@example.invalid')
    account.fill_password([], creating=True)
    assert account.status() == 'reserved'
    assert config.provider_settings(tmp_path)['OPENAI_API_KEY'] == key
    assert monid_connection.saved_credential(tmp_path) == {'key': key}
    assert credentials.read(tmp_path / credentials.GOOGLE) == token
    assert not account.key.exists()
    assert all(len(chunk.encode('utf-16-le')) <= 2560 for chunk in native.values())
    for path in tmp_path.rglob('*'):
        if path.is_file():
            assert all(chunk.encode() not in path.read_bytes() for chunk in native.values())
    credentials.erase(tmp_path)
    assert not native


def test_migrate_and_copy_preserve_both_profiles(tmp_path, native):
    source, target = tmp_path / 'script', tmp_path / 'desktop'
    source.mkdir()
    key = Fernet.generate_key()
    token = secrets.token_urlsafe()
    for name, value in ((credentials.GOOGLE, token), (credentials.WORKDAY, key.decode()),
                        (credentials.MONID, json.dumps({'key': token}))):
        path = source / name
        path.parent.mkdir()
        path.write_text(value)
    provider = source / 'provider.json'
    provider.write_text(json.dumps({'META_MODEL_API_KEY': token, 'CAREER_RUN_CAP_USD': '3'}))
    credentials.migrate(source)
    credentials.migrate(source)
    assert len(native) == 4
    assert not any((source / path).exists() for path in credentials.PATHS)
    assert json.loads(provider.read_text()) == {'CAREER_RUN_CAP_USD': '3'}
    copytree(source, target)
    with pytest.raises(credentials.CredentialError):
        credentials.read(target / credentials.GOOGLE)
    destination = tmp_path / 'imported'
    credentials.copy_references(source, target, destination)
    target.rename(destination)
    target = destination
    credentials.erase(source)
    assert credentials.read(target / credentials.GOOGLE) == token
    assert credentials.read(target / credentials.WORKDAY) == key.decode()
    assert monid_connection.saved_credential(target) == {'key': token}
    assert config.provider_settings(target)['META_MODEL_API_KEY'] == token


@pytest.mark.parametrize('operation', ['get_password', 'set_password'])
def test_failed_migration_never_loses_legacy_or_writes_new_plaintext(tmp_path, native, monkeypatch, operation):
    token = secrets.token_urlsafe()
    path = tmp_path / credentials.GOOGLE
    path.parent.mkdir()
    path.write_text(token)
    def fail(*args):
        raise RuntimeError(token)
    with monkeypatch.context() as patch:
        patch.setattr(credentials.backend(), operation, fail)
        with pytest.raises(credentials.CredentialError):
            credentials.migrate(tmp_path)
        assert path.read_text() == token
        with pytest.raises(credentials.CredentialError) as err:
            config.save_provider(tmp_path, {'GEMINI_API_KEY': token})
        assert token not in str(err.value)
        assert not (tmp_path / 'provider.json').exists()
    assert not native
    credentials.migrate(tmp_path)
    assert not path.exists()
    assert credentials.read(path) == token


def test_refresh_cannot_restore_previous_consent(tmp_path, native):
    home = tmp_path / 'google'
    first, replacement = secrets.token_urlsafe(), secrets.token_urlsafe()
    save_oauth_token(home, first)
    previous = credentials.revision(tmp_path / credentials.GOOGLE)
    save_oauth_token(home, replacement)
    save_oauth_token(home, secrets.token_urlsafe(), previous=previous)
    assert list(native.values()) == [replacement]


def test_conflicting_plaintext_and_vault_entries_preserve_both(tmp_path, native):
    first, second = secrets.token_urlsafe(), secrets.token_urlsafe()
    config.save_provider(tmp_path, {'GEMINI_API_KEY': first})
    path = tmp_path / 'provider.json'
    path.write_text(json.dumps({'GEMINI_API_KEY': second}))
    with pytest.raises(credentials.CredentialError):
        credentials.migrate(tmp_path)
    assert json.loads(path.read_text())['GEMINI_API_KEY'] == second
    assert json.loads(next(iter(native.values())))['GEMINI_API_KEY'] == first


def test_erase_retries_after_a_partial_os_credential_deletion(tmp_path, native, monkeypatch):
    save_oauth_token(tmp_path / 'google', secrets.token_urlsafe(3000))
    initial = len(native)
    vault = credentials.backend()
    remove = vault.delete_password

    def interrupted(service, user):
        if len(native) < initial:
            raise OSError
        remove(service, user)

    with monkeypatch.context() as patch:
        patch.setattr(vault, 'delete_password', interrupted)
        with pytest.raises(credentials.CredentialError):
            credentials.erase(tmp_path)
    assert 0 < len(native) < initial
    credentials.erase(tmp_path)
    assert not native


@pytest.mark.parametrize('after_commit', [False, True])
def test_interrupted_rotation_restarts_with_only_committed_secret(tmp_path, native, monkeypatch, after_commit):
    first, second = secrets.token_urlsafe(), secrets.token_urlsafe()
    path = tmp_path / credentials.GOOGLE
    save_oauth_token(path.parent, first)

    def interrupted(*args):
        raise SystemExit

    with monkeypatch.context() as patch:
        patch.setattr(credentials.backend(), 'delete_password' if after_commit else 'get_password', interrupted)
        with pytest.raises(SystemExit):
            save_oauth_token(path.parent, second)
    assert credentials.read(path) == (second if after_commit else first)
    assert len(native) == 1


def test_encrypted_transfer_rekeys_passwords_at_the_installed_path(tmp_path, native, monkeypatch):
    from zipfile import ZipFile

    from career_agent.backup import Backup
    from career_agent.cloud import restore
    from career_agent.portable import export_profile
    from career_agent.store import Store
    from career_agent.workday_accounts import WorkdayVault

    original, restored = tmp_path / 'original', tmp_path / 'restored'
    Store(original)
    WorkdayAccount(original, 'example.test', 'test@example.invalid').fill_password([], creating=True)
    archive = tmp_path / 'private.careerprofile'
    export_profile(original, archive)
    with ZipFile(archive) as profile_zip:
        assert 'private/workday-accounts.json' not in profile_zip.namelist()
    phrase = secrets.token_urlsafe()
    cipher = Backup('owner', phrase)
    encrypted = cipher.seal(archive.read_bytes(), WorkdayVault(original).snapshot())
    profile, accounts = Backup.open('owner', phrase, encrypted)
    assert profile == archive.read_bytes()
    native.clear()

    with monkeypatch.context() as patch:
        patch.setattr(credentials, 'backend', lambda: None)
        with pytest.raises(credentials.CredentialError):
            restore(archive, restored, accounts)
    assert not restored.exists()
    restore(archive, restored, accounts)
    matches = WorkdayVault(restored).snapshot() == accounts
    assert matches and native
    assert not (restored / credentials.WORKDAY).exists()
