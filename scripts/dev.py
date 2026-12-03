"""Start local API, one worker and frontend; Ctrl-C stops all owned processes."""
import argparse
import os
import signal
import subprocess
import time
from pathlib import Path

root = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--live-submit', action='store_true', help='Prepare signed-in Workday drafts (including candidate account creation) and submit approved applications on Yes.')
args = parser.parse_args()
backend_env = os.environ.copy()
if args.live_submit:
    backend_env['CAREER_ALLOW_SUBMIT'] = '1'
children = []
try:
    for command, cwd in [
        (["uv", "run", "uvicorn", "career_agent.api:app", "--host", "127.0.0.1", "--port", "8000"], root / "backend"),
        (["uv", "run", "python", "-m", "career_agent.worker"], root / "backend"),
        (["npm", "run", "dev"], root / "web"),
    ]:
        children.append(subprocess.Popen(command, cwd=cwd, env=backend_env if cwd == root / "backend" else None, start_new_session=True))
    print("Career Agent: http://127.0.0.1:3000", flush=True)
    print("Finder: http://127.0.0.1:3000/finder · API: http://127.0.0.1:8000/docs", flush=True)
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
