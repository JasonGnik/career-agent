"""Capped document evaluations against private run directories or labeled fixtures."""
import argparse
import json
import os
import sqlite3
from pathlib import Path

from ..claim_checker import HAIKU
from ..config import readiness, settings
from ..live_eval.finder import SCOPE
from ..live_eval.materials import save
from ..live_eval.rubric_stage import (baseline_key, context_hashes, frozen_criteria, grade_posting, load_profile, posting_job,
                                      read, resume_baseline, reuse_eval_baseline, variants, write_report)
from ..live_eval.runner import ConfigurationError, configure_limits, configure_rates, in_worktree, locked_output
from ..providers import BudgetStop, token_rates
from ..store import Store
from .calibration import agreement, cases_from
from .catalog import DIRECTORY, RUBRIC, RubricInputError, digest
from .grader import grade
from .matrix import config_result, matrix_configs, write_matrix_report
from .posting import cache_file, description_hash
from .report_diff import comparison


def posting_files(run, name):
    return sorted(run.glob(f'posting-[0-9]*/{name}.json'))


def saved_results(root, inputs=None):
    index = root / 'rubric-index.json'
    if index.is_file():
        manifest = read(index)
        if manifest['status'] not in ('complete', 'incomplete'):
            raise ConfigurationError('Incomplete grading pass. Inspect the ledger before rerunning grade.')
        files = [root / name / 'rubric.json' for name in manifest['folders']]
    else:
        files = posting_files(root, 'rubric')
        sources = posting_files(root, 'posting')
        if files and sources:
            if {p.parent for p in files} != {p.parent for p in sources}:
                return None
            profile = load_profile(root, inputs)
            for source in sources:
                job = posting_job(source.parent)
                result = read(source.parent / 'rubric.json')
                baseline, docs = variants(source.parent, profile[0])
                basis = context_hashes((docs[baseline][1], *profile[1:]), job)
                if (result.get('status') not in ('complete', 'incomplete') or result.get('identity') != job['identity']
                        or result.get('description_sha256') != description_hash(job['description'])
                        or set(result['documents']) != set(docs)):
                    return None
                for name, (kind, text) in docs.items():
                    saved = result['documents'][name]
                    if saved.get('document_hash') != digest(text) or saved.get('basis_hash') != basis[kind]:
                        return None
    if not files:
        return None
    results = [read(p) for p in files]
    if any(r['status'] not in ('complete', 'incomplete') for r in results):
        raise RubricInputError('Incomplete rubric results. Inspect the private ledger and rerun grade.')
    return results


def forecast(store, docs, descriptions, cap):
    config = settings()

    def estimate(input_tokens, output_tokens):
        ir, out = token_rates(HAIKU, float(config['CAREER_INPUT_USD_PER_MTOK']),
                              float(config['CAREER_OUTPUT_USD_PER_MTOK']), input_tokens)
        return (input_tokens * ir + output_tokens * out) / 1e6

    amount = docs * estimate(8000, 1800) + descriptions * estimate(3500, 900)
    usage = store.usage(SCOPE)
    balance = min(cap - usage['actual'] - usage['held'], float(config['CAREER_RUN_CAP_USD']))
    print(f'Forecast {docs} document calls and {descriptions} posting extractions at '
          f'${amount:.6f}. One format retry per document would add an estimated '
          f'${docs * estimate(8000, 1800):.6f}. Remaining allowance ${balance:.6f}.', flush=True)
    if usage['held']:
        raise BudgetStop('Unsettled reservation on this ledger. Review provider billing before retrying.')
    if amount > balance:
        raise BudgetStop('Forecast exceeds remaining allowance')
    # Each document has its own trace ID. Bound their combined spend for this invocation too.
    os.environ['CAREER_TOTAL_CAP_USD'] = str(min(cap, usage['actual'] + usage['held'] + balance))


def grade_plan(run, profile, *, force_regrade=False):
    folders = []
    for posting in posting_files(run, 'posting'):
        folder = posting.parent
        job = posting_job(folder)
        baseline, docs = variants(folder, profile[0])
        original = docs[baseline][1].rstrip('\n')
        count = sum(bool(text.strip()) for name, (kind, text) in docs.items()
                    if name == baseline or force_regrade or not reuse_eval_baseline(kind, text, original))
        folders.append((folder, job['description'], count))
    if not folders:
        raise RubricInputError('No posting directories with posting.json')
    return profile, folders


