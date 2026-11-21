"""Operator-run, metered evaluation of the same claim checker used by review packets."""
import argparse
from collections import Counter, defaultdict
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
    categories = defaultdict(Counter)
    for row in rows:
        if row['label'] == 'fabricated':
            categories[row['trap']][row['verdict']] += 1

    def score(group, correct):
        return dict(correct=correct, total=group, rate=correct / group if group else None)

    def overall(label, *verdicts, kind=None):
        group = [row for row in rows if row['label'] == label and (kind is None or row['kind'] == kind)]
        return score(len(group), sum(row['verdict'] in verdicts for row in group))

    truthful = overall('truthful', 'supported')
    fabricated = overall('fabricated', 'unsupported', 'incomplete')
    return dict(completed=len(rows), planned=total, truthful_accept=truthful, fabricated_reject=fabricated,
                by_document={kind: dict(truthful_accept=overall('truthful', 'supported', kind=kind),
                                        fabricated_reject=overall('fabricated', 'unsupported', 'incomplete', kind=kind))
                             for kind in ('resume', 'cover')},
                fabricated_by_trap={k: score(c.total(), c['unsupported'] + c['incomplete']) for k, c in sorted(categories.items())},
                retried_reviews=sum(bool(r.get('retried_step')) for r in rows),
                incomplete_reviews=sum(r['verdict'] == 'incomplete' for r in rows),
                targets_met=(len(rows) == total and truthful['rate'] is not None and truthful['rate'] >= .75
                             and fabricated['rate'] == 1))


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
            print(json.dumps(summary, indent=2))
            return 0 if summary['targets_met'] else 1
    except (ValueError, KeyError, TypeError, OSError) as exc:
        # Fixture data, provider responses and credentials stay out of diagnostics.
        parser.error(str(exc) if isinstance(exc, ConfigurationError) else f'Invalid evaluation input ({type(exc).__name__})')


if __name__ == '__main__':
    raise SystemExit(main())
