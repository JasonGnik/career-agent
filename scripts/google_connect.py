"""Explicit local Google sign-in. Never called automatically by a model."""
import argparse
import json
from pathlib import Path
from career_agent.google_tools import connect, GoogleTools

p = argparse.ArgumentParser()
p.add_argument('action', choices=['connect', 'status', 'check'])
a = p.parse_args()
data = Path(__file__).resolve().parents[1] / '.data'
try:
    if a.action == 'connect': result = connect(data)
    elif a.action == 'check': result = GoogleTools(data).check_connection()
    else: result = GoogleTools(data).status()
    print(json.dumps(result))
except Exception as exc:
    # OAuth/provider errors can contain sensitive URLs. Never print the exception body.
    print(json.dumps({'connected': False, 'error_type': type(exc).__name__,
        'message': 'Google connection failed. Check enabled APIs, test-user access and granted permissions.'}))
    raise SystemExit(1)
