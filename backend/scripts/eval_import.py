"""Evaluate one profile import, with a private ledger and an explicit spending cap."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path

from career_agent.config import ROOT, settings
from career_agent.file_io import write_json
from career_agent.live_eval.materials import read_bytes
from career_agent.live_eval.runner import ConfigurationError, configure_limits, configure_rates, paid_readiness, locked_output
from career_agent.profile_facts import import_document, profile_facts
from career_agent.profile_import import BULLET_MARKER
from career_agent.profile_model_import import MODEL_KEY
from career_agent.store import Store
from career_agent.tracing import redact


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('resume', type=Path, help='PDF, DOCX, TXT or Markdown file')
    parser.add_argument('--source-kind', choices=['resume', 'linkedin'], default='resume')
    parser.add_argument('--out', type=Path, required=True, help='New or empty directory outside Git')
    parser.add_argument('--cap-usd', type=float, required=True, help='Maximum spend for this evaluation')
    args = parser.parse_args(argv)
    out = args.out.resolve()
    scope = 'import-eval'
    if out.is_relative_to(ROOT) or any((p / '.git').is_file() or (p / '.git/HEAD').is_file()
                                       for p in (out, *out.parents)):
        parser.error('--out must be outside Git worktrees')
    if not args.resume.is_file():
        parser.error('The resume file must exist')
    os.umask(0o077)
    try:
        configure_limits(args.cap_usd, out / 'data')
        configure_rates({settings()[MODEL_KEY]})
        state = paid_readiness(require_search=False, model_key=MODEL_KEY)
        if not state['ready']:
            raise ConfigurationError(', '.join(state['missing']))
        with locked_output(out):
            if any(out.iterdir()):
                raise ConfigurationError('Use a new or empty --out directory')
            store = Store(out / 'data')
            result = import_document(store, scope, read_bytes(args.resume), args.resume.name, args.source_kind)
            record = 'document' if args.source_kind == 'resume' else 'profile_document'
            text = store.get(scope, record, result['id'])['text']
            facts = [f for f in profile_facts(store, scope) if f['category'] != 'document']
            counts = dict(sorted(Counter(f['category'] for f in facts).items()))
            dropped = result['dropped_quotes']
            reasons = dict(Counter(drop['reason'] for drop in dropped).most_common())
            bullets = sum('.bullet.' in f['key'] for f in facts)
            marked = sum(bool(BULLET_MARKER.match(line)) for line in text.splitlines())
            report = dict(**result, facts=facts, by_category=counts, bullet_count=bullets,
                          bullet_looking_lines=marked, drop_reasons=reasons, cost=store.run_cost(scope, result['run_id']))
            write_json(out / 'import.json', report)
    except ConfigurationError as exc:
        parser.error(str(exc))
    except (ValueError, RuntimeError, OSError) as exc:
        parser.exit(1, f'Import failed ({type(exc).__name__}). Inspect the private ledger in --out/data.\n')
    print('Facts by category', json.dumps(counts))
    print(f'Experience bullets {bullets} / {marked} bullet-looking source lines')
    coverage = result['coverage']
    print(f'Candidate lines covered {coverage["covered_lines"]} / {coverage["candidate_lines"]}')
    for attempt in result['extraction_attempts']:
        print(f'Pass {attempt["attempt"]}: {attempt["stop_reason"]}, '
              f'{attempt["output_tokens"]} / {attempt["output_limit"]} output tokens, '
              f'{attempt["remaining_lines"]} uncovered lines')
    print(f'Dropped observations {len(dropped)}')
    print('Drop reasons', json.dumps(reasons))
    for drop in sorted(dropped, key=lambda drop: drop['reason']):
        diagnostic = json.dumps(redact(drop), ensure_ascii=True)
        for key in ('ANTHROPIC_API_KEY', 'OPENAI_API_KEY', 'TAVILY_API_KEY'):
            if secret := os.getenv(key):
                diagnostic = diagnostic.replace(secret, '[redacted]')
        print(diagnostic)
    print('Private report written to --out/import.json')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
