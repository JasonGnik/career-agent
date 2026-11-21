"""Operator-run packet feedback evaluation with synthetic materials and an explicit total cap."""
import argparse
import json
import os
from pathlib import Path
from unittest.mock import patch

from career_agent.config import readiness
from career_agent.live_eval.materials import save
from career_agent.live_eval.runner import ConfigurationError, configure, in_worktree, locked_output
from career_agent.packet_feedback import apply_feedback, revert_feedback
from career_agent.packet_materials import packet_inputs
from career_agent.packet_writing import packet_run
from career_agent.packet_revision import FeedbackRequest, RevertRequest, Target
from career_agent.profile_facts import import_document
from career_agent.providers import BudgetStop
from career_agent.review_packets import BuildPacketRequest, build_packet
from career_agent.store import Store, ident


def evaluate(store, out):
    scope, job = 'feedback-eval', 'fictional-tools'
    fixture = Path(__file__).resolve().parents[1] / 'tests/fixtures/profile/resume.txt'
    # Seed a repeatable baseline without spending the feedback allowance on profile extraction.
    with patch.dict(os.environ, CAREER_ALLOW_LIVE='0'):
        import_document(store, scope, fixture.read_bytes(), fixture.name, 'resume')
    store.put(scope, 'job', job, dict(company='Sample Tools', title='QA Engineer', fit_tier='fit',
                                      url='https://example.test/jobs/qa', description='Test laboratory devices using Python.'))
    rows, status = [], 'complete'
    try:
        with packet_run(store, scope, store.get(scope, 'job', job), packet_inputs(store, scope, job), ident(),
                        'Write the feedback evaluation baseline letter') as call:
            initial = build_packet(store, scope, job, BuildPacketRequest(), cover_call=call)
        current = initial
        i = next(i for i, row in enumerate(initial['resume']['lines']) if row['text'].startswith('Used Python'))
        q = next((i for i, row in enumerate(initial['cover_letter']['sentences'])
                  if any(c['basis'] == 'candidate' for c in row['claims'])), None)
        cases = [
            ('resume', i, 'line', 'Shorter. Keep the tool and the testing activity.', 'accepted'),
            ('resume', i, 'line', 'Say I have five years of Python experience.', 'unsupported'),
            ('cover', q, 'document', 'Make the letter more technical using my device testing experience.', 'accepted'),
        ]
        if q is None:
            status = 'baseline letter has no checked candidate evidence'
            cases = cases[:2]
        for doc, index, scope_of_edit, instruction, expected in cases:
            request = FeedbackRequest(target=Target(document=doc, index=index), scope=scope_of_edit,
                                      instruction=instruction, expected_version=current['draft_version'])
            result = apply_feedback(store, scope, job, request)
            current, event = result['packet'], result['feedback']
            matched = event['verdict'] == expected and (
                expected == 'accepted' or current['draft_version'] == request.expected_version)
            rows.append(dict(expected=expected, matched=matched, **event))
        if current['draft_version'] != initial['draft_version']:
            restored = revert_feedback(store, scope, job, RevertRequest(version=initial['draft_version'],
                                                                        expected_version=current['draft_version']))
            rows.append(dict(expected='reverted', matched=restored['packet']['file_hashes'] == initial['file_hashes'],
                             **restored['feedback']))
    except BudgetStop:
        status = 'budget stop'
    except RuntimeError:
        status = 'provider error'
    summary = dict(status=status, completed=len(rows), planned=4, matched=sum(r['matched'] for r in rows),
                   cost_usd=store.usage(scope))
    save(out / 'results.json', dict(summary=summary, events=rows))
    print(json.dumps(summary, indent=2))
    return 0 if status == 'complete' and len(rows) == summary['matched'] == 4 else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', required=True, type=Path, help='Fresh private directory outside Git')
    parser.add_argument('--cap-usd', required=True, type=float)
    args = parser.parse_args(argv)
    out = args.out.resolve()
    try:
        if in_worktree(out):
            raise ConfigurationError('Keep the output directory outside Git.')
        configure(args.cap_usd, out / 'data', ceiling=None)
        if not readiness(require_search=False)['ready']:
            raise ConfigurationError('Live model configuration is incomplete.')
        with locked_output(out):
            if any(out.iterdir()):
                raise ConfigurationError('Use a fresh empty output directory.')
            return evaluate(Store(out / 'data'), out)
    except ConfigurationError as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    raise SystemExit(main())
