"""One-shot local files carrying verification secrets."""
import fcntl
import json
import os
from contextlib import contextmanager
from stat import S_ISREG


def consume(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as source:
        if not S_ISREG(os.fstat(source.fileno()).st_mode):
            raise ValueError('Expected a regular handoff file.')
        path.unlink()
        os.fchmod(source.fileno(), 0o600)
        content = source.read(8193)
    if len(content) > 8192:
        raise ValueError('Handoff file is too large.')
    return content.decode().strip()


@contextmanager
def waiting_file(path, marker, metadata):
    if path is None or path == marker:
        yield None
        return
    try:
        fd = os.open(marker.with_suffix(marker.suffix + '.lock'),
                     os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    except OSError:
        yield None
        return
    with os.fdopen(fd, 'w') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            path.unlink(missing_ok=True)
            marker.unlink(missing_ok=True)
            with os.fdopen(os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as out:
                json.dump(metadata, out)
        except OSError:
            yield None
            return

        def read(validate):
            try:
                return validate(consume(path))
            except (OSError, ValueError):
                return None

        try:
            yield read
        finally:
            marker.unlink(missing_ok=True)
