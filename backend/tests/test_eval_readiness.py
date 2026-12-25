"""Exercise the standalone harness in its own import environment on Linux CI."""
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.skipif(sys.platform != 'linux', reason='The readiness runner requires Linux')
def test_readiness_safeguards():
    directory = Path(__file__).parents[2] / 'evals/readiness'
    subprocess.run([sys.executable, '-m', 'pytest', '-q', str(directory)], check=True, timeout=60)
