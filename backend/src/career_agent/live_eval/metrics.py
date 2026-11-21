"""Goal-level measurements derived from observations, judgments, and attributed usage."""
from collections import Counter, defaultdict
from itertools import combinations

from ..relevance import TIERS
from .comparison import LETTER_METRICS, METRICS
from .finder import observation_source
from .materials import table


def ratio(a, b):
    return a / b if b else None


def pct(value):
    return '—' if value is None else f'{value:.1%}'


def number(value, places=3):
    return '—' if value is None else f'{value:.{places}f}'


def tier_counts(judgments, identities):
    counts = dict.fromkeys((*TIERS, 'score_only', 'unjudged'), 0)
    for key in identities:
        judgment = judgments.get(key)
        tier = judgment.get('tier', 'score_only') if judgment else 'unjudged'
        counts[tier] += 1
    return counts


def source_metrics(finder, costs):
    groups = defaultdict(list)
    scans = Counter(b.get('source', f"{b['ats']}/{b['board']}") for b in finder['boards'])
    scans.update('Tavily LinkedIn identify' if q['domains'] == ['linkedin.com'] else 'Tavily ATS'
                 for q in finder['queries'])
    for arm, hits in finder['observations'].items():
        for hit in hits:
            groups[observation_source(arm, hit)].append(hit['identity'])
    identities = {s: set(groups[s]) for s in scans}
    overlaps = [{'sources': [a, b], 'identities': sorted(identities[a] & identities[b])}
                for a, b in combinations(scans, 2) if identities[a] & identities[b]]
    rows = {}
    for source, calls in scans.items():
        keys = identities[source]
        counts = tier_counts(finder['judgments'], keys & finder['verified'].keys())
        relevant = counts['fit'] + counts['stretch']
        judged = relevant + counts['out']
        # Historical traces without source annotations cannot reconstruct a per-source bill.
        usd = None if costs['unallocated_finder_usd'] else costs['source_usd'].get(source, 0.)
        rows[source] = dict(calls=calls, found=len(groups[source]), unique=len(keys),
                            open=len(keys & finder['verified'].keys()), judged=judged, relevant=relevant, tier_counts=counts,
                            relevance_rate=ratio(relevant, judged), relevant_share_of_unique=ratio(relevant, len(keys)), usd=usd,
                            usd_per_relevant=ratio(usd, relevant) if usd is not None else None,
                            relevant_per_usd=ratio(relevant, usd), relevant_per_lookup=relevant/calls)
        if 'judgments_v1' in finder:
            rows[source]['previous_tier_counts'] = tier_counts(finder['judgments_v1'], keys & finder['verified'].keys())
    return {'sources': rows, 'overlaps': overlaps}


def discovery_sections(metrics):
    sources = metrics['sources']
    ranked = sorted(sources.items(), key=lambda kv: -kv[1]['relevant_per_lookup'])
    return [table(['Source', 'Queries / boards', 'Found', 'Unique', 'Open', 'Judged', 'Fit', 'Stretch', 'Out', 'Score only', 'Relevant',
                   'Relevant / judged', 'Relevant / unique', 'USD', 'USD / relevant'], (
        [s, r['calls'], r['found'], r['unique'], r['open'], r['judged'], *[r['tier_counts'][t] for t in (*TIERS, 'score_only')], r['relevant'],
         pct(r['relevance_rate']), pct(r['relevant_share_of_unique']), number(r['usd'], 5), number(r['usd_per_relevant'], 5)]
        for s, r in sources.items())), '### Which sources scale (top five by relevant jobs per lookup)',
        table(['Source', 'Relevant per query or board', 'Relevant per USD'],
              ([s, number(r['relevant_per_lookup'], 2), number(r['relevant_per_usd'], 2)] for s, r in ranked[:5])),
        '### Overlap across sources', table(['Source pair', 'Shared unique postings'],
              [(' and '.join(p['sources']), len(p['identities'])) for p in metrics['overlaps']])
              if metrics['overlaps'] else 'No shared identities observed.']


def form_sections(forms):
    jobs = forms['jobs']
    relevant = Counter(j['platform'] for j in jobs.values())
    supported = Counter(j['platform'] for j in jobs.values() if j['supported'])
    inspected = [j for j in jobs.values() if j['status'] == 'Inspected']
    def total(key):
        return sum(j[key] for j in inspected)
    return [table(['Platform', 'Unique found', 'Share of found', 'Open and relevant', 'Fully answerable'],
                  ([p, n, pct(ratio(n, forms['found'])), relevant[p], supported[p]]
                   for p, n in sorted(forms['platforms'].items()))),
            f"Fully answerable on a supported platform: {forms['supported']} of {forms['relevant']} "
            f"open, relevant jobs ({pct(ratio(forms['supported'], forms['relevant']))}). "
            f"Confirmed fully answerable share of all found jobs: {pct(ratio(forms['supported'], forms['found']))}. "
            f"Public schemas inspected: {len(inspected)}.",
            table(['Posting', 'Platform', 'Schema', 'Visible fields answerable', 'Required fields answerable',
                   'Required groups answerable'], ([j['title'], j['platform'], j['status'],
                    *[f"{j[a]}/{j[b]} ({pct(ratio(j[a], j[b]))})" if j['status'] == 'Inspected' else '—'
                      for a, b in [('answered', 'total'), ('required_answered', 'required_total'),
                                   ('groups_answered', 'required_groups')]]] for j in jobs.values())),
            f"Across inspected schemas, {total('answered')}/{total('total')} visible fields and "
            f"{total('required_answered')}/{total('required_total')} required fields have grounded answers.",
            '### Most frequent unanswerable required questions',
            table(['Field label', 'Missing required groups'], list(forms['missing_labels'].items())[:10])]


