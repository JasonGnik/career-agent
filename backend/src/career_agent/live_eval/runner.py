"""Explicit stage orchestration for a fresh, local evaluation or its saved checkpoints."""
import argparse
from collections import Counter
from contextlib import contextmanager
import fcntl
import math
import os
from pathlib import Path

from ..config import ROOT, readiness, settings
from ..providers import BudgetStop
from ..store import Store, now
from .comparison import HAIKU, SONNET, compare, writer_model
from .forms import dry_run
from .projection import PAID, preflight
from .boards import DEFAULT_TARGETS, SLUG
from .finder import SCOPE, benchmark, judge_missing, select, summarize
from .materials import coverage, ingest, qualifications, save, write_materials
from .report import read, report

STAGES = ('ingest', 'finder', 'forms', 'select', 'tailor', 'compare', 'gap', 'costs')


class ConfigurationError(ValueError):
    pass


def positive(name, raw):
    try:
        value = float(raw)
        if math.isfinite(value) and value > 0:
            return value
    except (TypeError, ValueError):
        pass
    raise ConfigurationError(f'{name} must be set to a finite, positive number')


def configure(cap, data):
    if os.environ.get('CAREER_ALLOW_LIVE') != '1':
        raise ConfigurationError('Set CAREER_ALLOW_LIVE=1 to authorize this benchmark')
    limit = min(5., positive('--cap-usd', cap), positive('CAREER_TOTAL_CAP_USD', os.getenv('CAREER_TOTAL_CAP_USD')))
    run_limit = min(limit, positive('CAREER_RUN_CAP_USD', os.getenv('CAREER_RUN_CAP_USD')))
    os.environ.update(CAREER_CONFIG_ENV_ONLY='1', CAREER_DATA_DIR=str(data), CAREER_SEARCH_PROVIDER='tavily',
                      CAREER_JUDGMENT_MODEL='claude-haiku-5-5', CAREER_TOTAL_CAP_USD=str(limit),
                      CAREER_RUN_CAP_USD=str(run_limit))
    os.environ.setdefault('CAREER_OPPORTUNITY_MODEL', 'claude-sonnet-4-6')
    os.environ.setdefault('CAREER_WRITING_MODEL', 'claude-haiku-5-5')
    models = {os.environ[k] for k in ('CAREER_OPPORTUNITY_MODEL', 'CAREER_WRITING_MODEL',
                                      'CAREER_TAILOR_MODEL', 'CAREER_COVER_MODEL') if os.environ.get(k)}
    for key, floor in [('CAREER_INPUT_USD_PER_MTOK', '0.10'), ('CAREER_OUTPUT_USD_PER_MTOK', '0.50')]:
        if models <= {'claude-sonnet-4-6', 'claude-haiku-5-5'}:
            os.environ.setdefault(key, floor)  # providers.generate applies the model-specific floors.
        positive(key, os.getenv(key))
    return limit, run_limit


def targets_at(inputs):
    path = inputs / 'targets.json'
    if path.is_symlink():
        raise ConfigurationError('targets.json must be inside --inputs')
    targets = read(path) if path.exists() else DEFAULT_TARGETS
    if not isinstance(targets, dict) or set(targets) - DEFAULT_TARGETS.keys():
        raise ConfigurationError('Invalid targets.json keys')
    targets = {**DEFAULT_TARGETS, **targets}
    for field in ('roles', 'locations'):
        values = targets[field]
        if not isinstance(values, list) or not values or not all(isinstance(x, str) and x.strip()
                                                                  and len(x) <= 140 for x in values):
            raise ConfigurationError(f'targets.json needs a nonempty list of {field} (1–140 characters each)')
    boards = targets['boards']
    if not isinstance(boards, dict) or set(boards) - DEFAULT_TARGETS['boards'].keys() or not all(
        isinstance(items, list) and all(isinstance(b, str) and SLUG.fullmatch(b) for b in items)
        for items in boards.values()
    ):
        raise ConfigurationError('Invalid board identifiers in targets.json')
    return targets


def private_paths(inputs, out):
    inputs, out = inputs.resolve(), out.resolve()
    if not inputs.is_dir():
        raise ConfigurationError('--inputs must be an existing directory')
    if inputs == out or inputs.is_relative_to(out) or out.is_relative_to(inputs):
        raise ConfigurationError('Use separate inputs and output directories')
    for path in (inputs, out):
        if path.is_relative_to(ROOT) or any((p / '.git').is_file() or (p / '.git/HEAD').is_file()
                                            for p in [path, *path.parents]):
            raise ConfigurationError('Keep input materials and reports outside Git worktrees')
    return inputs, out


