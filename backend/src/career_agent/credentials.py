"""Native credential storage for desktop workspaces. Linux servers keep private files."""
import hashlib
import json
import os
import sys
from contextlib import contextmanager
from pathlib import Path
from uuid import UUID, uuid4

from .file_io import atomic_write, lock_exclusive, private_fd

NATIVE = sys.platform in ('darwin', 'win32')
GOOGLE = Path('google/token.json')
WORKDAY = Path('.secrets/candidate-accounts.key')
MONID = Path('monid/credential')
PROVIDER = Path('provider.keys')
PATHS = (GOOGLE, WORKDAY, MONID, PROVIDER)


class CredentialError(OSError):
    pass


def backend():
    if sys.platform == 'darwin':
        from keyring.backends.macOS import Keyring
        return Keyring()
    from keyring.backends.Windows import WinVaultKeyring
    vault = WinVaultKeyring()
    vault.persist = 'local machine'
    return vault


@contextmanager
def locked(path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.parent.is_symlink() or path.parent.is_junction():
        raise CredentialError('Invalid credential directory.')
    with os.fdopen(private_fd(path.with_suffix('.lock'), os.O_RDWR | os.O_CREAT), 'r+') as guard:
        lock_exclusive(guard)
        yield


def _read(path):
    try:
        with os.fdopen(private_fd(path), encoding='utf-8') as file:
            return file.read()
    except FileNotFoundError:
        return None


def _entries(path, ref):
    if not ref:
        return []
    try:
        ident, total = ref.split('/')
        ident, total = UUID(ident), int(total)
        if 1 <= total <= 128:
            location = os.path.normcase(str(path.parent.resolve() / path.name))
            scope = hashlib.sha256(os.fsencode(location)).hexdigest()
            return [f'Career Agent/{scope}/{ident}/{index}' for index in range(total)]
    except (AttributeError, ValueError):
        pass
    raise CredentialError('Invalid credential reference.')


def _reference(path):
    ref = path.with_suffix('.ref')
    state = _read(ref)
    if state is None:
        return None
    current, pending = json.loads(state)
    if pending:
        if current == pending:
            raise CredentialError('Invalid credential reference.')
        _remove(_entries(path, pending))
        if current:
            atomic_write(ref, json.dumps([current, None]))
        else:
            ref.unlink()
    return current


def revision(path):
    if NATIVE:
        return _reference(path)
    try:
        stat = path.lstat()
        return stat.st_dev, stat.st_ino, stat.st_mtime_ns
    except FileNotFoundError:
        return None


def _remove(entries, *, staged=False):
    for service in entries:
        try:
            vault = backend()
            if staged or vault.get_password(service, 'Career Agent') is not None:
                vault.delete_password(service, 'Career Agent')
        except Exception:
            raise CredentialError('Unlock the system credential store and retry.') from None


def write(path, value, *, destination=None):
    """Caller holds the credential lock. Publish a new reference only after readback."""
    if not NATIVE:
        atomic_write(path, value)
        return
    old = _reference(path)
    # Windows Credential Manager limits each UTF-16 blob to 2560 bytes.
    chunks = [value[i:i+1024] for i in range(0, len(value), 1024)]
    if not value.isascii() or not 1 <= len(chunks) <= 128:
        raise CredentialError('Unsupported credential format.')
    new = f'{uuid4()}/{len(chunks)}'
    ref = path.with_suffix('.ref')
    # On restart only the second generation is retired, even if a process died during rotation.
    atomic_write(ref, json.dumps([old, new]))
    staged = []
    try:
        vault = backend()
        for service, chunk in zip(_entries(destination or path, new), chunks, strict=True):
            vault.set_password(service, 'Career Agent', chunk)
            staged.append(service)
            if vault.get_password(service, 'Career Agent') != chunk:
                raise CredentialError
        atomic_write(ref, json.dumps([new, old]))
    except Exception:
        _remove(staged, staged=True)
        raise CredentialError('Unlock the system credential store and retry.') from None
    path.unlink(missing_ok=True)
    if old:
        _reference(path)


def read(path):
    """Caller holds the credential lock. Migrate owner-only files on first access."""
    if NATIVE:
        entries = _entries(path, _reference(path))
        if entries:
            try:
                vault = backend()
                value = ''.join(vault.get_password(service, 'Career Agent') for service in entries)
            except Exception:
                raise CredentialError('Unlock the system credential store and retry.') from None
            legacy = _read(path)
            if legacy is not None:
                if legacy != value:
                    raise CredentialError('A different credential exists on disk. Check the workspace before retrying.')
                path.unlink()
            return value
    value = _read(path)
    if value is not None and NATIVE:
        write(path, value)
    return value


def delete(path):
    if NATIVE:
        _remove(_entries(path, _reference(path)))
        path.with_suffix('.ref').unlink(missing_ok=True)
    path.unlink(missing_ok=True)


def erase(root):
    for name in PATHS:
        with locked(root / name):
            delete(root / name)


def migrate(root):
    if not NATIVE:
        return
    from .config import provider_settings
    for name in (GOOGLE, MONID, WORKDAY):
        path = root / name
        if path.exists():
            with locked(path):
                read(path)
    if os.getenv('CAREER_CONFIG_ENV_ONLY') != '1':
        provider_settings(root)


def copy_references(source, stage, destination):
    if not NATIVE:
        return
    for name in PATHS:
        ref = (stage / name).with_suffix('.ref')
        if ref.exists():
            with locked(source / name):
                value = read(source / name)
                if value is None:
                    raise CredentialError('Credential missing during profile migration.')
                ref.unlink()
                write(stage / name, value, destination=destination / name)
