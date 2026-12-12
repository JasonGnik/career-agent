"""Replay saved postings against their original scoped facts and one shared, capped ledger."""
import argparse
from collections import Counter
from hashlib import sha256
import os
from pathlib import Path
import sqlite3

from career_agent.ats_schema import ApplicationForm
from career_agent.cover_letter import cover_fields
from career_agent.job_identity import canonical_posting
from career_agent.live_eval import SCOPE
from career_agent.file_io import write_json
from career_agent.live_eval.materials import ingest, read_bytes, revert_reasons, write_materials
from career_agent.live_eval.projection import application_forecast
from career_agent.live_eval.report import read
from career_agent.live_eval.runner import (
    ConfigurationError, configure, paid_readiness, in_worktree, input_documents, locked_output, preferred_samples, private_paths,
)
from career_agent.providers import BudgetStop
from career_agent.profile_facts import recover_printed_skills
from career_agent.profile_import import read_document
from career_agent.store import Store

# JSON syntax is valid YAML and keeps the experiment free of an extra parser dependency.
CONFIGS = read(Path(__file__).with_suffix('.yaml'))


def saved_profile(run, inputs, store):
    resumes, samples = input_documents(inputs)
    if len(resumes) != 1:
        raise ConfigurationError('Use the original resume in --inputs.')
    content = read_bytes(resumes[0])
    digest = sha256(content).hexdigest()
    path = run / 'data/application.db'
    if not path.is_file():
        raise ConfigurationError('Missing saved data/application.db.')
    # Copy only the scoped fact ledger and source withdrawal metadata. Historical charges
    # and already-generated documents must not be counted as part of the experiment.
    with store.db() as db:
        db.execute('ATTACH DATABASE ? AS original', (path.resolve().as_uri() + '?mode=ro',))
        db.execute('BEGIN')
        record = db.execute("""SELECT id, json_extract(payload,'$.withdrawn_fact_ids') FROM original.records
            WHERE scope=? AND kind='document' AND json_extract(payload,'$.original_file.sha256')=?
            ORDER BY created_at DESC LIMIT 1""", (SCOPE, digest)).fetchone()
        if not record:
            raise ConfigurationError('Resume hash does not match a saved live-eval document.')
        db.execute("""INSERT INTO records SELECT scope,kind,id,json_object('withdrawn_fact_ids',
            json(COALESCE(json_extract(payload,'$.withdrawn_fact_ids'),'[]'))),created_at
            FROM original.records WHERE scope=? AND kind='document' AND id=?""", (SCOPE, record[0]))
        db.execute('INSERT INTO profile_facts SELECT * FROM original.profile_facts WHERE scope=? ORDER BY rowid', (SCOPE,))
        recover_printed_skills(db, SCOPE, record[0], read_document(content, resumes[0].name, 'resume'))
    profile = ingest(store, None, samples, preferred_samples(inputs, samples))
    profile.update(document={'id': record[0]}, warnings=[s for s in profile['warnings'] if not s.startswith('Resume missing.')])
    if not profile['fact_count'] or profile['warnings']:
        raise ConfigurationError('Missing saved facts or unreadable voice samples.')
    return profile


