"""Explicit stage orchestration for a fresh, local evaluation or its saved checkpoints."""
import argparse
from collections import Counter
from contextlib import contextmanager
import fcntl
import math
import os
from pathlib import Path
import re

from ..ats_schema import ApplicationForm
from ..cover_letter import cover_fields
from ..config import ROOT, readiness, settings
from ..providers import BudgetStop
from ..store import Store, now
from ..tracing import redact
from ..claim_checker import HAIKU
from .rubric_stage import grade_posting, load_profile
from .forms import dry_run
from .projection import PAID, preflight
from ..discovery_targets import MAX_BOARD_LIMIT
from ..employer_boards import SLUG
from .boards import DEFAULT_TARGETS
from . import SCOPE
from .finder import benchmark, judge_missing, select, summarize
from ..file_io import write_json
from .materials import coverage, ingest, qualifications, write_materials
from .report import read, report

STAGES = ('ingest', 'finder', 'forms', 'select', 'tailor', 'compare', 'gap', 'costs')
NO_RESUME_NOTE = 'No usable resume. Selection, writing and gap evaluation are skipped.'


class ConfigurationError(ValueError):
    pass


def paid_readiness(**options):
    state = readiness(**options)
    if state['model_provider'] != 'anthropic':
        raise ConfigurationError('USD-capped evaluations require CAREER_MODEL_PROVIDER=anthropic')
    return state


def failure_message(exc, config):
    message = str(exc)
    for key in ('ANTHROPIC_API_KEY', 'OPENAI_API_KEY', 'TAVILY_API_KEY'):
        if secret := config.get(key):
            message = message.replace(secret, '[redacted]')
    message = redact(message)
    # Exceptions can embed header dumps or query strings in otherwise ordinary text.
    message = re.sub(r'(://)[^/\s?#]*@', r'\1[redacted]@', message)
    message = re.sub(r'''(?is)(\b(?:[a-z0-9]+[-_])*(?:authorization|apikey|key|token|password|secret|cookie)['"]?\s*[:=]).*''',
                     r'\1 [redacted]', message)
    return ' '.join(message.split())[:1000]


def positive(name, raw):
    try:
        value = float(raw)
        if math.isfinite(value) and value > 0:
            return value
    except (TypeError, ValueError):
        pass
    raise ConfigurationError(f'{name} must be set to a finite, positive number')


def configure_limits(cap, data, *, ceiling=10.):
    if os.environ.get('CAREER_ALLOW_LIVE') != '1':
        raise ConfigurationError('Set CAREER_ALLOW_LIVE=1 to authorize this benchmark')
    limit = min(positive('--cap-usd', cap), positive('CAREER_TOTAL_CAP_USD', os.getenv('CAREER_TOTAL_CAP_USD')))
    if ceiling is not None:
        limit = min(ceiling, limit)
    run_limit = min(limit, positive('CAREER_RUN_CAP_USD', os.getenv('CAREER_RUN_CAP_USD')))
    os.environ.update(CAREER_CONFIG_ENV_ONLY='1', CAREER_DATA_DIR=str(data), CAREER_TOTAL_CAP_USD=str(limit),
                      CAREER_RUN_CAP_USD=str(run_limit))
    return limit, run_limit


def configure_rates(models):
    for key, floor in [('CAREER_INPUT_USD_PER_MTOK', '0.10'), ('CAREER_OUTPUT_USD_PER_MTOK', '0.50')]:
        if models <= {'claude-sonnet-4-6', 'claude-haiku-5-5'}:
            os.environ.setdefault(key, floor)  # providers.generate applies the model-specific floors.
        positive(key, os.getenv(key))


def configure(cap, data, *, ceiling=10.):
    limits = configure_limits(cap, data, ceiling=ceiling)
    os.environ.update(CAREER_SEARCH_PROVIDER='tavily', CAREER_JUDGMENT_MODEL='claude-haiku-5-5')
    os.environ.setdefault('CAREER_OPPORTUNITY_MODEL', HAIKU)
    os.environ.setdefault('CAREER_WRITING_MODEL', HAIKU)
    models = {os.environ[k] for k in ('CAREER_OPPORTUNITY_MODEL', 'CAREER_WRITING_MODEL',
                                      'CAREER_TAILOR_MODEL', 'CAREER_COVER_MODEL', 'CAREER_CHECK_MODEL',
                                      'CAREER_RECHECK_MODEL', 'CAREER_FINDER_MODEL', 'CAREER_PROFILE_IMPORT_MODEL') if os.environ.get(k)}
    configure_rates(models)
    return limits