ARM_STAGES = {'agent': ('tailor',), 'base': (), 'strict': ('tailor', 'cover'), 'llm': ('llm_resume', 'llm_cover')}


def writing_metrics(results, costs):
    arms = {}
    for arm in (results[0]['scores'] if results else ('agent', 'base')):
        stages = ARM_STAGES[arm]
        scores = {m: ratio(sum(r['scores'][arm][m] for r in results), len(results)) for m in METRICS}
        arms[arm] = dict(scores=scores, average=sum(scores.values()) / len(METRICS) if results else None,
                         usd=sum(costs['stages'].get(s, {}).get('usd', 0.) for s in stages),
                         **{k: sum(r['stats'][arm][k] for r in results) for k in ('changed', 'blocked', 'reverted')})
    recommendation = 'Insufficient paired scores'
    if results:
        first, second = arms
        delta = sum(r['scores'][second][m] - r['scores'][first][m] for r in results for m in METRICS)
        recommendation = 'Tie' if delta == 0 else second if delta > 0 else first
    covers = [r['cover'] for r in results if r.get('cover')]
    return {'paired_postings': len(results), 'arms': arms, 'recommendation': recommendation,
            'cover': {'scored': len(covers), 'mean': ratio(sum(r['mean'] for r in covers), len(covers))}}


def writing_sections(results, metrics, costs):
    def arm_cost(identity, arm):
        stages = costs['per_posting_stages'].get(identity, {})
        return sum(stages.get(s, {}).get('usd', 0.) for s in ARM_STAGES[arm])
    labels = ['Job relevance', 'Naturalness / readability', 'Truthfulness', 'Recruiter preference']
    sections = [table(['Arm', 'Lines changed', 'Lines blocked', 'Lines reverted', *labels, 'Mean', 'Arm USD'],
                  ([arm, r['changed'], r['blocked'], r['reverted'], *[number(r['scores'][m], 2) for m in METRICS],
                    number(r['average'], 2), number(r['usd'], 5)] for arm, r in metrics['arms'].items())),
            table(['Posting', 'Arm', 'Changed / blocked / reverted', *labels, 'Arm USD', 'Judge rationale'],
                  ([r['identity'], arm, ' / '.join(str(r['stats'][arm][k]) for k in ('changed','blocked','reverted')),
                    *[r['scores'][arm][m] for m in METRICS], number(arm_cost(r['identity'], arm), 5), r['scores'][arm]['rationale']]
                   for r in results for arm in r['scores'])),
            f"Score-based recommendation across {len(results)} paired postings: {metrics['recommendation']}. "
            "The operator makes the final choice. Counts and scores use completed pairs. Arm USD includes partial attempts. Blind judging costs appear under quality."]

    cover = metrics['cover']
    if cover['scored']:
        sections.extend([f"Cover letter mean across {cover['scored']} letters: {cover['mean']:.2f}/5.",
                         table(['Posting', 'Relevance', 'Specificity', 'Voice match', 'Truthfulness',
                                'Recruiter preference', 'Mean', 'Rationale'],
                               ([r['identity'], *[r['cover'][k] for k in LETTER_METRICS], r['cover']['mean'],
                                 r['cover']['rationale']] for r in results if r.get('cover')))])
    return sections


def weak_points(metrics, forms, writing, costs, n):
    notes = []
    for name, row in metrics.get('sources', {}).items():
        if row['judged'] and row['relevance_rate'] < .2:
            notes.append(f"{name} yielded {row['relevant']}/{row['judged']} relevant judgments.")
    if forms and forms['relevant'] > forms['supported']:
        missing = forms['relevant'] - forms['supported']
        notes.append(f"{missing}/{forms['relevant']} relevant jobs ({missing/forms['relevant']:.1%}) "
                     "lack confirmed full required-field coverage.")
        gaps = Counter(j['platform'] for j in forms.get('jobs', {}).values() if not j['supported'])
        for platform, count in gaps.most_common(3):
            notes.append(f"{platform} accounts for {count}/{forms['relevant']} relevant jobs with unconfirmed support.")
    if writing['recommendation'] in writing['arms']:
        lower = next(arm for arm in writing['arms'] if arm != writing['recommendation'])
        notes.append(f"The {lower} arm had the lower mean blind score ({writing['arms'][lower]['average']:.2f}/5).")
    if n:
        ranked = sorted(((s, v['usd']/n) for s, v in costs['stages'].items() if v['usd']),
                        key=lambda pair: -pair[1])
        notes.extend(f"{s} cost ${u:.5f} per selected posting on average." for s, u in ranked[:2])
    return notes
