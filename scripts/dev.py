"""Start local API, one worker and frontend; Ctrl-C stops all owned processes."""
import argparse
import getpass
import os
import re
import secrets
import signal
import sys
import subprocess
import time
from pathlib import Path

root = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--live-submit', action='store_true', help='Enable live submission after Yes.')
parser.add_argument('--accounts', action='store_true')
parser.add_argument('--web-port', type=int, default=3000)
parser.add_argument('--api-port', type=int, default=8000)
args = parser.parse_args()
if not all(1 <= port <= 65535 for port in (args.web_port, args.api_port)) or args.web_port == args.api_port:
    parser.error('Choose two distinct ports between 1 and 65535.')
web_origin = f'http://127.0.0.1:{args.web_port}'
api_origin = f'http://127.0.0.1:{args.api_port}'
key = os.environ.pop('CAREER_LOCAL_KEY', '')
bootstrap = os.environ.pop('CAREER_LOCAL_BOOTSTRAP', '')
backend_env = os.environ.copy()
backend_env.update(CAREER_WEB_PORT=str(args.web_port), CAREER_API_PORT=str(args.api_port))
web_env = {**os.environ, 'CAREER_API_ORIGIN': api_origin}
if args.live_submit:
    backend_env['CAREER_ALLOW_SUBMIT'] = '1'
api = ["uv", "run", "uvicorn", "--host", "127.0.0.1", "--port", str(args.api_port)]
if args.accounts:
    if args.live_submit or not os.environ.get('CAREER_ACCOUNTS_DIR'):
        parser.error('Account mode requires CAREER_ACCOUNTS_DIR and disabled submissions.')
    web_env['NEXT_PUBLIC_CAREER_ACCOUNTS'] = '1'
    commands = [(api + ["--factory", "career_agent.accounts:serve"], root / "backend", backend_env)]
else:
    if not key and not bootstrap:
        if not sys.stdin.isatty():
            parser.error('Use an interactive terminal or supply CAREER_LOCAL_KEY for automation.')
        bootstrap = getpass.getpass('Choose a one-time passphrase for this browser session (12+ ASCII characters): ')
    if bootstrap and (len(bootstrap) < 12 or not bootstrap.isascii() or not bootstrap.isprintable() or bootstrap.strip() != bootstrap):
        parser.error('Use 12 or more printable ASCII characters without leading or trailing spaces.')
    if key and not re.fullmatch(r'[a-f0-9]{64}', key):
        parser.error('Generate CAREER_LOCAL_KEY as 32 random bytes in lowercase hex.')
    if bootstrap:
        web_env['NEXT_PUBLIC_CAREER_LOCAL'] = '1'
    api_env = dict(backend_env, CAREER_LOCAL_KEY=key or secrets.token_hex(32), CAREER_LOCAL_BOOTSTRAP=bootstrap)
    commands = [
        (api + ["career_agent.api:app"], root / "backend", api_env),
        (["uv", "run", "python", "-m", "career_agent.worker"], root / "backend", backend_env),
    ]
commands.append((["npm", "exec", "--", "next", "dev", "--hostname", "127.0.0.1", "--port", str(args.web_port)],
                 root / "web", web_env))
children = []
signal.signal(signal.SIGINT, signal.default_int_handler)
try:
    for command, cwd, env in commands:
        children.append(subprocess.Popen(command, cwd=cwd, env=env, start_new_session=True))
    print(f"Career Agent: {web_origin}", flush=True)
    print(f"Finder: {web_origin}/finder", flush=True)
    print(f"Connect Codex CLI or Anthropic at {web_origin}/settings", flush=True)
    while all(child.poll() is None for child in children):
        time.sleep(0.5)
except KeyboardInterrupt:
    pass
finally:
    for child in children:
        if child.poll() is None:
            os.killpg(child.pid, signal.SIGTERM)
    for child in children:
        try:
            child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(child.pid, signal.SIGKILL)
