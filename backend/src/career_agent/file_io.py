"""Atomic writes, private files and cross-process locks."""
import json
import os
from pathlib import Path
from stat import S_ISREG
from tempfile import NamedTemporaryFile


def atomic_write(path, content):
    with NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as staged:
        temp = Path(staged.name)
        try:
            staged.write(content)
            staged.close()
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def write_json(path, data):
    atomic_write(path, json.dumps(data, indent=2, ensure_ascii=False) + '\n')


def lock_exclusive(file, *, blocking=True):
    """Held until the file closes, including after process termination."""
    if os.name != 'nt':
        import fcntl
        fcntl.flock(file, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        return

    import msvcrt
    import time
    file.seek(0)
    while True:
        try:
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            return
        except PermissionError as error:
            if not blocking:
                raise BlockingIOError from error
            time.sleep(0.05)


def private_fd(path, flags=os.O_RDONLY):
    path = Path(path)
    if os.name == 'nt':
        if path.is_symlink() or path.is_junction():
            raise OSError('Invalid private file.')
        flags |= os.O_BINARY
    else:
        flags |= os.O_NOFOLLOW | os.O_NONBLOCK
    fd = os.open(path, flags, 0o600)
    try:
        if not S_ISREG(os.fstat(fd).st_mode):
            raise OSError('Expected a regular file.')
        if os.name != 'nt':
            os.fchmod(fd, 0o600)
        return fd
    except OSError:
        os.close(fd)
        raise
