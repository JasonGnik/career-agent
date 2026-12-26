"""Copy a password-verified script install into a new desktop workspace."""
import os
import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from .accounts import account_path, verify
from .credentials import copy_references
from .portable import DATABASES, inventory
from .submission_mode import APPROVAL_MARKER


def legacy_accounts(root):
    if not root.is_dir() or root.is_symlink() or root.is_junction():
        return []
    names = []
    for path in root.iterdir():
        try:
            account_path(root, path.name)
        except ValueError:
            continue
        if (path / 'credential').is_file() and (path / 'data/application.db').is_file():
            names.append(path.name)
    return sorted(names)


def migrate(root, name, password, data):
    if name not in legacy_accounts(root) or data.exists():
        raise ValueError('Select a local account and an empty desktop profile.')
    directory = account_path(root, name)
    verify(directory, password, False)
    source = directory / 'data'
    data.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=data.parent) as tmp:
        stage = Path(tmp) / 'data'
        stage.mkdir(mode=0o700)
        for folder, directories, files in os.walk(source):
            path = Path(folder)
            directories[:] = [d for d in directories if not (path / d).is_symlink() and not (path / d).is_junction()]
            target = stage / path.relative_to(source)
            target.mkdir(mode=0o700, exist_ok=True)
            for filename in files:
                file = path / filename
                if file.is_symlink() or not file.is_file() or filename.endswith('.lock') or filename == APPROVAL_MARKER:
                    continue
                if path == source and any(filename.startswith(db + '-') for db in DATABASES):
                    continue
                dest = target / filename
                if path == source and filename in DATABASES:
                    with closing(sqlite3.connect(file.as_uri() + '?mode=ro', uri=True)) as old, closing(sqlite3.connect(dest)) as new:
                        old.backup(new)
                else:
                    shutil.copyfile(file, dest)
                dest.chmod(0o600)
        inventory(stage, data)
        copy_references(source, stage, data)
        stage.rename(data)
