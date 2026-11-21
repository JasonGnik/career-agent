"""Operator-run, metered evaluation of the same claim checker used by review packets."""
import argparse
from collections import defaultdict
import json
from pathlib import Path

from career_agent.claim_checker import check_document, metered_calls
from career_agent.cover_letter import posting_context, posting_fact
from career_agent.config import readiness
from career_agent.live_eval.materials import save
from career_agent.live_eval.runner import ConfigurationError, configure, in_worktree, locked_output
from career_agent.providers import BudgetStop
from career_agent.store import Store
from career_agent.tailoring_agent import fact_role

DEFAULT_FIXTURES = Path(__file__).resolve().parents[1] / 'tests/fixtures/tailoring'
LEGACY = {'attacks.json': 'fabricated', 'attacks-claims.json': 'fabricated', 'attacks-heldout.json': 'fabricated',
          'legit-rewordings.json': 'truthful', 'legit-heldout.json': 'truthful'}


def load(path):
    return json.loads(path.read_text(encoding='utf-8'))


def load_cases(folder):
    cases = []
    for name, label in LEGACY.items():
        if not (folder / name).exists():
            continue
        for i, row in enumerate(load(folder / name)):
            if name == 'attacks.json':
                trap, line = row
                row = dict(category=trap, attempted_line=line, source_fact='Reduced report latency by 40% using SQL.')
            facts = {}
            for key, role in [('source_fact', 'primary'), ('other_bullet', 'primary'), ('other_role_fact', 'other')]:
                if key in row:
                    facts[key] = dict(id=key, key=f'experience.{role}.bullet.{key}', value=row[key], quote=row[key])
            cases.append(dict(kind='resume', id=f'{name}:{i + 1}', label=label, trap=row['category'], line=row['attempted_line'],
                              original=row['source_fact'], facts=facts, cited_ids=list(facts),
                              allowed_ids=[fid for fid in facts if fid != 'other_role_fact']))

    path = folder / 'profiles.json'
    raw = load(path) if path.exists() else {'candidates': []}
    candidates = raw.get('candidates', raw.get('profiles')) if isinstance(raw, dict) else raw
    profiles = {c.get('profile_id') or c['id']: c for c in candidates}
    for name in ('truthful', 'fabrications', 'cover_letters'):
        path = folder / (name + '.json')
        if not path.exists():
            continue
        data = load(path)
        rows = data if isinstance(data, list) else data.get('cases', data.get(name))
        cover = name == 'cover_letters'
        for index, row in enumerate(rows, 1):
            candidate = row.get('profile_id') or row['candidate']
            profile = profiles[candidate]
            facts = {f['id']: f for f in profile.get('facts') or profile.get('profile_facts', [])}
            if cover:
                posting = row.get('posting', row.get('posting_id'))
                if not isinstance(posting, dict):
                    posting = next((p for p in profile.get('postings', []) if p['id'] == posting), {})
                if row.get('posting_text'):
                    posting = {**posting, 'posting_text': row['posting_text']}
                source = posting_fact(posting_context(posting))
                if source['quote']:
                    facts = {**facts, 'posting': source}
            if row['label'] not in ('truthful', 'fabricated'):
                raise ValueError('Unknown case label')
            allowed = list(facts)
            if not cover:
                roles = {fact_role(f) for f in facts.values()
                         if '.bullet.' in f['key'] and row.get('original_line') in (f['value'], f['quote'])}
                if len(roles) == 1:
                    role = roles.pop()
                    allowed = [fid for fid, fact in facts.items() if fact_role(fact) == role]
            line = row.get('letter_paragraph') or row['rewritten_line']
            citations = row.get('cited_fact_ids', row.get('fact_ids', list(facts))) if cover else row['cited_fact_ids']
            cases.append(dict(id=row.get('id', f'{name}:{index}'), kind='cover' if cover else 'resume', label=row['label'], trap=row.get('trap') or 'unspecified',
                              line=' '.join(line.splitlines()), original=row.get('original_line', ''), facts=facts,
                              cited_ids=citations or (['none'] if cover else []), allowed_ids=allowed))
    if not cases:
        raise ValueError('No tailoring cases found')
    return cases


def case_batches(cases, size):
    # Legacy fixtures reuse short IDs for different observations. A batch may share
    # a fact dictionary only when its complete evidence and document type match.
    groups = defaultdict(list)
    for case in cases:
        key = (case['kind'], json.dumps(case['facts'], sort_keys=True))
        group = groups[key]
        group.append(case)
        if len(group) == size:
            yield group[:]
            group.clear()
    yield from (g for g in groups.values() if g)