def targets_at(inputs):
    path = inputs / 'targets.json'
    if path.is_symlink():
        raise ConfigurationError('targets.json must be inside --inputs')
    targets = read(path) if path.exists() else DEFAULT_TARGETS
    if not isinstance(targets, dict) or set(targets) - DEFAULT_TARGETS.keys():
        raise ConfigurationError('Invalid targets.json keys')
    targets = {**DEFAULT_TARGETS, **targets}
    if not isinstance(targets['candidate_level'], str):
        raise ConfigurationError('candidate_level must be text')
    if not isinstance(targets['exclude_levels'], list) or not all(
        isinstance(level, str) and level.strip() for level in targets['exclude_levels']
    ):
        raise ConfigurationError('exclude_levels must be a list of nonempty level names')
    for field in ('roles', 'locations'):
        values = targets[field]
        if not isinstance(values, list) or not values or not all(isinstance(x, str) and x.strip()
                                                                  and len(x) <= 140 for x in values):
            raise ConfigurationError(f'targets.json needs a nonempty list of {field} (1–140 characters each)')
    limit = targets['max_boards_per_run']
    if type(limit) is not int or not 0 <= limit <= MAX_BOARD_LIMIT:
        raise ConfigurationError(f'max_boards_per_run must be an integer from 0 to {MAX_BOARD_LIMIT}')
    boards = targets['boards']
    if not isinstance(boards, dict) or set(boards) - DEFAULT_TARGETS['boards'].keys() or not all(
        isinstance(items, list) and all(isinstance(b, str) and SLUG.fullmatch(b) for b in items)
        for items in boards.values()
    ):
        raise ConfigurationError('Invalid board identifiers in targets.json')
    return targets


def in_worktree(path):
    return path.is_relative_to(ROOT) or any((p / '.git').is_file() or (p / '.git/HEAD').is_file()
                                            for p in (path, *path.parents))


def private_paths(inputs, out):
    inputs, out = inputs.resolve(), out.resolve()
    if not inputs.is_dir():
        raise ConfigurationError('--inputs must be an existing directory')
    if inputs == out or inputs.is_relative_to(out) or out.is_relative_to(inputs):
        raise ConfigurationError('Use separate inputs and output directories')
    for path in (inputs, out):
        if in_worktree(path):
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


def run(inputs, out, stages, max_postings, cap, continuing, rejudge=False, rejudge_all=False):
    inputs, out = private_paths(inputs, out)
    if rejudge_all and not continuing:
        raise ConfigurationError('--rejudge-all requires --continue')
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
        requested = set(STAGES if stages is None else stages)
        if rejudge or rejudge_all:
            requested = {'rejudge-all' if rejudge_all else 'rejudge'}
        elif continuing and stages is not None:
            reruns = requested | ({'compare'} if 'tailor' in requested else set())
            for stage in reruns:
                if state['stages'].get(stage) in ('complete', 'skipped'):
                    state['stages'][stage] = 'pending'
        return execute(inputs, out, state, requested, max_postings)


def input_documents(inputs):
    resumes = [p for name in ('resume.pdf', 'resume.docx', 'resume.txt') if (p := inputs / name).is_file()]
    if len(resumes) > 1:
        raise ConfigurationError('Choose one of resume.pdf, resume.docx or resume.txt in --inputs')
    samples = sorted([*inputs.glob('cover-*.pdf'), *inputs.glob('cover-*.txt')])
    if any(p.is_symlink() for p in [*resumes, *samples, inputs / 'targets.json']):
        raise ConfigurationError('Input documents and targets.json must be files inside --inputs')
    return resumes, samples


def preferred_samples(inputs, samples):
    path = inputs / 'voice.json'
    if path.is_symlink():
        raise ConfigurationError('voice.json must be inside --inputs')
    if not path.exists():
        return []
    data = read(path)
    names = data.get('preferred') if isinstance(data, dict) else None
    if not isinstance(names, list) or any(not isinstance(n, str) or n not in {s.name for s in samples} for n in names):
        raise ConfigurationError('voice.json must list preferred filenames present among the cover samples.')
    return names