@contextmanager
def locked_output(out):
    out.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(out, os.O_RDONLY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ConfigurationError('Another benchmark is using this output directory') from None
        yield
    finally:
        os.close(fd)


def run(inputs, out, stages, max_postings, cap, continuing, rejudge=False):
    inputs, out = private_paths(inputs, out)
    data = out / 'data'
    limit, run_limit = configure(cap, data)
    if max_postings < 1:
        raise ConfigurationError('--max-postings must be positive')
    with locked_output(out):
        if continuing or rejudge:
            if not (out / 'run.json').is_file() or not (data / 'application.db').is_file():
                raise ConfigurationError('--continue requires a saved benchmark and its original ledger')
            state = read(out / 'run.json')
            if str(inputs) != state['inputs']:
                raise ConfigurationError('--continue requires the original inputs directory')
            state['cap_usd'] = min(limit, state['cap_usd'])
            state['run_cap_usd'] = min(run_limit, state['run_cap_usd'], state['cap_usd'])
            os.environ.update(CAREER_TOTAL_CAP_USD=str(state['cap_usd']), CAREER_RUN_CAP_USD=str(state['run_cap_usd']))
        else:
            if any(out.iterdir()):
                raise ConfigurationError('Use a fresh empty --out directory or explicitly --continue a saved run')
            state = dict(started_at=now(), inputs=str(inputs), targets=targets_at(inputs), cap_usd=limit,
                         run_cap_usd=run_limit, stages=dict.fromkeys(STAGES, 'pending'), notes=[], outcome='Started')
        return execute(inputs, out, state, {'rejudge'} if rejudge else set(stages), max_postings)


def input_documents(inputs, ingest_status):
    resumes = [p for name in ('resume.pdf', 'resume.docx') if (p := inputs / name).is_file()]
    if len(resumes) > 1 and ingest_status == 'pending':
        raise ConfigurationError('Choose one resume.pdf or resume.docx in --inputs')
    samples = sorted(inputs.glob('cover-*.pdf'))
    if any(p.is_symlink() for p in [*resumes, *samples, inputs / 'targets.json']):
        raise ConfigurationError('Input documents and targets.json must be files inside --inputs')
    return resumes, samples


def execute(inputs, out, state, requested, max_postings):
    stages = state['stages']
    for name in STAGES:
        stages.setdefault(name, 'pending')
    if 'tailor' in requested:
        requested.add('compare')
    rejudge = 'rejudge' in requested
    resumes, samples = ([], []) if rejudge else input_documents(inputs, stages['ingest'])
    if requested & {'finder', 'ingest'} and stages['ingest'] == 'pending':
        requested.add('ingest')
    has_resume = bool(resumes)
    if stages['ingest'] in ('complete', 'skipped'):
        profile = read(out / 'ingest.json')
        has_resume = bool(profile['document'] and qualifications(profile['facts']))

    def skip_writing():
        note = 'No usable resume. Finder uses target roles and locations only. Selection, writing and gap evaluation are skipped.'
        if note not in state['notes']:
            state['notes'].append(note)
        for s in requested & {'select', 'tailor', 'compare', 'gap'}:
            stages[s] = 'skipped'
            save(out / (s + '.json'), {'postings': {}, 'totals': {}} if s == 'gap' else [])

    runnable = requested if has_resume else requested - {'ingest', 'select', 'tailor', 'compare', 'gap'}
    requirements = {'select': 'finder', 'forms': 'finder', 'tailor': 'select', 'compare': 'tailor', 'gap': 'tailor'}
    for stage, need in requirements.items():
        if stage in runnable and stages[stage] == 'pending' and need not in requested and stages[need] != 'complete':
            raise ConfigurationError(f'{stage} requires a completed {need} checkpoint or --stages including {need}')
    work = [s for s in STAGES[:-1] if s in runnable and stages[s] == 'pending']
    missing_jobs = None
    if rejudge:
        if not (out / 'finder.json').is_file():
            raise ConfigurationError('--rejudge requires a saved finder.json checkpoint')
        finder = read(out / 'finder.json')
        missing_jobs = [job for key, job in finder['verified'].items() if key not in finder['judgments']]
        work = ['rejudge']
    stopped = {'budget stop', 'failed', 'running'}
    if work and not rejudge and stopped.intersection(stages.values()):
        raise ConfigurationError('This run stopped previously. Inspect costs and trace before a fresh benchmark.')
    paid = set(work) & PAID
    if rejudge and not missing_jobs:
        paid.clear()
    if paid:
        ready = readiness(require_search='finder' in work)
        if not ready['ready']:
            raise ConfigurationError('Live configuration incomplete: ' + ', '.join(ready['missing']))
    store = Store(out / 'data')
    if not has_resume:
        if stages['ingest'] == 'pending' and 'ingest' in requested:
            save(out / 'ingest.json', ingest(store, None, []))
            stages['ingest'] = 'skipped'
        skip_writing()
    config = settings()
    state.setdefault('invocations', []).append(dict(started_at=now(), stages=[s for s in (*STAGES, 'rejudge') if s in requested],
        max_postings=max_postings, llm_writer_model=writer_model(), claim_verifier_model=HAIKU, quality_judge_model=SONNET,
        models={k: config[k] for k in ('CAREER_OPPORTUNITY_MODEL', 'CAREER_WRITING_MODEL',
            'CAREER_COVER_MODEL', 'CAREER_TAILOR_MODEL', 'CAREER_JUDGMENT_MODEL')}))
    stage = None
    try:
        for position, stage in enumerate(work):
            if stages.get(stage) == 'skipped':
                continue
            stages[stage] = 'running'
            save(out / 'run.json', state)
            store.event(SCOPE, 'benchmark', 'stage_started', {'stage': stage})
            if stage in paid:
                selected = missing_jobs
                if not rejudge and stages['select'] == 'complete':
                    selected = read(out / 'select.json')
                preflight(store, state, [s for s in work[position:] if stages[s] != 'skipped'], config,
                          read(out / 'ingest.json'), max_postings, selected)
            if stage == 'ingest':
                profile = ingest(store, resumes[0] if resumes else None, samples)
                save(out / 'ingest.json', profile)
                has_resume = bool(profile['document'] and qualifications(profile['facts']))
                if not has_resume:
                    skip_writing()
            elif stage == 'finder':
                profile = read(out / 'ingest.json')
                finder = {}
                try:
                    benchmark(store, state['targets'], qualifications(profile['facts']), finder)
                finally:
                    save(out / 'finder.json', finder)
            elif stage == 'rejudge':
                try:
                    judge_missing(store, finder, qualifications(read(out / 'ingest.json')['facts']))
                finally:
                    summarize(finder)
                    save(out / 'finder.json', finder)
            elif stage == 'forms':
                save(out / 'forms.json', dry_run(read(out / 'finder.json'), read(out / 'ingest.json')))
            elif stage == 'select':
                selected = select(read(out / 'finder.json'), max_postings)
                save(out / 'select.json', selected)
                for i, job in enumerate(selected, 1):
                    folder = out / f'posting-{i:03d}'
                    folder.mkdir(mode=0o700)
                    save(folder / 'posting.json', job)
            else:
                selected = read(out / 'select.json')
                profile = read(out / 'ingest.json')
                written, gaps, totals = [], {}, Counter()
                try:
                    for i, job in enumerate(selected, 1):
                        folder = out / f'posting-{i:03d}'
                        if stage == 'tailor':
                            written.append(write_materials(store, job, folder, profile))
                        elif stage == 'compare':
                            written.append(compare(store, job, folder, profile))
                        else:
                            gap = coverage(store, job, folder, qualifications(profile['facts']))
                            save(folder / 'gap.json', gap)
                            gaps[job['identity']] = gap['counts']
                            totals.update(gap['counts'])
                finally:
                    save(out / (stage + '.json'), written if stage in ('tailor', 'compare') else {'postings': gaps, 'totals': totals})
            stages[stage] = 'complete'
            store.event(SCOPE, 'benchmark', 'stage_completed', {'stage': stage})
        if not stopped.intersection(stages.values()):
            state['outcome'] = 'Requested stages finished.'
    except BudgetStop as exc:
        stages[stage] = 'budget stop'
        state['outcome'] = f'Partial report. {stage} stopped: {exc}'
        store.event(SCOPE, 'benchmark', 'stage_stopped', {'stage': stage, 'reason': str(exc)})
    except Exception as exc:
        stages[stage] = 'failed'
        state['outcome'] = f'Partial report. {stage} failed ({type(exc).__name__}). Inspect trace.json.'
        store.event(SCOPE, 'benchmark', 'stage_failed', {'stage': stage, 'error_type': type(exc).__name__})
    finally:
        stages['costs'] = 'complete'
        report(out, store, state)
    return 1 if 'failed' in stages.values() or 'running' in stages.values() else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inputs', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--stages', nargs='+', choices=STAGES, default=STAGES)
    parser.add_argument('--max-postings', type=int, default=5)
    parser.add_argument('--cap-usd', type=float, default=5)
    parser.add_argument('--continue', dest='continuing', action='store_true', help='Use completed checkpoints and their ledger')
    parser.add_argument('--rejudge', action='store_true',
                        help='Use the saved finder and ledger to retry missing relevance judgments only')
    args = parser.parse_args(argv)
    os.umask(0o077)
    try:
        code = run(args.inputs, args.out, args.stages, args.max_postings, args.cap_usd, args.continuing, args.rejudge)
    except ConfigurationError as exc:
        parser.exit(2, f'{exc}\n')
    except (ValueError, OSError) as exc:
        parser.exit(2, f'Could not load benchmark inputs or checkpoints ({type(exc).__name__}).\n')
    print('Benchmark report written to --out/report.md')
    return code
