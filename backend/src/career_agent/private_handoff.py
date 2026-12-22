"""One-shot local files carrying verification secrets."""
from .file_io import lock_exclusive, private_fd
import json
import os
from contextlib import contextmanager


def consume(path):
    with os.fdopen(private_fd(path), 'rb') as source:
        if os.name != 'nt':
            path.unlink()
        content = source.read(8193)
    if os.name == 'nt':
        path.unlink()
    if len(content) > 8192:
        raise ValueError('Handoff file is too large.')
    return content.decode().strip()


@contextmanager
def waiting_file(path, marker, metadata):
    if path is None or path == marker:
        yield None
        return
    try:
        fd = private_fd(marker.with_suffix(marker.suffix + '.lock'), os.O_WRONLY | os.O_CREAT)
    except OSError:
        yield None
        return
    with os.fdopen(fd, 'w', encoding='utf-8') as lock:
        try:
            lock_exclusive(lock, blocking=False)
            path.unlink(missing_ok=True)
            marker.unlink(missing_ok=True)
            with os.fdopen(os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w', encoding='utf-8') as out:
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