def run_matrix(args):
    inputs, out = private_paths(args.inputs, args.out)
    run = args.run.resolve()
    if in_worktree(run) or run.is_relative_to(out) or out.is_relative_to(run):
        raise ConfigurationError('Use separate private previous-run and output directories.')
    names = args.configs.split(',')
    if len(names) != len(set(names)) or set(names) - CONFIGS.keys():
        raise ConfigurationError('Choose distinct names from cost_matrix.yaml.')
    if args.max_postings is not None and args.max_postings < 1:
        raise ConfigurationError('--max-postings must be positive.')
    paths = sorted(run.glob('posting-[0-9]*/posting.json'))[:args.max_postings]
    forms = read(run / 'forms.json')['jobs'] if (run / 'forms.json').exists() else {}
    jobs = []
    seen = set()
    for path in paths:
        job = read(path)
        identity = job.get('identity') or canonical_posting(job.get('url'))
        if not identity or identity in seen or not isinstance(job.get('description'), str):
            raise ConfigurationError('Missing or duplicate posting identity or description.')
        job['identity'] = identity
        job.setdefault('id', identity)
        if schema := forms.get(identity, {}).get('schema'):
            job['letter_fields'] = cover_fields(ApplicationForm.model_validate(schema))
        seen.add(identity)
        jobs.append((path.parent, job))
    if not jobs:
        raise ConfigurationError('No saved posting directories found.')
    if not args.forecast_only:
        total, per_run = configure(args.cap_usd, out / 'data', ceiling=None)
        if (os.getenv('CAREER_RESUME_GATE') != '0' and os.getenv('CAREER_RUBRIC_CACHE') and
                in_worktree(Path(os.environ['CAREER_RUBRIC_CACHE']).resolve())):
            raise ConfigurationError('Keep the posting cache outside Git worktrees')
        if not paid_readiness(require_search=False)['ready']:
            raise ConfigurationError('Incomplete Anthropic configuration.')
    with locked_output(out):
        if any(out.iterdir()):
            raise ConfigurationError('Use a fresh empty --out directory.')
        store = Store(out / 'data')
        profile = saved_profile(run, inputs, store)
        base_config = dict(CAREER_INPUT_USD_PER_MTOK=os.getenv('CAREER_INPUT_USD_PER_MTOK') or '.10',
                           CAREER_OUTPUT_USD_PER_MTOK=os.getenv('CAREER_OUTPUT_USD_PER_MTOK') or '.50')
        forecasts, models = {}, {}
        for name in names:
            writer, checker = CONFIGS[name]['writer'], CONFIGS[name]['checker']
            models[name] = dict(CAREER_TAILOR_MODEL=writer, CAREER_COVER_MODEL=CONFIGS[name].get('cover_writer', writer), CAREER_CHECK_MODEL=checker, CAREER_RECHECK_MODEL=checker)
            forecasts[name] = {folder.name: application_forecast(base_config | models[name], profile, len(job['description']))
                               for folder, job in jobs}
        amounts = [sum(s['usd'] for s in stages.values()) for group in forecasts.values() for stages in group.values()]
        for name, group in forecasts.items():
            usd = sum(s['usd'] for stages in group.values() for s in stages.values())
            print(f'{name}: projected ${usd:.4f} for {len(group)} applications (${usd / len(group):.4f}/app).', flush=True)
        print(f'Matrix forecast ${sum(amounts):.4f}.', flush=True)
        write_json(out / 'forecast.json', forecasts)
        if args.forecast_only:
            return 0
        run_caps = {name: min(per_run, .10) if name == 'haiku-all' else per_run for name in names}
        if sum(amounts) > total or any(sum(s['usd'] for s in stages.values()) > run_caps[name]
                                       for name, group in forecasts.items() for stages in group.values()):
            raise ConfigurationError('Forecast exceeds the total or per-application run cap. No generation sent.')
        results, comparisons = {}, {}
        for name in names:
            os.environ.update(models[name])
            os.environ['CAREER_RUN_CAP_USD'] = str(run_caps[name])
            dest = out / name
            dest.mkdir(mode=0o700)
            write_json(dest / 'ingest.json', profile)
            results[name] = {}
            baseline_reasons, reasons = Counter(), Counter()
            for source, job in jobs:
                folder = dest / source.name
                folder.mkdir(mode=0o700)
                write_json(folder / 'posting.json', job)
                if (source / 'requirements.json').is_file():
                    write_json(folder / 'requirements.json', read(source / 'requirements.json'))
                rid = f'{name}-{source.name}'
                prior = source / 'resume.json'
                baseline_reverts = revert_reasons(read(prior)) if prior.exists() else None
                outcome = {}
                status = 'interrupted'
                try:
                    material = write_materials(store, job, folder, profile, run_id=rid)
                    baseline_reasons.update(row['reason'] for row in baseline_reverts or [])
                    reasons.update(row['reason'] for row in material['reverts'])
                    outcome = dict(cover_flags=material['cover_flags'], baseline_reverts=baseline_reverts, reverts=material['reverts'],
                                   changes=material['changes'], cover_words=len((folder / 'cover.txt').read_text().split()))
                    if not (folder / 'requirements.json').exists():
                        mapped = read(folder / 'resume.json')['requirement_map']
                        write_json(folder / 'requirements.json', dict(quotes=[r['quote'] for r in mapped['requirements']]))
                    status = 'complete'
                finally:
                    cost = store.run_cost(SCOPE, rid)
                    results[name][folder.name] = dict(identity=job['identity'], status=status, run_id=rid, **outcome, **cost)
                    write_json(dest / 'costs.json', results[name])
                    write_json(out / 'costs.json', results)
            applications = list(results[name].values())
            # A gate failure may still ship the base while its provider charge is held.
            committed = [a['estimated_usd'] + a['reserved_usd'] for a in applications]
            usd = sum(committed)
            comparisons[name] = dict(applications=len(applications), mean_usd=usd / len(applications),
                max_usd=max(committed), held_usd=sum(a['reserved_usd'] for a in applications),
                within_target=sum(amount <= .10 for amount in committed),
                baseline_revert_reasons=baseline_reasons.most_common(), revert_reasons=reasons.most_common())
            write_json(out / 'summary.json', comparisons)
            print(f"{name}: committed ${usd / len(applications):.4f}/app; "
                  f"{comparisons[name]['within_target']}/{len(applications)} at or below $0.10.", flush=True)
        return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ('run', 'inputs', 'out'):
        parser.add_argument('--' + field, required=True, type=Path)
    parser.add_argument('--configs', default='haiku-all')
    parser.add_argument('--max-postings', type=int)
    parser.add_argument('--cap-usd', type=float, default=10)
    parser.add_argument('--forecast-only', action='store_true')
    args = parser.parse_args(argv)
    os.umask(0o077)
    try:
        return run_matrix(args)
    except (ConfigurationError, BudgetStop) as exc:
        parser.exit(2, f'{exc}\n')
    except (OSError, sqlite3.Error, ValueError, KeyError, RuntimeError) as exc:
        parser.exit(1, f'Matrix stopped ({type(exc).__name__}). Inspect the private output and ledger.\n')


if __name__ == '__main__':
    raise SystemExit(main())
