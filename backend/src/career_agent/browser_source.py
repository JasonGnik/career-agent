"""Lock and verify the dedicated local Chromium worker for employer forms."""
from contextlib import contextmanager
from .file_io import lock_exclusive
import json
import os
from pathlib import Path
import re
import subprocess

ENDPOINT = 'http://127.0.0.1:9223'


class BrowserStop(RuntimeError):
    def __init__(self, message, reason='browser_blocked'):
        super().__init__(message)
        self.reason = reason


@contextmanager
def _locked(store):
    root = store.app_path.parent / 'browser'
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (root / 'actions.lock').open('a', encoding='utf-8') as lock:
        try:
            lock_exclusive(lock, blocking=False)
        except BlockingIOError:
            raise BrowserStop('Browser worker is busy; no parallel browser action started', 'browser_busy') from None
        yield root


def _process_args(pid):
    if os.name == 'nt':
        raise BrowserStop('Windows cannot verify the dedicated browser. Use Application review.', 'browser_not_ready')
    os.kill(pid, 0)
    return subprocess.run(['ps', '-p', str(pid), '-o', 'command='], capture_output=True, text=True, check=True).stdout


def _connection(root):
    path = root / 'connection.json'
    if not path.is_file():
        raise BrowserStop('Start the employer form browser with python3 scripts/browser_session.py', 'browser_not_ready')
    try:
        connection = json.loads(path.read_text(encoding='utf-8'))
        profile = (root / 'profile').resolve()
        if (connection.get('mode') != 'headless' or connection.get('endpoint') != ENDPOINT or connection.get('purpose') != 'career-agent-only'
                or Path(connection.get('profile', '')).resolve() != profile
                or type(connection.get('pid')) is not int or connection['pid'] <= 0):
            raise ValueError('Unexpected connection metadata')
        command = _process_args(connection['pid'])
        if not re.search(r'(?:^|\s)--user-data-dir=' + re.escape(str(profile)) + r'(?:\s|$)', command) or not re.search(r'(?:^|\s)--remote-debugging-port=9223(?:\s|$)', command):
            raise ValueError('Connection does not belong to the dedicated profile')
        return connection
    except (ValueError, OSError, subprocess.SubprocessError):
        raise BrowserStop('Dedicated browser connection is invalid or stale; reopen it manually', 'browser_not_ready') from None
