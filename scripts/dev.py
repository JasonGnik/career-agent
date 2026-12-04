"""Start local API, one worker and frontend; Ctrl-C stops all owned processes."""
import argparse
import os
import signal
import subprocess
import time
from pathlib import Path

root = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--live-submit', action='store_true', help='Enable live submission after Yes.')
parser.add_argument('--web-port', type=int, default=3000)
parser.add_argument('--api-port', type=int, default=8000)
args = parser.parse_args()
if not all(1 <= port <= 65535 for port in (args.web_port, args.api_port)) or args.web_port == args.api_port:
    parser.error('Choose two distinct ports between 1 and 65535.')
web_origin = f'http://127.0.0.1:{args.web_port}'
api_origin = f'http://127.0.0.1:{args.api_port}'
backend_env = os.environ.copy()
backend_env.update(CAREER_WEB_PORT=str(args.web_port), CAREER_API_PORT=str(args.api_port))
web_env = {**os.environ, 'CAREER_API_ORIGIN': api_origin}
if args.live_submit:
    backend_env['CAREER_ALLOW_SUBMIT'] = '1'
children = []
try:
    for command, cwd, env in [
        (["uv", "run", "uvicorn", "career_agent.api:app", "--host", "127.0.0.1", "--port", str(args.api_port)], root / "backend", backend_env),
        (["uv", "run", "python", "-m", "career_agent.worker"], root / "backend", backend_env),
        (["npm", "exec", "--", "next", "dev", "--hostname", "127.0.0.1", "--port", str(args.web_port)], root / "web", web_env),
    ]:
        children.append(subprocess.Popen(command, cwd=cwd, env=env, start_new_session=True))
    print(f"Career Agent: {web_origin}", flush=True)
    print(f"Finder: {web_origin}/finder · API: {api_origin}/docs", flush=True)
    print("Live Finder setup in backend/.env: CAREER_ALLOW_LIVE=1, CAREER_RUN_CAP_USD=1, "
          "an agreed CAREER_TOTAL_CAP_USD, ANTHROPIC_API_KEY, TAVILY_API_KEY and model token rates. "
          "See docs/finder-v1.md.", flush=True)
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
