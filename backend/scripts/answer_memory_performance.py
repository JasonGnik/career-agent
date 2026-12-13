"""Measure production resolution on warm snapshots, including SQLite validity checks."""
from math import ceil
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from career_agent.answer_memory import MemorySnapshot, resolve_question
from career_agent.ats_schema import FormField
from career_agent.deck_answers import remember_answer
from career_agent.memory_store import revision
from career_agent.profile_facts import _insert, _manual_fact
from career_agent.store import Store

SCOPE = 'benchmark'
STAMP = '2026-12-12T18:00:00Z'


def question(label, kind):
    return FormField(id='q', name='q', label=label, required=True, type=kind, raw_type=kind)


def p95(samples):
    return sorted(samples)[ceil(.95 * len(samples)) - 1] / 1e6


def measure():
    with TemporaryDirectory() as root:
        store = Store(Path(root))
        cards = [dict(company=f'Studio {i}', url=f'https://example.invalid/jobs/{i}') for i in range(100)]
        controls = [question(f'Years of professional experience with Tool{i}', 'text') for i in range(500)]
        with store.db() as db:
            for i, control in enumerate(controls):
                key = f'stories.role{i}.action' if i < 100 else f'experience.role{i}.title'
                _insert(db, SCOPE, _manual_fact(key, f'Built tool {i}'), STAMP)
                remember_answer(db, SCOPE, control, cards[i % 100], '3', finder_id=i, stamp=STAMP)
            for i, card in enumerate(cards):
                db.execute("INSERT INTO records VALUES(?, 'apply_card', ?, json_object('company', ?), ?)",
                           (SCOPE, f'finder-{i}', card['company'], STAMP))
        snapshot = MemorySnapshot(store, SCOPE)
        if not snapshot.fts or len(snapshot) != 500:
            raise RuntimeError('Incomplete benchmark or FTS5 not available')
        exact, fts, batches = [], [], []
        with store.db() as db:
            if db.execute('SELECT count(*) FROM answer_observations').fetchone()[0] != 1000:
                raise RuntimeError('Observation count changed')
            for i in range(1100):
                for samples, control, expected in (
                    (exact, controls[i % 500], ('resolved', '3')),
                    (fts, question(f'Do you have experience with Tool{i % 500}?', 'boolean'), ('confirm', 'Yes')),
                ):
                    start = perf_counter_ns()
                    current = revision(db, SCOPE)
                    result = resolve_question(snapshot, control, cards[i % 100])
                    elapsed = perf_counter_ns() - start
                    if (result.state, result.value) != expected or current != result.memory_revision or not result.evidence_ids:
                        raise RuntimeError('Lookup failed to return the expected evidence')
                    if i >= 100:
                        samples.append(elapsed)
        for _ in range(30):
            start = perf_counter_ns()
            inputs = [(controls[i], card) for i, card in enumerate(cards)]
            baseline = perf_counter_ns() - start
            start = perf_counter_ns()
            snapshot = MemorySnapshot(store, SCOPE)
            results = [resolve_question(snapshot, control, card) for control, card in inputs]
            batches.append(perf_counter_ns() - start - baseline)
            if any(r.value != '3' for r in results):
                raise RuntimeError('Batch failed')
        return dict(exact_p95_ms=p95(exact), fts_p95_ms=p95(fts), batch_p95_ms=p95(batches))
