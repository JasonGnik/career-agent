"""Reconcile trace usage with the isolated charge ledger, including outstanding reservations."""
import json
from collections import Counter

from ..relevance import QUEUE_TIERS, TIERS
from . import SCOPE
from .finder import ARMS
from ..file_io import write_json
from .materials import table
from .metrics import (source_metrics, tier_counts, discovery_sections, form_sections, weak_points)
from .rubric_stage import score_text, write_report
from ..rubrics.catalog import RUBRIC


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def aggregate(events, charges, selected, cap):
    def empty():
        return dict(input_tokens=0, cache_creation_input_tokens=0, cache_read_input_tokens=0, output_tokens=0, usd=0., held_usd=0.)
    stages = {k: empty() for k in ('ingest', 'finder', 'forms', 'select', 'tailor', 'cover', 'llm_resume', 'llm_cover', 'quality', 'gap', 'costs')}
    apps = {job['identity']: empty() for job in selected}
    posting_stages = {}
    arms = dict.fromkeys(ARMS, 0.)
    sources = {}
    unallocated = 0.
    total = empty()
    units, by_charge = {}, {}
    charged_ids = set()

    def add(unit, values):
        nonlocal unallocated
        stage = stages.setdefault(unit['stage'], empty())
        buckets = [total, stage]
        if unit.get('posting'):
            posting = unit['posting']
            buckets.append(apps.setdefault(posting, empty()))
            buckets.append(posting_stages.setdefault(posting, {}).setdefault(unit['stage'], empty()))
        for bucket in buckets:
            for name, amount in values.items():
                bucket[name] += amount
        usd = values.get('usd', 0.)
        origin = unit.get('sources', [])
        if origin:
            for source in origin:
                share = usd / len(origin)
                sources[source] = sources.get(source, 0.) + share
                arms['tavily' if source.startswith('Tavily ') else 'boards'] += share
        elif unit['stage'] == 'finder':
            unallocated += usd
            for arm in unit.get('arms', []):
                arms[arm] += usd / len(unit['arms'])

    for event in events:
        kind, rid, data = event['kind'], event['run_id'], event['payload']
        if kind == 'eval_unit':
            units[rid] = data
        elif kind == 'profile_import_started':
            units[rid] = {'stage': 'ingest'}
        unit = units.get(rid, {'stage': 'unattributed'})
        if charge := data.get('charge_id'):
            by_charge[charge] = unit
        if kind in ('usage', 'search_usage'):
            add(unit, dict(input_tokens=data.get('input_tokens', 0), output_tokens=data.get('output_tokens', 0),
                           cache_creation_input_tokens=data.get('cache_creation_input_tokens', 0),
                           cache_read_input_tokens=data.get('cache_read_input_tokens', 0),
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
    return dict(stages=stages, source_usd=sources, unallocated_finder_usd=unallocated, per_posting=apps, per_posting_stages=posting_stages, arms_usd=arms, total=total, committed_usd=committed,
                cap_usd=cap, remaining_usd=cap-committed,
                finder_usd_per_selected=stages['finder']['usd'] / len(selected) if selected else None)


def rejudge_sections(finder, discovery):
    previous = finder['judgments_v1']
    current = finder['judgments']
    comparable = current.keys() & previous.keys() & finder['verified'].keys()
    def previously_relevant(row):
        return row['tier'] in QUEUE_TIERS if 'tier' in row else row['score'] >= 2
    lost = [current[k] for k in sorted(comparable) if previously_relevant(previous[k]) and current[k].get('tier') == 'out']
    reasons = [(row.get('reason_group') or row['reason'], row['reason']) for row in lost]
    groups = Counter(group for group, _ in reasons)
    examples = dict(reasons)
    sections = ['### Relevance after rejudging',
                table(['Seniority preference', 'Value'], [
                    ('Candidate level', finder['targets']['candidate_level'] or 'Unspecified'),
                    ('Excluded levels', ', '.join(finder['targets']['exclude_levels']) or 'None')]),
                f'{len(lost)} moved from relevant to not relevant among {len(comparable)} postings with both scores. '
                f"{sum(current.get(k, {}).get('tier') not in TIERS for k in finder['verified'])} verified postings still need a current score."]
    columns = (*TIERS, 'score_only', 'unjudged')
    count_rows = [('All unique', tier_counts(previous, finder['verified']), tier_counts(current, finder['verified']))]
    count_rows.extend((source, row['previous_tier_counts'], row['tier_counts'])
                      for source, row in discovery['sources'].items())
    sections.append(table(['Source', 'Judgment', 'Fit', 'Stretch', 'Out', 'Score only', 'Unjudged'],
                          ([name, version, *[counts[c] for c in columns]] for name, before, after in count_rows
                           for version, counts in [('Baseline', before), ('Current', after)])))
    if groups:
        sections.append(table(['Top reasons for the drop', 'Postings', 'Example judge explanation'],
                              [(key, count, examples[key]) for key, count in groups.most_common(5)]))
    return sections


def report(out, store, state):
    with store.db() as db:
        events = [{**dict(r), 'payload': json.loads(r['payload'])} for r in
                  db.execute('SELECT * FROM events WHERE scope=? ORDER BY id', (SCOPE,))]
        charges = [dict(r) for r in db.execute('SELECT * FROM charges WHERE scope=? ORDER BY rowid', (SCOPE,))]
    write_json(out / 'trace.json', {'events': events, 'charges': charges})
    def artifact(stage, default):
        file = out / (stage + '.json')
        if stage in ('tailor', 'compare', 'gap') and state['stages'][stage] == 'pending':
            return default
        return read(file) if file.exists() else default
    selected = artifact('select', []) if state['stages']['select'] != 'pending' else []
    costs = aggregate(events, charges, selected, state['cap_usd'])
    verified = len(artifact('finder', {}).get('verified', {}))
    costs['finder_usd_per_verified_job'] = costs['stages']['finder']['usd'] / verified if verified else None
    write_json(out / 'costs.json', costs)
    parts = ['# Career Agent live evaluation', state['outcome'], f"Started {state['started_at']}.",
             table(['Targets', 'Values'], [(k.title(), ', '.join(state['targets'][k])) for k in ('roles', 'locations')]),
             *state['notes'],
             table(['Stage', 'Status'], state['stages'].items())]
    failures = [e['payload'] for e in events if e['kind'] == 'stage_failed']
    if failures:
        parts.append('## Stage failures')
        for failure in failures:
            # Render untrusted diagnostics as literal text, including Markdown links and HTML.
            parts.append(f"    {failure['stage']} ({failure['error_type']})  {failure.get('message', '')}".rstrip())
    profile = artifact('ingest', {})
    if profile:
        parts.extend(['## Profile import', f"{profile['fact_count']} stored observations. "
                      f"{len(profile['voice_samples'])} voice samples available to the cover writer and rubric grader.",
                      table(['Fact kind', 'Count'], profile['by_kind'].items()),
                      *profile['warnings'], *profile['errors']])
    finder = artifact('finder', {})
    parts.append('## Goal 1 · Find a plethora of matching jobs')
    discovery = source_metrics(finder, costs) if finder else {}
    if verified:
        parts.append(f"Finder cost per verified job: ${costs['finder_usd_per_verified_job']:.6f} ({verified} unique jobs).")
    if finder:
        parts.extend(discovery_sections(discovery))
        if 'judgments_v1' in finder:
            parts.extend(rejudge_sections(finder, discovery))
        parts.extend(['### Discovery arms',
                      table(['Arm', 'Found', 'Unique', 'Duplicates', 'Real + open', 'Judged', 'Relevant', 'USD'],
                            ([a, *[m[k] for k in ('found', 'unique', 'duplicates', 'real_open', 'judged', 'relevant')],
                              f"{costs['arms_usd'][a]:.6f}"] for a, m in finder['arms'].items())),
                      f"Overlap: {len(finder['overlap'])} canonical identities. "
                      "The finder JSON retains titles, locations, source URLs, verification and judge reasons."])
        if 'boards_auto_added' in finder:
            parts.append(f"Boards auto-added this run: {len(finder['boards_auto_added'])}. "
                         f"Unique jobs found via auto-added boards: {finder['jobs_via_auto_added_boards']}.")
        if finder['linkedin']['identified']:
            parts.append(f"LinkedIn index: {finder['linkedin']['identified']} identified, "
                         f"{finder['linkedin']['resolved']} resolved to a board.")
        decisions = {}
        for hits in finder['observations'].values():
            for hit in hits:
                identity = hit['identity']
                job = finder['verified'].get(identity, hit['observed'])
                judgment = finder['judgments'].get(identity, {})
                decisions[identity] = [job['title'], job['company'], job['location'], job['url'],
                                       judgment.get('tier', '—'), judgment.get('score', '—'), ', '.join(judgment.get('stretch_evidence', [])),
                                       ' · '.join(judgment.get('gaps', [])), judgment.get('reason', hit['verification'])]
        parts.extend(['### Human relevance review',
                      table(['Title', 'Employer', 'Location', 'URL', 'Tier', 'Score', 'Overlap fact IDs', 'Main gaps', 'Judge reason or verification status'],
                            decisions.values())])
        if finder['errors']:
            parts.append(table(['Board / query / posting', 'Problem'], (
                [e.get('board') or e.get('query') or e.get('identity') or e.get('origin'), e['reason']]
                for e in finder['errors'])))
    if not finder:
        parts.append('Finder has no observations yet.')
    forms = artifact('forms', {})
    parts.append('## Goal 2 · Apply seamlessly (dry run only)')
    if forms and finder:
        relevant = {key for key, score in finder['judgments'].items() if score.get('tier') in QUEUE_TIERS and key in finder['verified']}
        unmeasured = len(relevant - forms['jobs'].keys())
        if unmeasured:
            parts.append(f'The saved form measurements omit {unmeasured} newly relevant posting(s).')
        if forms['jobs'].keys() - relevant:
            parts.append('The saved form measurements include postings outside the current relevant set. '
                         'Refresh them with `--continue --stages forms`.')
    parts.extend(form_sections(forms) if forms else ['Form coverage has not been measured.'])
    parts.append('## Goal 3 · Writing rubric')
    pairs = artifact('compare', [])
    # Older compare checkpoints contain a different instrument and cannot be converted.
    current = [r for r in pairs if r.get('version') in {'rubric.v1', RUBRIC}]
    writing = [{'posting': r['identity'], 'document': name, 'version': r['version'], 'score': score_text(doc),
                'earned': doc.get('earned'), 'possible': doc.get('possible'), 'grading_usd': doc.get('cost_usd', 0.)}
               for r in current for name, doc in r['documents'].items()]
    if current:
        write_report(out, current, store.usage(SCOPE))
        parts.extend([table(['Posting', 'Document', 'Rubric', 'Earned/possible (%)', 'Grading USD'],
                            ([r['posting'], r['document'], r['version'], r['score'], f"{r['grading_usd']:.6f}"] for r in writing)),
                      'See [rubric-report.md](rubric-report.md) for verdicts, evidence and weighted points.'])
    else:
        parts.append('No additive rubric grades for this selection. Run the compare stage to grade its documents.')
    if selected:
        parts.extend(['### Selected postings', table(['Posting', 'Employer', 'Title', 'Location', 'Tier', 'Score', 'Judge reason', 'Source URL'],
                     ([j.get('slot', i), j['company'], j['title'], j['location'], j.get('fit_tier', 'Score only'), j['judgment']['score'], j['judgment']['reason'], j['url']]
                      for i, j in enumerate(selected, 1)))])
    tailoring = artifact('tailor', [])
    if tailoring:
        parts.extend(['### Packet writing checks', table(['Posting directory', 'Reworded', 'Resume flags', 'Letter flags', 'Writing USD/app'],
                      ([w['folder'], w['changes']['reworded'], len(w['resume_flags']), len(w['cover_flags']),
                        f"{w['cost_usd']:.6f}" if 'cost_usd' in w else '—']
                       for w in tailoring))])
    gaps = artifact('gap', {})
    if gaps:
        keys = ('A', 'B', 'C', 'unverified')
        rows = [[k, *(g[i] for i in keys)] for k, g in gaps['postings'].items()]
        rows.append(['Total', *(gaps['totals'].get(i, 0) for i in keys)])
        parts.extend(['### Final resume requirement coverage', table(['Posting', 'A • lacking evidence', 'B • undersold',
                      'C • covered', 'Citation errors'], rows)])
    def cost_rows(items):
        return ([k, v['input_tokens'], v['cache_creation_input_tokens'], v['cache_read_input_tokens'], v['output_tokens'], f"{v['usd']:.6f}", f"{v['held_usd']:.6f}"]
                for k, v in items)
    headings = ['Stage', 'Uncached input', 'Cache write', 'Cache read', 'Output tokens', 'Estimated USD', 'Held USD']
    parts.extend(['## Costs', table(headings, cost_rows([*costs['stages'].items(), ('Total', costs['total'])])),
                  f"Committed ${costs['committed_usd']:.6f} of ${costs['cap_usd']:.6f}."])
    if selected:
        parts.extend(['### Per posting', table(['Posting', *headings[1:]], cost_rows(costs['per_posting'].items())),
                      f"Finder spend allocated separately: ${costs['finder_usd_per_selected']:.6f} per selected posting."])
    if state.get('forecasts'):
        parts.extend(['### Spend forecasts', table(['Remaining paid stages', 'Projected USD', 'Remaining USD'],
                     [(', '.join(f['stages']), f"{f['projected_usd']:.5f}", f"{f['remaining_usd']:.5f}")
                      for f in state['forecasts']])])
    notes = weak_points(discovery, forms, costs, len(selected))
    parts.extend(["## What I'd change", *(notes or ['More measurements are needed.']), 'Operator notes: __________'])
    write_json(out / 'goals.json', {'discovery': discovery, 'writing': writing, 'weak_points': notes})
    (out / 'report.md').write_text('\n\n'.join(parts) + '\n', encoding='utf-8')
    write_json(out / 'run.json', state)
