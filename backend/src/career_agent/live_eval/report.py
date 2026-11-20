"""Reconcile trace usage with the isolated charge ledger, including outstanding reservations."""
import json

from .finder import ARMS, SCOPE
from .materials import save, table


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def aggregate(events, charges, selected, cap):
    def empty():
        return dict(input_tokens=0, output_tokens=0, usd=0., held_usd=0.)
    stages = {k: empty() for k in ('ingest', 'finder', 'select', 'tailor', 'cover', 'gap', 'costs')}
    apps = {job['identity']: empty() for job in selected}
    arms = dict.fromkeys(ARMS, 0.)
    total = empty()
    units, by_charge = {}, {}
    charged_ids = set()

    def add(unit, values):
        stage = stages.setdefault(unit['stage'], empty())
        buckets = [total, stage]
        if unit.get('posting'):
            buckets.append(apps.setdefault(unit['posting'], empty()))
        for bucket in buckets:
            for name, amount in values.items():
                bucket[name] += amount
        for arm in unit.get('arms', []):
            arms[arm] += values.get('usd', 0) / len(unit['arms'])

    for event in events:
        kind, rid, data = event['kind'], event['run_id'], event['payload']
        if kind == 'eval_unit':
            units[rid] = data
        unit = units.get(rid, {'stage': 'unattributed'})
        if charge := data.get('charge_id'):
            by_charge[charge] = unit
        if kind in ('usage', 'search_usage'):
            add(unit, dict(input_tokens=data.get('input_tokens', 0), output_tokens=data.get('output_tokens', 0),
                           usd=data['estimated_usd']))
            charged_ids.add(charge)
    for charge in charges:
        unit = by_charge.get(charge['id'], {'stage': 'unattributed'})
        if charge['actual'] is None:
            add(unit, {'held_usd': charge['reserved']})
        elif charge['id'] not in charged_ids:
            # A process may have stopped after settlement and before writing its usage event.
            add(unit, {'usd': charge['actual']})
    committed = total['usd'] + total['held_usd']
    return dict(stages=stages, per_posting=apps, arms_usd=arms, total=total, committed_usd=committed,
                cap_usd=cap, remaining_usd=cap-committed,
                finder_usd_per_selected=stages['finder']['usd'] / len(selected) if selected else None)


def report(out, store, state):
    with store.db() as db:
        events = [{**dict(r), 'payload': json.loads(r['payload'])} for r in
                  db.execute('SELECT * FROM events WHERE scope=? ORDER BY id', (SCOPE,))]
        charges = [dict(r) for r in db.execute('SELECT * FROM charges WHERE scope=? ORDER BY rowid', (SCOPE,))]
    save(out / 'trace.json', {'events': events, 'charges': charges})
    def artifact(stage, default):
        file = out / (stage + '.json')
        return read(file) if file.exists() else default
    selected = artifact('select', [])
    costs = aggregate(events, charges, selected, state['cap_usd'])
    save(out / 'costs.json', costs)
    parts = ['# Career Agent live evaluation', state['outcome'], f"Started {state['started_at']}.",
             table(['Targets', 'Values'], [(k.title(), ', '.join(state['targets'][k])) for k in ('roles', 'locations')]),
             *state['notes'],
             table(['Stage', 'Status'], state['stages'].items())]
    profile = artifact('ingest', {})
    if profile:
        parts.extend(['## Profile import', f"{profile['fact_count']} stored observations. "
                      f"{len(profile['voice_samples'])} voice samples available only to the cover writer.",
                      table(['Fact kind', 'Count'], profile['by_kind'].items()),
                      *profile['warnings'], *profile['errors']])
    finder = artifact('finder', {})
    if finder:
        parts.extend(['## Finder benchmark',
                      table(['Arm', 'Found', 'Unique', 'Duplicates', 'Real + open', 'Judged', 'Relevant', 'USD'],
                            ([a, *[m[k] for k in ('found', 'unique', 'duplicates', 'real_open', 'judged', 'relevant')],
                              f"{costs['arms_usd'][a]:.6f}"] for a, m in finder['arms'].items())),
                      f"Overlap: {len(finder['overlap'])} canonical identities. "
                      f"LinkedIn index: {finder['linkedin']['identified']} identified, "
                      f"{finder['linkedin']['resolved']} resolved to a board. "
                      "The finder JSON retains titles, locations, source URLs, verification and judge reasons."])
        if finder['errors']:
            parts.append(table(['Board / query / posting', 'Problem'], (
                [e.get('board') or e.get('query') or e.get('identity') or e.get('origin'), e['reason']]
                for e in finder['errors'])))
    if selected:
        parts.extend(['## Selected postings', table(['Posting', 'Employer', 'Title', 'Location', 'Score', 'Judge reason', 'Source URL'],
                     ([i, j['company'], j['title'], j['location'], j['judgment']['score'], j['judgment']['reason'], j['url']]
                      for i, j in enumerate(selected, 1)))])
    tailoring = artifact('tailor', [])
    if tailoring:
        parts.extend(['## Writing', table(['Posting directory', 'Reworded', 'Resume flags', 'Letter flags'],
                      ([w['folder'], w['changes']['reworded'], len(w['resume_flags']), len(w['cover_flags'])]
                       for w in tailoring))])
    gaps = artifact('gap', {})
    if gaps:
        keys = ('A', 'B', 'C', 'unverified')
        rows = [[k, *(g[i] for i in keys)] for k, g in gaps['postings'].items()]
        rows.append(['Total', *(gaps['totals'].get(i, 0) for i in keys)])
        parts.extend(['## Requirement coverage', table(['Posting', 'A • lacking evidence', 'B • undersold',
                      'C • covered', 'Citation errors'], rows)])
    def cost_rows(items):
        return ([k, v['input_tokens'], v['output_tokens'], f"{v['usd']:.6f}", f"{v['held_usd']:.6f}"]
                for k, v in items)
    headings = ['Stage', 'Input tokens', 'Output tokens', 'Estimated USD', 'Held USD']
    parts.extend(['## Costs', table(headings, cost_rows([*costs['stages'].items(), ('Total', costs['total'])])),
                  f"Committed ${costs['committed_usd']:.6f} of ${costs['cap_usd']:.6f}."])
    if selected:
        parts.extend(['### Per posting', table(['Posting', *headings[1:]], cost_rows(costs['per_posting'].items())),
                      f"Finder spend allocated separately: ${costs['finder_usd_per_selected']:.6f} per selected posting."])
    (out / 'report.md').write_text('\n\n'.join(parts) + '\n', encoding='utf-8')
    save(out / 'run.json', state)