def run_grades(store, plan, output, cache, frozen, baselines=None, *, force_regrade=False):
    profile, folders = plan
    output.mkdir(parents=True, exist_ok=True)
    index = output / 'rubric-index.json'
    manifest = dict(version=RUBRIC, status='partial', folders=[folder.name for folder, _, _ in folders])
    save(index, manifest)
    results = []
    try:
        for folder, description, _ in folders:
            results.append(grade_posting(store, folder, output / folder.name, cache, profile,
                                         frozen.get(description_hash(description)), baselines, force_regrade=force_regrade))
        status = 'incomplete' if any(r['status'] == 'incomplete' for r in results) else 'complete'
        save(index, {**manifest, 'status': status})
    finally:
        # Include any documents checkpointed before a stop; never silently include stale folders.
        partial = list(results)
        if len(results) < len(folders):
            path = output / folders[len(results)][0].name / 'rubric.json'
            if path.exists():
                partial.append(read(path))
        write_report(output, partial, store.usage(SCOPE))
    return results


def private(path):
    if in_worktree(path.resolve()):
        raise ConfigurationError('Keep private run data, caches and reports outside Git worktrees')


def calibrate(store, out, fixtures, cap):
    path = fixtures / 'set.json' if fixtures.is_dir() else fixtures
    data = read(path)
    cases = cases_from(data)
    forecast(store, len(cases), 0, cap)
    results = []
    checkpoint = {k: data[k] for k in ('labels_origin', 'labels_note') if k in data}
    checkpoint.update(version=RUBRIC, status='partial', results=results)
    save(out / 'calibration.json', checkpoint)
    for case, job, profile in cases:
        doc = grade(store, case['kind'], case['document'], profile['original'], job, job['criteria'],
                    profile['facts'], profile['voice_samples'])
        results.append(dict(id=case['id'], expected=case['expected'], grade=doc))
        save(out / 'calibration.json', checkpoint)
    metrics = agreement(results)
    status = 'incomplete' if metrics['incomplete_documents'] else 'complete'
    save(out / 'calibration.json', {**checkpoint, 'status': status, 'metrics': metrics, 'cost': store.usage(SCOPE)})
    print(json.dumps(metrics, indent=2))


def plan_forecast(store, plans, cache, cap, frozen, baselines=None):
    plans = [plan for plan in plans if plan]
    folders = [f for _, group in plans for f in group]
    for folder, desc, _ in folders:
        fingerprint = description_hash(desc)
        criteria = frozen_criteria(folder, fingerprint)
        if criteria is not None:
            frozen.setdefault(fingerprint, criteria)
    missing = {description_hash(desc) for _, desc, _ in folders
               if description_hash(desc) not in frozen and not cache_file(cache, desc).exists()}
    calls = sum(count for _, _, count in folders)
    if baselines is not None:
        unique = {baseline_key(posting_job(folder), resume_baseline(folder, profile[0])[1], profile[1])
                  for profile, group in plans for folder, _, _ in group}
        calls -= len(folders) - len(unique - baselines.keys())
    forecast(store, calls, len(missing), cap)


def grade_matrix(store, out, root, inputs, cache, cap, *, force_regrade=False):
    summary, unfinished = matrix_configs(root)
    # cost_matrix copies the scoped fact ledger to the root, and an ingest snapshot into each config.
    profile_root = root if (root / 'data/application.db').is_file() else root / next(iter(summary))
    profile = load_profile(profile_root, inputs)
    plans = {name: grade_plan(root / name, profile, force_regrade=force_regrade) for name in summary}
    frozen, baselines, configs = {}, {}, {}
    plan_forecast(store, plans.values(), cache, cap, frozen, None if force_regrade else baselines)
    try:
        for name, plan in plans.items():
            postings = run_grades(store, plan, out / name, cache, frozen, baselines, force_regrade=force_regrade)
            configs[name] = config_result(postings, summary[name]['mean_usd'])
    finally:
        pending = [name for name in plans if name not in configs]
        write_matrix_report(out, configs, pending, unfinished, store.usage(SCOPE))
    print('Matrix grades and writing cost per application are in rubric-report.md and rubric-matrix.json.')


def grade_runs(store, out, roots, inputs, loaded, cache, comparing, cap, *, force_regrade=False):
    plans = [grade_plan(root, load_profile(root, inputs), force_regrade=force_regrade) if result is None else None
             for root, result in zip(roots, loaded)]
    frozen = {r['description_sha256']: r['criteria'] for results in loaded if results for r in results}
    baselines = {r['baseline_key']: r['documents'][r['baseline']] for results in loaded if results for r in results
                 if r['version'] == RUBRIC and 'baseline_key' in r and r['documents'][r['baseline']]['status'] == 'complete'}
    plan_forecast(store, plans, cache, cap, frozen, None if force_regrade else baselines)
    for index, plan in enumerate(plans):
        if plan:
            dest = out / ('before', 'after')[index] if comparing else out
            loaded[index] = run_grades(store, plan, dest, cache, frozen, baselines, force_regrade=force_regrade)
    if comparing:
        report = comparison(*loaded)
        (out / 'rubric-compare.md').write_text(report + '\n', encoding='utf-8')
        print(report)


