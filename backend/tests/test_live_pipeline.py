"""Explicit operator opt-in only. The live process enforces its own independent enablement gate."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.live
def test_live_pipeline(tmp_path):
    inputs = os.getenv('CAREER_LIVE_INPUTS')
    if os.getenv('CAREER_LIVE_TESTS') != '1' or not inputs or not Path(inputs).is_dir():
        pytest.skip('Set CAREER_LIVE_TESTS=1 and CAREER_LIVE_INPUTS to opt in')
    out = tmp_path / 'live-report'
    backend = Path(__file__).resolve().parents[1]
    subprocess.run([sys.executable, 'scripts/live_test.py', '--inputs', str(Path(inputs).resolve()),
                    '--out', str(out), '--cap-usd', '1', '--max-postings', '1'], cwd=backend, check=True)
    assert (out / 'report.md').is_file()
    costs = json.loads((out / 'costs.json').read_text())
    assert costs['total']['usd'] <= costs['committed_usd'] <= costs['cap_usd'] <= 1
    if costs['stages']['finder']['usd'] == 0:
        state = json.loads((out / 'run.json').read_text())
        assert state['stages']['finder'] == 'budget stop'
        forecast = state['forecasts'][-1]
        assert forecast['projected_usd'] > forecast['remaining_usd']
