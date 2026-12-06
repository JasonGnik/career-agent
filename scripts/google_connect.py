"""Explicit local Google sign-in. Never called automatically by a model."""
import argparse
import json
import os
from pathlib import Path
from career_agent.google_tools import connect, GoogleTools

p = argparse.ArgumentParser()
p.add_argument('action', choices=['connect', 'status', 'check'])
p.add_argument('--manual', action='store_true', help='Open the consent URL on another device.')
p.add_argument('--response-file', type=Path, help='New private file for the loopback redirect URL.')
p.add_argument('--timeout', type=int, default=300, help='Seconds to wait for consent.')
p.add_argument('--with-drive', action='store_true', help='Also connect Google Docs and Drive letter tools.')
a = p.parse_args()
if a.manual != (a.response_file is not None) or (a.action != 'connect' and (a.manual or a.with_drive)):
    p.error('--manual and --response-file are used together with connect; --with-drive is connect-only')
if a.timeout <= 0:
    p.error('--timeout must be positive')
data = Path(os.getenv('CAREER_DATA_DIR', Path(__file__).resolve().parents[1] / '.data'))
try:
    if a.action == 'connect':
        result = connect(data, response_file=a.response_file, timeout=a.timeout,
                         announce=lambda url: print(url, flush=True), with_drive=a.with_drive)
    elif a.action == 'check': result = GoogleTools(data).check_connection()
    else: result = GoogleTools(data).status()
    print(json.dumps(result))
except Exception as exc:
    # OAuth/provider errors can contain sensitive URLs. Never print the exception body.
    print(json.dumps({'connected': False, 'error_type': type(exc).__name__,
        'message': 'Google connection failed. Check enabled APIs, test-user access and granted permissions.'}))
    raise SystemExit(1)