def save_selection(out, selected):
    # A repeated selection can change rank. Keep previously written documents bound to their job.
    folders = {read(path)['identity']: path.parent for path in out.glob('posting-[0-9]*/posting.json')}
    next_slot = max((int(p.name.removeprefix('posting-')) for p in folders.values()), default=0) + 1
    for job in selected:
        folder = folders.get(job['identity'])
        if folder is None:
            folder = out / f'posting-{next_slot:03d}'
            folder.mkdir(mode=0o700, exist_ok=True)
            next_slot += 1
        job['slot'] = int(folder.name.removeprefix('posting-'))
        write_json(folder / 'posting.json', job)
    write_json(out / 'select.json', selected)


def execute(inputs, out, state, requested, max_postings):
    stages = state['stages']
    for name in STAGES:
        stages.setdefault(name, 'pending')
    if 'tailor' in requested:
        requested.add('compare')
    rejudge = bool(requested & {'rejudge', 'rejudge-all'})
    resumes, samples = ([], []) if rejudge else input_documents(inputs)
    if requested & {'finder', 'ingest'} and stages['ingest'] == 'pending':
        requested.add('ingest')
    preferred = preferred_samples(inputs, samples) if 'ingest' in requested and stages['ingest'] == 'pending' else []
    has_resume = bool(resumes)
    if stages['ingest'] in ('complete', 'skipped'):
        profile = read(out / 'ingest.json')
        has_resume = bool(profile['document'] and qualifications(profile['facts']))

    def skip_writing():
        state['notes'] = [note for note in state['notes'] if not note.startswith('No usable resume.')]
        state['notes'].append(NO_RESUME_NOTE)
        for s in requested & {'select', 'tailor', 'compare', 'gap'}:
            stages[s] = 'skipped'
            write_json(out / (s + '.json'), {'postings': {}, 'totals': {}} if s == 'gap' else [])

    runnable = requested if has_resume else requested - {'ingest', 'select', 'tailor', 'compare', 'gap'}
    requirements = {'select': 'finder', 'forms': 'finder', 'tailor': 'select', 'compare': 'tailor', 'gap': 'tailor'}
    if runnable & {'compare', 'gap'} and 'select' not in requested and stages['select'] != 'complete':
        raise ConfigurationError('Writing evaluations require a completed select checkpoint')
    for stage, need in requirements.items():
        if stage in runnable and stages[stage] == 'pending' and need not in requested and stages[need] != 'complete':
            raise ConfigurationError(f'{stage} requires a completed {need} checkpoint or --stages including {need}')
    work = [s for s in STAGES[:-1] if s in runnable and stages[s] == 'pending']
    if set(work) & {'tailor', 'compare', 'gap'} and 'select' not in work and stages['select'] == 'complete':
        if any(j.get('fit_tier') not in ('fit', 'stretch') for j in read(out / 'select.json')):
            raise ConfigurationError('This selection needs tier judgments. Run --continue --rejudge-all, then --stages select.')
    missing_jobs = None
    if rejudge:
        if not (out / 'finder.json').is_file():
            raise ConfigurationError('Rescoring requires a saved finder.json checkpoint')
        finder = read(out / 'finder.json')
        missing_jobs = [job for key, job in finder['verified'].items()
                        if 'rejudge-all' in requested or not finder['judgments'].get(key, {}).get('tier')]
        work = list(requested)
    # Keep the original discovery scope when applying new seniority preferences to saved postings.
    if ('rejudge-all' in work or 'finder' in work) and (inputs / 'targets.json').exists():
        current = targets_at(inputs)
        state['targets'].update({key: current[key] for key in ('candidate_level', 'exclude_levels')})
        if 'finder' in work:
            state['targets']['max_boards_per_run'] = current['max_boards_per_run']
    elif (('finder' in work or rejudge) and 'tier_rubric_version' not in state
          and state['targets'].get('exclude_levels') == ['senior', 'staff', 'principal', 'lead', 'director',
                                                         'manager of managers', 'internship']):
        # Old runs materialized this exact default even when targets.json supplied no override.
        state['targets']['exclude_levels'] = targets_at(inputs)['exclude_levels']
    if 'finder' in work or rejudge:
        state['tier_rubric_version'] = 1

    def invalidate_selection():
        if stages['select'] == 'complete':
            for dependent in ('select', 'tailor', 'compare', 'gap'):
                stages[dependent] = 'pending'
            write_json(out / 'select.json', [])
    stopped = {'budget stop', 'failed', 'running'}
    if work and not rejudge and stopped.intersection(stages.values()):
        raise ConfigurationError('This run stopped previously. Inspect costs and trace before a fresh benchmark.')
    paid = set(work) & PAID
    if rejudge and not missing_jobs:
        paid.clear()
    if paid:
        ready = paid_readiness(require_search='finder' in work)
        if not ready['ready']:
            raise ConfigurationError('Live configuration incomplete: ' + ', '.join(ready['missing']))
    store = Store(out / 'data')
    if not has_resume:
        if stages['ingest'] == 'pending' and 'ingest' in requested:
            write_json(out / 'ingest.json', ingest(store, None, samples, preferred))
            stages['ingest'] = 'skipped'
        skip_writing()
    config = settings()
    state.setdefault('invocations', []).append(dict(started_at=now(), stages=[s for s in (*STAGES, 'rejudge', 'rejudge-all') if s in requested],
        max_postings=max_postings, resume_writer_model=config['CAREER_TAILOR_MODEL'], claim_verifier_model=config['CAREER_CHECK_MODEL'], quality_judge_model=HAIKU,
        models={k: config[k] for k in ('CAREER_OPPORTUNITY_MODEL', 'CAREER_WRITING_MODEL',
            'CAREER_CHECK_MODEL', 'CAREER_RECHECK_MODEL', 'CAREER_FINDER_MODEL', 'CAREER_COVER_MODEL', 'CAREER_TAILOR_MODEL', 'CAREER_JUDGMENT_MODEL', 'CAREER_PROFILE_IMPORT_MODEL')}))
    stage = None
    try:
        for position, stage in enumerate(work):
            if stages.get(stage) == 'skipped':
                continue
            if stage in requirements and stages[requirements[stage]] != 'complete':
                raise ConfigurationError(f'{stage} requires a completed {requirements[stage]} for the current selection')
            stages[stage] = 'running'
            write_json(out / 'run.json', state)
            store.event(SCOPE, 'benchmark', 'stage_started', {'stage': stage})
            if stage in paid:
                selected = missing_jobs
                if not rejudge and stages['select'] == 'complete':
                    selected = read(out / 'select.json')
                preflight(store, state, [s for s in work[position:] if stages[s] != 'skipped'], config,
                          read(out / 'ingest.json') if (out / 'ingest.json').exists() else {}, max_postings, selected)
            if stage == 'ingest':
                profile = ingest(store, resumes[0] if resumes else None, samples, preferred)
                write_json(out / 'ingest.json', profile)
                has_resume = bool(profile['document'] and qualifications(profile['facts']))
                if has_resume:
                    state['notes'] = [note for note in state['notes'] if not note.startswith('No usable resume.')]
                else:
                    skip_writing()
            elif stage == 'finder':
                invalidate_selection()
                profile = read(out / 'ingest.json')
                finder = {}
                try:
                    benchmark(store, state['targets'], qualifications(profile['facts']), finder)
                finally:
                    write_json(out / 'finder.json', finder)
            elif rejudge:
                if stage == 'rejudge-all' or any('tier' not in j for j in finder['judgments'].values()):
                    finder.setdefault('judgments_v1', finder['judgments'].copy())
                if stage == 'rejudge-all':
                    finder['judgments'] = {}
                    for job in finder['verified'].values():
                        for field in ('fit_tier', 'stretch_evidence', 'stretch_gaps', 'judgment'):
                            job.pop(field, None)
                if missing_jobs:
                    invalidate_selection()
                for key in ('candidate_level', 'exclude_levels'):
                    finder['targets'][key] = state['targets'].get(key, DEFAULT_TARGETS[key])
                try:
                    judge_missing(store, finder, qualifications(read(out / 'ingest.json')['facts']))
                finally:
                    summarize(finder)
                    write_json(out / 'finder.json', finder)
            elif stage == 'forms':
                write_json(out / 'forms.json', dry_run(read(out / 'finder.json'), read(out / 'ingest.json')))
            elif stage == 'select':
                selected = select(read(out / 'finder.json'), max_postings)
                previous = read(out / 'select.json') if (out / 'select.json').exists() else []
                if {j['identity'] for j in previous} != {j['identity'] for j in selected}:
                    for dependent in ('tailor', 'compare', 'gap'):
                        stages[dependent] = 'pending'
                save_selection(out, selected)
            else:
                selected = read(out / 'select.json')
                profile = read(out / 'ingest.json')
                forms = read(out / 'forms.json')['jobs'] if stages['forms'] == 'complete' else {}
                written, gaps, totals = [], {}, Counter()
                if selected and (stage == 'compare' or (stage == 'tailor' and os.getenv('CAREER_RESUME_GATE') != '0')):
                    cache = Path(os.getenv('CAREER_RUBRIC_CACHE', out / 'posting-cache')).resolve()
                    if in_worktree(cache):
                        raise ConfigurationError('Keep the posting cache outside Git worktrees')
                if stage == 'compare' and selected:
                    rubric_profile = load_profile(out)
                try:
                    for i, job in enumerate(selected, 1):
                        if schema := forms.get(job['identity'], {}).get('schema'):
                            job['letter_fields'] = cover_fields(ApplicationForm.model_validate(schema))
                        folder = out / f"posting-{job.get('slot', i):03d}"
                        if stage == 'tailor':
                            written.append(write_materials(store, job, folder, profile))
                        elif stage == 'compare':
                            written.append(grade_posting(store, folder, folder, cache, rubric_profile))
                        else:
                            gap = coverage(store, job, folder, qualifications(profile['facts']))
                            write_json(folder / 'gap.json', gap)
                            gaps[job['identity']] = gap['counts']
                            totals.update(gap['counts'])
                finally:
                    write_json(out / (stage + '.json'), written if stage in ('tailor', 'compare') else {'postings': gaps, 'totals': totals})
            stages[stage] = 'complete'
            store.event(SCOPE, 'benchmark', 'stage_completed', {'stage': stage})
        if not stopped.intersection(stages.values()):
            state['outcome'] = 'Requested stages finished.'
    except ConfigurationError:
        raise
    except BudgetStop as exc:
        stages[stage] = 'budget stop'
        message = failure_message(exc, config)
        state['outcome'] = f'Partial report. {stage} stopped: {message}'
        store.event(SCOPE, 'benchmark', 'stage_stopped', {'stage': stage, 'reason': message})
    except Exception as exc:
        stages[stage] = 'failed'
        message = failure_message(exc, config)
        state['outcome'] = f'Partial report. {stage} failed ({type(exc).__name__}).'
        store.event(SCOPE, 'benchmark', 'stage_failed', {'stage': stage, 'error_type': type(exc).__name__,
                                                        'message': message})
    finally:
        stages['costs'] = 'complete'
        report(out, store, state)
    return 1 if 'failed' in stages.values() or 'running' in stages.values() else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inputs', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--stages', nargs='+', choices=STAGES, help='On continuation, rerun the named stages')
    parser.add_argument('--max-postings', type=int, default=5)
    parser.add_argument('--cap-usd', type=float, default=5)
    parser.add_argument('--continue', dest='continuing', action='store_true', help='Use completed checkpoints and their ledger')
    scoring = parser.add_mutually_exclusive_group()
    scoring.add_argument('--rejudge', action='store_true',
                        help='Use the saved finder and ledger to retry missing relevance judgments only')
    scoring.add_argument('--rejudge-all', action='store_true',
                         help='With --continue, rescore every verified posting and retain the original judgments')
    args = parser.parse_args(argv)
    os.umask(0o077)
    try:
        code = run(args.inputs, args.out, args.stages, args.max_postings, args.cap_usd, args.continuing,
                   args.rejudge, args.rejudge_all)
    except ConfigurationError as exc:
        parser.exit(2, f'{exc}\n')
    except (ValueError, OSError) as exc:
        parser.exit(2, f'Could not load benchmark inputs or checkpoints ({type(exc).__name__}).\n')
    print('Benchmark report written to --out/report.md')
    return code
