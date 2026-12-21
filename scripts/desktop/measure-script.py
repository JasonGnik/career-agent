"""Run against the pre-desktop checkout with an isolated scripts/setup-mac.sh install."""
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time

from playwright.sync_api import sync_playwright


def size(root):
    return sum(p.stat().st_size for p in Path(root).rglob('*') if not p.is_symlink() and p.is_file())


def measure(playwright):
    env = dict(os.environ, CAREER_ACCOUNTS_DIR=tempfile.mkdtemp(), NEXT_TELEMETRY_DISABLED='1')
    start = time.monotonic()
    server = subprocess.Popen(['backend/.venv/bin/python', 'scripts/dev.py', '--accounts',
                               '--web-port', '3497', '--api-port', '8497'], env=env)
    try:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page()
        for _ in range(180):
            try:
                page.goto('http://127.0.0.1:3497/')
                break
            except Exception:
                time.sleep(.1)
        page.wait_for_selector('.account-form button.primary-button:enabled')
        assert page.locator('h1').inner_text() == 'Sign in'
        elapsed = time.monotonic() - start
        time.sleep(4)
        snapshot = subprocess.check_output(['ps', '-A', '-o', 'pid=,ppid=,rss='], text=True)
        rows = [list(map(int, line.split())) for line in snapshot.splitlines()]
        roots = {os.getpid()}
        while True:
            children = {pid for pid, parent, _ in rows if parent in roots}
            if children <= roots:
                break
            roots.update(children)
        rss = sum(kb for pid, parent, kb in rows if pid in roots and
                  pid != os.getpid() and (pid == server.pid or parent != os.getpid()))
        print('baseline ready ms', round(elapsed * 1000), 'idleTreeKiB', rss, 'tree nodes', len(roots), flush=True)
    finally:
        server.send_signal(signal.SIGINT)
        server.wait(20)
        browser.close()


with sync_playwright() as pw:
    for _ in range(5):
        measure(pw)
print('baseline dependencies bytes', size('backend/.venv') + size('web/node_modules'))
print('baseline browser bytes', size(os.environ['PLAYWRIGHT_BROWSERS_PATH']))
print('baseline generated web cache bytes', size('web/.next'))
