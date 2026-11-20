"""Run Career Agent's isolated browser headlessly; use --login for visible manual sign-in.

No credentials are copied from the user's everyday Chrome profile. The local CDP
endpoint is for the project's single browser worker, never other coding agents.
Ctrl-C closes only this script's owned Chrome process group.
"""
import argparse
import fcntl
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
PROFILE = ROOT / '.data' / 'browser' / 'profile'
PORT = 9223
def chromium_binary():
    # Resolve the version pinned by this project's Playwright dependency.
    result = subprocess.run([
        str(ROOT / 'backend' / '.venv' / 'bin' / 'python'), '-c',
        'from playwright.sync_api import sync_playwright; '
        'p=sync_playwright().start(); print(p.chromium.executable_path); p.stop()',
    ], capture_output=True, text=True, check=True)
    return Path(result.stdout.strip())


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--login',action='store_true',help='Open a visible window only for manual sign-in')
    args=parser.parse_args()
    PROFILE.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (PROFILE.parent / 'session.lock').open('w') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit('Career Agent browser is already running.')
        with socket.socket() as probe:
            if probe.connect_ex(('127.0.0.1', PORT)) == 0:
                raise SystemExit('Port 9223 is occupied; refusing to attach to an unknown browser.')
        chrome = chromium_binary()
        if not chrome.is_file():
            raise SystemExit('Install the dedicated browser: cd backend && uv run playwright install chromium')
        log_path = PROFILE.parent / 'chrome.log'
        with log_path.open('ab') as log:
            process = subprocess.Popen([
                str(chrome), f'--user-data-dir={PROFILE}',
                '--remote-debugging-address=127.0.0.1', f'--remote-debugging-port={PORT}',
                '--no-first-run', '--no-default-browser-check',
                *(['--new-window'] if args.login else ['--headless=new','--window-size=1440,1000']),
                'https://www.linkedin.com/login' if args.login else 'about:blank',
            ], stdout=log, stderr=log, start_new_session=True)
        connection = PROFILE.parent / 'connection.json'
        try:
            for _ in range(50):
                if process.poll() is not None:
                    raise SystemExit('Dedicated Chrome exited before it became ready.')
                try:
                    with urllib.request.urlopen(f'http://127.0.0.1:{PORT}/json/version', timeout=1) as r:
                        version = json.load(r)
                    if version.get('webSocketDebuggerUrl'):
                        break
                except (OSError, ValueError):
                    time.sleep(.2)
            else:
                raise SystemExit('Dedicated browser did not become ready.')
            connection.write_text(json.dumps({'endpoint': f'http://127.0.0.1:{PORT}',
                'profile': str(PROFILE), 'pid': process.pid, 'purpose': 'career-agent-only','mode':'login' if args.login else 'headless'}, indent=2))
            connection.chmod(0o600)
            print('Career Agent browser ready: '+('visible manual login' if args.login else 'headless background worker (no window)'),flush=True)
            while process.poll() is None:
                time.sleep(.5)
        except KeyboardInterrupt:
            pass
        finally:
            connection.unlink(missing_ok=True)
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)


if __name__ == '__main__':
    main()
