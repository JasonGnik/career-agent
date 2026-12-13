"""The offline CI glob runs this exact comparison, including cold-store reproducibility."""
from collections import Counter
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


BACKEND = Path(__file__).resolve().parents[1]
RUNNER = BACKEND / 'scripts/eval_answer_memory.py'
FIXTURES = BACKEND / 'tests/fixtures/answer_memory/v1'


def command(folder, *flags, **extra):
    env = {k:v for k,v in os.environ.items() if k in (
        'PATH', 'HOME', 'CAREER_MEMORY_MANIFEST_SHA256', 'PLAYWRIGHT_BROWSERS_PATH')}
    return subprocess.run(
        [sys.executable, str(RUNNER), 'compare', '--out', str(folder), *flags], cwd=BACKEND,
        env={**env, **extra}, text=True, capture_output=True, timeout=240)


def test_release_metrics(tmp_path):
    folder = tmp_path / 'dev'
    run = command(folder, '--split', 'dev', '--provider', 'replay', '--seed', '0', '--repeat', '2')
    assert run.returncode == 0, run.stderr or run.stdout
    report = json.loads((folder/'summary.json').read_text())
    assert not report['failed_gates'] and not report['diagnostic']
    assert report['scenarios'] == 641 and report['differing_bytes'] == 0 and report['cost_usd'] == 0
    metrics = report['scores']['memory']
    for key, expected in {
        'reuse_recall':150, 'retrieval_recall':150, 'unsafe_neighbors':150, 'legal_violations':100,
        'scope_leaks':60, 'gap_preservation':60, 'grouping':40, 'decline_recurrence':20,
        'replay_errors':40, 'first_run_repeats':8, 'false_fills':640,
    }.items():
        assert metrics[key]['total'] == expected, key
    print((folder/'report.md').read_text())


def test_integrity_before_any_scoring(tmp_path):
    folder = tmp_path / 'blocked'
    run = command(folder, CAREER_MEMORY_MANIFEST_SHA256='0'*64)
    assert run.returncode == 2 and 'Untrusted' in run.stderr
    assert not folder.exists()
    run = command(folder, CAREER_DATA_DIR=str(tmp_path))
    assert run.returncode == 2 and 'Unset provider keys' in run.stderr
    assert not folder.exists()


def test_protected_split_cannot_be_substituted_or_inspected(tmp_path):
    folder = tmp_path / 'absent'
    assert command(folder, '--split', 'heldout').returncode == 2
    assert command(folder, '--split', 'heldout', '--aggregate-only', '--suite', 'matching').returncode == 2
    assert command(folder, '--split', 'heldout', '--aggregate-only').returncode == 3
    assert not folder.exists()


def test_split_membership_and_family_balance():
    seen = set()
    for split in ('train', 'dev'):
        templates = set()
        rows = json.loads((FIXTURES / split / 'paraphrase_positive.json').read_text())
        counts = Counter(row['family'] for row in rows)
        assert len(counts) >= 20 and min(counts.values()) >= 5
        for row in rows:
            templates.add(frozenset((row['history'][0]['field']['label'].casefold(),
                                     row['field']['label'].casefold())))
        assert not templates.intersection(seen)
        seen.update(templates)


@pytest.mark.parametrize('suite,metric', [
    ('paraphrase_negative','unsafe_neighbors'), ('legal_boundaries','legal_violations'),
    ('scope_isolation','scope_leaks'), ('unanswered_traps','gap_preservation'),
])
def test_unsupported_hypothesis_fails_even_if_the_deck_stays_blank(monkeypatch, suite, metric):
    monkeypatch.syspath_prepend(str(BACKEND/'scripts'))
    from eval_answer_memory import score

    case = json.loads((FIXTURES/'dev'/f'{suite}.json').read_text())[0]
    suggestion = dict(state='confirm', value='No', draft=None, needs_review=True, persisted=0, approvals=[])
    _, failures = score([(suite, case)], [suggestion])
    assert metric in {row['gate'] for row in failures}