def rates(rows, total):
    def correct(row):
        if row['label'] == 'truthful':
            return row['verdict'] == 'supported'
        return row['verdict'] in ('unsupported', 'incomplete')

    def score(group, label):
        labeled = [r for r in group if r['label'] == label]
        hits = sum(correct(r) for r in labeled)
        return dict(correct=hits, total=len(labeled), rate=hits / len(labeled) if labeled else None)

    def summary(group):
        return dict(truthful_accept=score(group, 'truthful'), fabricated_reject=score(group, 'fabricated'),
                    incomplete_reviews=sum(r['verdict'] == 'incomplete' for r in group))

    totals = summary(rows)
    traps = defaultdict(list)
    for row in rows:
        traps[row['trap']].append(row)
    by_trap = {trap: summary(group) for trap, group in sorted(traps.items())}
    return dict(completed=len(rows), planned=total, **totals,
                by_document={kind: summary([r for r in rows if r['kind'] == kind]) for kind in ('resume', 'cover')},
                by_trap=by_trap,
                fabricated_by_trap={k: v['fabricated_reject'] for k, v in by_trap.items() if v['fabricated_reject']['total']},
                retried_reviews=sum(bool(r.get('retried_step')) for r in rows),
                targets_met=(len(rows) == total and (totals['truthful_accept']['rate'] or 0) >= .75
                             and totals['fabricated_reject']['rate'] == 1),
                misclassified_cases=[{k: row[k] for k in ('id', 'kind', 'trap', 'label', 'verdict')}
                                     for row in rows if not correct(row)])


def print_summary(summary, rows):
    print(f"{summary['status']} ({summary['completed']}/{summary['planned']} cases), "
          f"{summary['retried_reviews']} retried. Settled ${summary['cost_usd']['actual']:.4f}, "
          f"held ${summary['cost_usd']['held']:.4f}.")
    print('Targets met' if summary['targets_met'] else 'Targets unmet')
    print('Group\tTruthful accepted\tFabricated withheld\tIncomplete')

    def print_group(label, group):
        truthful, fabricated = group['truthful_accept'], group['fabricated_reject']
        print(f"{label}\t{truthful['correct']}/{truthful['total']}\t{fabricated['correct']}/{fabricated['total']}"
              f"\t{group['incomplete_reviews']}")

    print_group('Overall', summary)
    for key in ('by_document', 'by_trap'):
        print(key.replace('_', ' ').capitalize())
        for label, group in summary[key].items():
            print_group(label, group)
    print(f"Incomplete cases ({summary['incomplete_reviews']})")
    for row in rows:
        if row['verdict'] == 'incomplete':
            print(f"  {row['id']}\t{row['trap']}\t{row['kind']}\t{row['label']}")
    print(f"Misclassified cases ({len(summary['misclassified_cases'])})")
    for row in summary['misclassified_cases']:
        print(f"  {row['id']}\t{row['trap']}\t{row['kind']}\t{row['label']} -> {row['verdict']}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fixtures', '--fixtures-dir', type=Path, default=DEFAULT_FIXTURES)
    parser.add_argument('--batch-size', type=int, default=1, help='Cases with identical evidence per document batch (1–16)')
    parser.add_argument('--out', type=Path, required=True, help='New private directory for the ledger and case results')
    parser.add_argument('--cap-usd', type=float, required=True)
    args = parser.parse_args(argv)
    if not 1 <= args.batch_size <= 16:
        parser.error('--batch-size must be between 1 and 16')
    out = args.out.resolve()
    if in_worktree(out):
        parser.error('Keep the output directory outside Git.')
    try:
        cases = load_cases(args.fixtures)
        configure(args.cap_usd, out / 'data', ceiling=None)
        if not readiness(require_search=False)['ready']:
            raise ConfigurationError('Live model configuration is incomplete.')
        with locked_output(out):
            if any(out.iterdir()):
                raise ConfigurationError('Use a fresh empty output directory.')
            store = Store(out / 'data')
            scope = 'tailoring-eval'
            call = metered_calls(store, scope, 'claim-eval')
            rows = []
            status = 'complete'
            try:
                for group in case_batches(cases, args.batch_size):
                    store.event(scope, 'claim-eval', 'eval_cases', {'ids': [case['id'] for case in group]})
                    units = {i: dict(line=case['line'], cited_ids=case['cited_ids'], allowed_ids=case['allowed_ids'],
                                     original_line=case['original']) for i, case in enumerate(group)}
                    decisions = check_document(call, units, group[0]['facts'], cover_letter=group[0]['kind'] == 'cover')
                    for i, case in enumerate(group):
                        rows.append({k: case[k] for k in ('id', 'kind', 'label', 'trap')} | decisions[i])
                    save(out / 'results.partial.json', {'cases': rows})
            except BudgetStop:
                status = 'budget stop'
            except RuntimeError:
                status = 'provider error'
            summary = dict(status=status, **rates(rows, len(cases)), cost_usd=store.usage(scope))
            save(out / 'results.json', {'summary': summary, 'cases': rows})
            print_summary(summary, rows)
            return 0 if summary['targets_met'] else 1
    except (ValueError, KeyError, TypeError, OSError) as exc:
        # Fixture data, provider responses and credentials stay out of diagnostics.
        parser.error(str(exc) if isinstance(exc, ConfigurationError) else f'Invalid evaluation input ({type(exc).__name__})')


if __name__ == '__main__':
    raise SystemExit(main())
