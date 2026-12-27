"""Tenant-bound candidate credentials. Only masked browser controls receive the secret."""
import hashlib
import json
import os
import secrets
import string
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile

from cryptography.fernet import Fernet, InvalidToken

from .file_io import lock_exclusive, private_fd
from .store import now
from . import credentials


def private_folder(folder):
    folder.mkdir(mode=0o700, exist_ok=True)
    if folder.is_symlink() or folder.is_junction():
        raise ValueError('Candidate account vault directory is unavailable.')
    folder.chmod(0o700)
    return folder


def replace_private(path, payload):
    with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        try:
            temp.write(payload)
            temp.flush()
            os.fsync(temp.fileno())
            temp.close()
            os.replace(temp.name, path)
        finally:
            Path(temp.name).unlink(missing_ok=True)


class WorkdayVault:
    def __init__(self, root: Path):
        self.path = private_folder(root / 'private') / 'workday-accounts.json'
        self.key = root / credentials.WORKDAY

    def _cipher(self, *, create=False, destination=None):
        with credentials.locked(self.key):
            key = credentials.read(self.key)
            if key is None:
                if not create:
                    raise FileNotFoundError
                key = Fernet.generate_key().decode()
                credentials.write(self.key, key, destination=destination)
            return Fernet(key)

    def _load(self):
        try:
            with os.fdopen(private_fd(self.path), 'rb') as vault:
                raw = vault.read()
        except FileNotFoundError:
            return {}
        try:
            payload = json.loads(raw)
            if isinstance(payload, dict) and 'version' not in payload:
                # Upgrade the previous plaintext host map in place under the same file lock.
                if not payload or not all(isinstance(row, dict) and 'email' in row and 'status' in row
                                          for row in payload.values()):
                    raise ValueError
                self._save(payload)
                return payload
            if not isinstance(payload, dict) or payload.get('version') != 1 or not isinstance(payload.get('token'), str):
                raise ValueError
            return json.loads(self._cipher().decrypt(payload['token']))
        except (InvalidToken, OSError, ValueError):
            raise ValueError('Cannot open the candidate account vault. Restore the vault and its original key.') from None

    @contextmanager
    def _locked(self):
        fd = private_fd(self.path.with_suffix('.lock'), os.O_RDWR | os.O_CREAT)
        with os.fdopen(fd, 'r+', encoding='utf-8') as lock:
            lock_exclusive(lock)
            accounts = self._load()
            yield accounts

    def _save(self, accounts, destination=None):
        token = self._cipher(create=True, destination=destination).encrypt(json.dumps(accounts).encode())
        replace_private(self.path, json.dumps(dict(version=1, token=token.decode())).encode())

    def snapshot(self):
        with self._locked() as accounts:
            return accounts

    def install(self, accounts, destination):
        if self.path.exists() or self.key.exists() or self.key.with_suffix('.ref').exists():
            raise ValueError('Restore requires an empty password vault.')
        self._save(accounts, destination / credentials.WORKDAY)


class WorkdayAccount(WorkdayVault):
    def __init__(self, root: Path, host: str, email: str):
        if not email:
            raise ValueError('Workday sign-in needs a profile email.')
        self.host = host.lower()
        self.email = email
        super().__init__(root)

    @contextmanager
    def signing_in(self):
        # Concurrent applications at one employer share the same candidate account.
        tenant = hashlib.sha256(self.host.encode()).hexdigest()
        path = self.path.parent / (tenant + '.signin.lock')
        fd = private_fd(path, os.O_RDWR | os.O_CREAT)
        with os.fdopen(fd, 'r+', encoding='utf-8') as lock:
            lock_exclusive(lock)
            yield

    @contextmanager
    def _locked(self):
        with super()._locked() as accounts:
            if self.host in accounts and accounts[self.host]['email'].casefold() != self.email.casefold():
                raise ValueError('Candidate account belongs to a different profile email.')
            yield accounts

    def status(self):
        with self._locked() as accounts:
            return accounts.get(self.host, {}).get('status')

    def registration_requested_at(self):
        with self._locked() as accounts:
            return accounts.get(self.host, {}).get('registration_pending_at')

    def fill_password(self, controls, *, creating, length=24):
        """Reserve before registration so a lost browser response cannot create a second identity."""
        if not 16 <= length <= 24:
            raise ValueError('Unsupported candidate password length.')
        with self._locked() as accounts:
            saved = accounts.get(self.host)
            if creating and saved and saved['status'] != 'reserved':
                raise ValueError('Workday tenant account already exists. Retry sign-in.')
            if creating and (not saved or len(saved['password']) != length):
                alphabet = [string.ascii_lowercase, string.ascii_uppercase, string.digits, '!@#$%*-_']
                password = [secrets.choice(group) for group in alphabet]
                password.extend(secrets.choice(''.join(alphabet)) for _ in range(length - len(alphabet)))
                secrets.SystemRandom().shuffle(password)
                stamp = now()
                accounts[self.host] = dict(email=self.email, password=''.join(password), status='reserved',
                                           created_at=stamp, updated_at=stamp)
                self._save(accounts)
            secret = accounts[self.host]['password']
        try:
            for control in controls:
                if control.get_attribute('type') != 'password':
                    raise ValueError
                control.fill(secret)
        except Exception:
            # Playwright call logs can include the argument to fill().
            raise ValueError('Workday password control unavailable.') from None

    def mark(self, status):
        if status not in ('registration_pending', 'created', 'signed_in', 'needs_email_verification', 'sign_in_required', 'failed'):
            raise ValueError('Unknown Workday account status.')
        with self._locked() as accounts:
            record = accounts[self.host]
            stamp = now()
            record.update(status=status, updated_at=stamp)
            record[status + '_at'] = stamp
            if status == 'failed':
                record['reason'] = 'Authentication unconfirmed'
            else:
                record.pop('reason', None)
            self._save(accounts)
