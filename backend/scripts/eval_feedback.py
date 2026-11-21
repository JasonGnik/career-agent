"""Operator-run packet feedback evaluation with synthetic materials and an explicit total cap."""
import argparse
import json
import os
from pathlib import Path
from unittest.mock import patch

from career_agent.config import readiness, settings
from career_agent.live_eval.materials import save
from career_agent.live_eval.runner import ConfigurationError, configure, in_worktree, locked_output
from career_agent.packet_feedback import apply_feedback, revert_feedback
from career_agent.packet_revision import FeedbackRequest, RevertRequest, Target
from career_agent.profile_facts import import_document
from career_agent.providers import BudgetStop, token_rates
from career_agent.review_packets import BuildPacketRequest, build_packet
from career_agent.store import Store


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
        # The evaluated action is editing an existing document. Load an authored courtesy-only fixture
        # into the baseline packet. Every candidate premise added by feedback goes through the real checker.
        cover_path = fixture.parents[1] / 'feedback/cover.json'
        with patch('career_agent.review_packets.build_cover_letter', return_value=json.loads(cover_path.read_text())):
            initial = build_packet(store, scope, job, BuildPacketRequest())
        current = initial
        i = next(i for i, row in enumerate(initial['resume']['lines']) if row['text'].startswith('Used Python'))
        cases = [
            ('resume', i, 'line', 'Shorter. Keep the tool, device count and testing activity.', 'accepted'),
            ('resume', i, 'line', 'Say I have five years of Python experience.', 'unsupported'),
            ('cover', 0, 'document', 'Make the letter more technical using my device testing experience.', 'accepted'),
        ]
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


def preflight(config, total_cap, run_cap):
    # Three isolated edits on a fixed synthetic packet. Allow the bounded writer output
    # and a first check, independent review, alternative and request check on each case.
    def allowance(model, output):
        ir, out = token_rates(model, float(config['CAREER_INPUT_USD_PER_MTOK']),
                              float(config['CAREER_OUTPUT_USD_PER_MTOK']), 8000)
        return (8000 * ir * 1.25 + output * out) / 1e6
    per_case = (allowance(config['CAREER_TAILOR_MODEL'], 4000)
                + 2 * allowance(config.get('CAREER_CHECK_MODEL') or 'claude-haiku-5-5', 1800)
                + 2 * allowance(config['CAREER_RECHECK_MODEL'], 2400)
                + allowance('claude-haiku-5-5', 350))
    cover_case = per_case - allowance(config['CAREER_TAILOR_MODEL'], 4000) + allowance(config['CAREER_COVER_MODEL'], 4000)
    total = 2 * per_case + cover_case
    print(f'Feedback allowance forecast: ${total:.4f} total; ${max(per_case, cover_case):.4f} peak per case.', flush=True)
    if run_cap < max(per_case, cover_case) or total_cap < total:
        raise ConfigurationError('Feedback forecast exceeds the configured caps. No case started.')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', required=True, type=Path, help='Fresh private directory outside Git')
    parser.add_argument('--cap-usd', required=True, type=float)
    args = parser.parse_args(argv)
    out = args.out.resolve()
    try:
        if in_worktree(out):
            raise ConfigurationError('Keep the output directory outside Git.')
        total, run_cap = configure(args.cap_usd, out / 'data', ceiling=None)
        if not readiness(require_search=False)['ready']:
            raise ConfigurationError('Live model configuration is incomplete.')
        preflight(settings(), total, run_cap)
        with locked_output(out):
            if any(out.iterdir()):
                raise ConfigurationError('Use a fresh empty output directory.')
            return evaluate(Store(out / 'data'), out)
    except ConfigurationError as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    raise SystemExit(main())
