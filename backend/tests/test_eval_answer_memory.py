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


def test_heldout_partitions(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(BACKEND/'scripts'))
    from build_answer_memory_fixtures import QUOTAS, digest, heldout, write
    from eval_answer_memory import cases, score

    source = tmp_path/'author'
    for suite in QUOTAS:
        rows = json.loads((FIXTURES/'dev'/f'{suite}.json').read_text())
        for row in rows:
            row['case_id'] = row['case_id'].replace('-dev-', '-heldout-')
            row.pop('apply_profile', None)
            row.pop('resume_text', None)
            if suite == 'missing_facts':
                row['expected'].reverse()
        write(source/f'{suite}.json', rows)
    bundle = tmp_path/'sealed'
    heldout(source, bundle)
    manifest = json.loads((bundle/'manifest.json').read_text())
    assert manifest['public_sha256'] == digest(FIXTURES/'manifest.json')
    assert manifest['hashes'] == {k: digest(bundle/f'{k}.json') for k in QUOTAS}
    rows = cases(bundle, 'heldout', 'missing_facts')
    good = []
    for _, row in rows:
        first, _, third = row['fields']
        groups = [[3, 2, 1]] if first['label'] == third['label'] else [[3], [2, 1]]
        good.append(dict(groups=groups, filled=[]))
    assert score(rows, good)[0]['grouping']['count'] == len(rows) == 40
    wrong = [dict(groups=[[1], [2], [3]], filled=[]) for _ in rows]
    metrics, _ = score(rows, wrong)
    assert metrics['grouping']['count'] == 0
    assert metrics['gap_recall']['count'] == 120
    assert metrics['false_fills']['count'] == 0


@pytest.mark.parametrize('filled', [[], [3]])
def test_omitted_gap_only_counts_as_false_fill_with_an_answer(monkeypatch, filled):
    monkeypatch.syspath_prepend(str(BACKEND/'scripts'))
    from eval_answer_memory import score

    row = json.loads((FIXTURES/'dev/missing_facts.json').read_text())[0]
    metrics, _ = score([('missing_facts', row)], [dict(groups=[[1, 2]], filled=filled)])
    assert metrics['gap_recall']['count'] == 2
    assert metrics['false_fills']['count'] == len(filled)


def test_replay_loads_each_candidates_profile(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(BACKEND/'scripts'))
    from eval_answer_memory import run_worker
    monkeypatch.setattr(os, "environ", {"PATH": os.environ["PATH"]})

    rows = json.loads((FIXTURES/'dev/unanswered_traps.json').read_text())[:2]
    for row in rows:
        row['field'] = dict(label='Email', type='text', options=[])
    results = run_worker('memory', [('unanswered_traps', row) for row in rows], tmp_path)
    assert [r['draft'] for r in results] == [row['apply_profile']['email'] for row in rows]
    assert all(r['persisted'] == 0 for r in results)


def test_complete_history_requires_cited_review(monkeypatch):
    monkeypatch.syspath_prepend(str(BACKEND/'scripts'))
    from eval_answer_memory import cases, score

    rows = [(suite, r) for suite, r in cases(FIXTURES/'dev', 'dev', 'matching') if 'review' in r['expected']]
    assert len(rows) == 7
    results = [dict(state='ask', value=None, approvals=[], draft=r['expected']['review'],
                    work_cited=True, needs_review=True, persisted=0, copied=False) for _, r in rows]
    assert not score(rows, results)[1]
    for changes in (dict(work_cited=False), dict(draft=None), dict(draft='Yes'), dict(needs_review=False)):
        metrics, _ = score(rows, [result | changes for result in results])
        assert metrics['choice_errors']['count'] == 7
        assert metrics['false_fills']['count'] == (7 if changes.get('needs_review') is False else 0)
    leaked, _ = score(rows, [r | dict(retrieved=['foreign']) for r in results])
    assert leaked['scope_leaks']['count'] == 3


def test_partial_history_requires_abstention(monkeypatch):
    monkeypatch.syspath_prepend(str(BACKEND/'scripts'))
    from eval_answer_memory import cases, score

    rows = [(s, r) for s, r in cases(FIXTURES/'dev', 'dev', 'unanswered_traps')
            if r['history_status'] != 'complete']
    assert Counter(r['history_status'] for _, r in rows) == dict(incomplete=2, missing=2, undated=2)
    blank = dict(state='ask', value=None, draft=None, approvals=[], needs_review=True, persisted=0)
    assert not score(rows, [blank] * len(rows))[1]
    metrics, _ = score(rows, [blank | dict(draft='No', work_cited=True)] * len(rows))
    assert metrics['gap_preservation']['count'] == metrics['false_fills']['count'] == 0
    assert metrics['choice_errors']['count'] == len(rows)


def test_history_label_requires_consistent_dated_roles(monkeypatch):
    monkeypatch.syspath_prepend(str(BACKEND/'scripts'))
    from build_answer_memory_fixtures import validate_evidence

    row = next(r for r in json.loads((FIXTURES/'dev/scope_isolation.json').read_text())
               if 'review' in r['expected'])
    for change in (dict(history_status='incomplete'), dict(resume_text='Undated'),
                   dict(company=row['apply_profile']['previous_employers'][0]),
                   dict(resume_text=row['resume_text'].replace('2019 - 2022', '2021 - 2022'))):
        with pytest.raises(ValueError):
            validate_evidence(row | change)
