"""Tenant-bound candidate credentials. Only masked browser controls receive the secret."""
from .file_io import lock_exclusive, private_fd
import json
import os
import secrets
import string
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile

from .store import now


class WorkdayAccount:
    def __init__(self, root: Path, host: str, email: str):
        if not email:
            raise ValueError('Workday sign-in needs a profile email.')
        self.host = host
        self.email = email
        folder = root / 'private'
        folder.mkdir(mode=0o700, exist_ok=True)
        if folder.is_symlink():
            raise ValueError('Workday private directory is unavailable.')
        folder.chmod(0o700)
        self.path = folder / 'workday-accounts.json'

    @contextmanager
    def signing_in(self):
        # Concurrent applications at one employer share the same candidate account.
        path = self.path.parent / (self.host + '.signin.lock')
        fd = private_fd(path, os.O_RDWR | os.O_CREAT)
        with os.fdopen(fd, 'r+', encoding='utf-8') as lock:
            lock_exclusive(lock)
            yield

    @contextmanager
    def _locked(self):
        path = self.path
        fd = private_fd(path.with_suffix('.lock'), os.O_RDWR | os.O_CREAT)
        with os.fdopen(fd, 'r+', encoding='utf-8') as lock:
            lock_exclusive(lock)
            try:
                with os.fdopen(private_fd(path), encoding='utf-8') as vault:
                    accounts = json.load(vault)
            except FileNotFoundError:
                accounts = {}
            if self.host in accounts and accounts[self.host]['email'].casefold() != self.email.casefold():
                raise ValueError('Workday tenant account belongs to a different profile email.')
            yield accounts

    def _save(self, accounts):
        with NamedTemporaryFile(mode='w', dir=self.path.parent, delete=False, encoding='utf-8') as temp:
            try:
                json.dump(accounts, temp)
                temp.flush()
                os.fsync(temp.fileno())
                temp.close()
                os.replace(temp.name, self.path)
            finally:
                Path(temp.name).unlink(missing_ok=True)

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
