"""Run from the harness checkout, importing the target checkout's installed backend."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import tempfile
import time

here = Path(__file__).resolve().parent


def copy_inputs(dest):
    shutil.copytree(data / 'uploads', dest / 'uploads')
    shutil.copyfile(data / 'application.db', dest / 'application.db')


def run(row):
    case = root / row['id']
    case.mkdir(exist_ok=True)
    if (case / 'complete').exists():
        return
    attempt = Path(tempfile.mkdtemp(dir=case))
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix='readiness-') as tmp, (attempt / 'process.log').open('w') as output:
        copy_inputs(Path(tmp))
        process = subprocess.Popen([python, here / 'attempt.py', json.dumps(row)], cwd=attempt,
                                   env={**env,'CAREER_DATA_DIR':tmp}, start_new_session=True, stdout=output, stderr=output)
        try:
            process.wait(timeout=args.timeout)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
            (attempt / 'outcome.json').write_text('{"reason":"timeout"}')
    if not (attempt / 'outcome.json').exists():
        (attempt / 'outcome.json').write_text('{"reason":"worker crashed"}')
    (attempt / 'duration').write_text(str(round(time.monotonic() - started, 2)))
    (case / 'complete').symlink_to(attempt.name)
    print(row['id'], process.returncode, flush=True)


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument('checkout', type=Path)
    parser.add_argument('data', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--accounts', type=Path)
    parser.add_argument('--candidate-accounts', action='store_true',
                        help='Allow guarded account sign-in, registration and draft navigation for named jobs')
    parser.add_argument('--budget', type=Path, required=True)
    parser.add_argument('--only', nargs='+')
    parser.add_argument('--jobs', type=int, default=4)
    parser.add_argument('--timeout', type=int, default=90)
    args = parser.parse_args()
    if not re.fullmatch(r':[1-9][0-9]{1,3}', os.environ.get('DISPLAY', '')):
        parser.error('Run under xvfb-run -a with a private window manager')
    if 'CAREER_ALLOW_SUBMIT' in os.environ:
        parser.error('Unset CAREER_ALLOW_SUBMIT')
    target, data, root = (p.resolve() for p in (args.checkout, args.data, args.output))
    if any(root.is_relative_to(repo) for repo in (target, here.parents[1])):
        parser.error('Keep evidence outside both checkouts')
    if root == data or root.is_relative_to(data) or data.is_relative_to(root):
        parser.error('Use a dedicated output directory apart from the private data')
    if args.jobs < 1 or args.timeout < 1:
        parser.error('Use positive time and worker limits')
    if root.exists() and any(root.iterdir()) and not (root / 'manifest.json').is_file():
        parser.error('Choose a fresh output directory')
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock = (root / '.lock').open('a')
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    root.chmod(0o700)
    budget = args.budget.resolve()
    if any(budget.is_relative_to(repo) for repo in (target, here.parents[1])):
        parser.error('Use a private budget directory')
    budget.mkdir(parents=True, exist_ok=True, mode=0o700)
    python = target / 'backend/.venv/bin/python'
    env = dict(PATH=os.environ['PATH'], HOME=os.environ['HOME'], CAREER_CONFIG_ENV_ONLY='1',
               CAREER_BROWSER_PROFILE='0', CAREER_DESKTOP='1', CAREER_BROWSER_HEADED='1',
               DISPLAY=os.environ['DISPLAY'], XAUTHORITY=os.environ['XAUTHORITY'],
               READINESS_PROVIDER=str(data / 'provider.json'), READINESS_BUDGET=str(budget),
               PYTHONPATH=str(target / 'backend/src'))
    if args.candidate_accounts:
        if (not args.only or not args.accounts or not (args.accounts / 'ledger.jsonl').is_file()
                or any(args.accounts.resolve().is_relative_to(repo) for repo in (target, here.parents[1]))):
            parser.error('Choose --only and a private --accounts vault with a ledger')
        env.update(CAREER_CANDIDATE_DRAFT_ONLY='1', READINESS_MAIL=str(data))
    if args.accounts:
        env['READINESS_ACCOUNTS'] = str(args.accounts.resolve())
    rows = list(csv.DictReader((here / 'postings.csv').open()))
    if (not rows or len({r['id'] for r in rows}) != len(rows)
            or any(not re.fullmatch('[a-z0-9]+', r['id']) for r in rows)):
        parser.error('Unsafe or duplicate case IDs')
    if args.only:
        if set(args.only) - {r[k] for r in rows for k in ('id','ats','domain')}:
            parser.error('Unknown id, ats or domain')
        rows = [r for r in rows if set(args.only).intersection(r[k] for k in ('id','ats','domain'))]
    revision = subprocess.check_output(['git', '-C', target, 'rev-parse', 'HEAD'], text=True).strip()
    digest = hashlib.sha256((data / 'application.db').read_bytes()).hexdigest()
    patch = subprocess.check_output(['git', '-C', target, 'diff', 'HEAD', '--', 'backend/src'])
    harness = {name: hashlib.sha256((here / name).read_bytes()).hexdigest()
               for name in ('attempt.py', 'guard.py', 'dom.js', 'run.py', 'pipeline.py', 'budget.py')}
    if args.candidate_accounts:
        if any(row['ats'] not in ('taleo', 'oracle', 'icims', 'successfactors') for row in rows):
            parser.error('Use --candidate-accounts only for supported candidate portals')
        for source in [here / 'candidate.py', *here.glob('gate_*.py')]:
            harness[source.name] = hashlib.sha256(source.read_bytes()).hexdigest()
    metadata = json.dumps(dict(revision=revision, database=digest, accounts=bool(args.accounts), rows=rows, timeout=args.timeout,
                               backend_diff=hashlib.sha256(patch).hexdigest(), harness=harness), indent=2)
    manifest = root / 'manifest.json'
    if manifest.exists() and manifest.read_text() != metadata:
        parser.error('Inputs changed. Use a fresh output directory.')
    if not manifest.exists():
        manifest.write_text(metadata)
    with tempfile.TemporaryDirectory() as tmp:
        copy_inputs(Path(tmp))
        subprocess.run([python, '-c', """
import json, sys
from pathlib import Path
from career_agent.apply_deck import Store, load_profile, profile_facts
store = Store(Path(sys.argv[1]))
with store.db() as db:
    [(scope,)] = db.execute("SELECT DISTINCT scope FROM records WHERE kind='apply_card'").fetchall()
profile, files, _ = load_profile(store, scope)
assert profile['email'] and Path(files['resume']).is_file()
Path('profile.json').write_text(json.dumps(profile, default=str))
Path('facts.json').write_text(json.dumps(profile_facts(store, scope), default=str))
Path('resume.pdf').write_bytes(Path(files['resume']).read_bytes())
""", tmp], env={**env,'CAREER_DATA_DIR':tmp}, cwd=root, check=True, timeout=45)
    if args.candidate_accounts:
        env['READINESS_EMAIL'] = json.loads((root / 'profile.json').read_text())['email']
    with ThreadPoolExecutor(args.jobs) as pool:
        list(pool.map(run, rows))