def execute(args):
    calibrated = args.command == 'calibrate'
    comparing = args.command == 'compare'
    roots = []
    if comparing:
        roots = [args.before, args.after]
    elif not calibrated:
        roots = [args.run]
    for path in [*roots, getattr(args, 'inputs', None), args.out, args.cache]:
        if path is not None:
            private(path)
    if args.out and any(args.out.resolve().is_relative_to(p.resolve()) or p.resolve().is_relative_to(args.out.resolve())
                        for p in [*roots, getattr(args, 'inputs', None)] if p):
        raise ConfigurationError('Use an output directory separate from the source materials')
    loaded = [saved_results(p, args.inputs) for p in roots] if comparing else [None] * len(roots)
    if comparing and all(loaded):
        report = comparison(*loaded)
        print(report)
        if args.out:
            args.out.mkdir(parents=True, exist_ok=True)
            (args.out / 'rubric-compare.md').write_text(report + '\n', encoding='utf-8')
        return
    if not args.out:
        raise ConfigurationError('Paid evaluations require --out for the private ledger and reports')
    if settings()['CAREER_MODEL_PROVIDER'] == 'codex':
        raise ConfigurationError('USD-capped evaluations require CAREER_MODEL_PROVIDER=anthropic')
    out = args.out.resolve()
    cache = args.cache or out / 'posting-cache'
    cap, _ = configure_limits(args.cap_usd, out / 'data')
    configure_rates({HAIKU})
    os.environ['CAREER_JUDGMENT_MODEL'] = HAIKU
    ready = readiness(require_search=False, model_key='CAREER_JUDGMENT_MODEL')
    if not ready['ready']:
        raise ConfigurationError('Live configuration incomplete: ' + ', '.join(ready['missing']))
    with locked_output(out):
        marker = out / 'rubric-run.json'
        datasets = [str(p.resolve()) for p in roots] if not calibrated else [str(args.fixtures.resolve())]
        identity = dict(command=args.command, datasets=datasets)
        if marker.exists():
            state = read(marker)
            if state['identity'] != identity or not (out / 'data' / 'application.db').is_file():
                raise ConfigurationError('Use the original ledger and source paths or a fresh --out')
            cap = min(cap, state['cap_usd'])
            run_cap = min(float(os.environ['CAREER_RUN_CAP_USD']), state['run_cap_usd'], cap)
            os.environ.update(CAREER_TOTAL_CAP_USD=str(cap), CAREER_RUN_CAP_USD=str(run_cap))
        elif any(out.iterdir()):
            raise ConfigurationError('Use a fresh --out or the same rubric ledger')
        store = Store(out / 'data')
        save(marker, dict(identity=identity, cap_usd=cap, run_cap_usd=float(os.environ['CAREER_RUN_CAP_USD'])))
        if calibrated:
            calibrate(store, out, args.fixtures, cap)
        elif args.command == 'grade' and (args.run / 'summary.json').is_file() and not posting_files(args.run, 'posting'):
            grade_matrix(store, out, args.run, args.inputs, cache, cap, force_regrade=args.force_regrade)
        else:
            grade_runs(store, out, roots, args.inputs, loaded, cache, comparing, cap,
                       force_regrade=getattr(args, 'force_regrade', False))
        usage = store.usage(SCOPE)
        print(f"Private ledger: ${usage['actual']:.6f} settled, ${usage['held']:.6f} held.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest='command', required=True)
    for name in ('calibrate', 'grade', 'compare'):
        sub = subs.add_parser(name)
        sub.add_argument('--out', type=Path)
        sub.add_argument('--cap-usd', type=float, default=1)
        sub.add_argument('--cache', type=Path, default=os.getenv('CAREER_RUBRIC_CACHE'), help='Shared private posting rubric cache')
        if name == 'calibrate':
            sub.add_argument('--fixtures', '--labels', type=Path, default=DIRECTORY / 'calibration')
        else:
            sub.add_argument('--inputs', type=Path, help='Original resume and voice samples')
        if name == 'grade':
            sub.add_argument('--run', type=Path, required=True, help='Live run or cost_matrix output root')
            sub.add_argument('--force-regrade', action='store_true', help='Judge identical resumes again for test-retest measurement')
        if name == 'compare':
            sub.add_argument('--before', type=Path, required=True)
            sub.add_argument('--after', type=Path, required=True)
    args = parser.parse_args(argv)
    os.umask(0o077)
    try:
        execute(args)
    except (ConfigurationError, RubricInputError, BudgetStop) as exc:
        parser.exit(2, f'{exc}\n')
    except (OSError, KeyError, TypeError, ValueError, RuntimeError, sqlite3.Error) as exc:
        # Validation and provider exceptions can contain entire documents. Keep them out of stdout.
        parser.exit(1, f'Evaluation incomplete ({type(exc).__name__}). Inspect the private inputs and ledger.\n')
    return 0
