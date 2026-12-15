"""Scan employer boards, preserve observations and judge each verified identity once."""
from itertools import groupby

from ..employer_boards import Board, SmartDetails, board_plan, discovered_boards, mark_scanned, matches, remember_boards
from ..store import now
from ..job_identity import canonical_posting
from ..relevance import QUEUE_TIERS, RUBRIC, TIERS, Relevance, queue_rank, relevance_context, tier_fields
from ..providers import BudgetStop
from . import SCOPE
from .judgment import judge
from .boards import BoardIndex, DEFAULT_TARGETS


def summarize(finder):
    hits = finder['observations']['boards']
    keys = {h['identity'] for h in hits}
    open_keys = keys.intersection(finder['verified'])
    judged = {k for k in open_keys if finder['judgments'].get(k, {}).get('tier') in TIERS}
    finder['arms'] = {'boards': dict(found=len(hits), unique=len(keys), duplicates=len(hits)-len(keys),
                                    real_open=len(open_keys), judged=len(judged),
                                    relevant=sum(finder['judgments'][k].get('tier') in QUEUE_TIERS for k in judged))}


def benchmark(store, targets, facts, result):
    index = BoardIndex(targets.get('max_boards_per_run', DEFAULT_TARGETS['max_boards_per_run']))
    details = SmartDetails()
    started = now()
    configured = {Board(ats, name).key for ats, names in targets['boards'].items() for name in names}
    result.update(observations={'boards': []}, verified={}, judgments={}, errors=index.failures,
                  boards=[], targets=targets, boards_auto_added=[], jobs_via_auto_added_boards=0)
    rid = 'finder'

    try:
        learned_jobs = set()
        for board, origin in board_plan(store, SCOPE, targets):
            jobs = index.get(board.ats, board.board, eu=board.eu)
            matched = [job for job in jobs if matches(job, targets)]
            remember_boards(store, SCOPE, (j['url'] for j in jobs))
            mark_scanned(store, SCOPE, board)
            check = {'ats': board.ats, 'board': board.board, 'eu': board.eu, 'source': board.label,
                     'origin': origin, 'listed': len(jobs), 'matched': len(matched)}
            result['boards'].append(check)
            store.event(SCOPE, rid, 'board_read', check)
            for job in matched:
                details.populate(job)
                identity = canonical_posting(job['url'])
                if not identity:
                    result['errors'].append({'origin': board.label, 'reason': 'Missing canonical identity'})
                    continue
                hit = dict(identity=identity, source=board.label, origin=board.label, observed=job,
                           verification='Listed in public board API')
                result['observations']['boards'].append(hit)
                store.event(SCOPE, rid, 'finder_observation', {'arm': 'boards', **hit})
                result['verified'][identity] = job
                if origin == 'discovered':
                    learned_jobs.add(identity)
            result['jobs_via_auto_added_boards'] = len(learned_jobs)

        judge_missing(store, result, facts)
    finally:
        result['boards_auto_added'] = [r for r in discovered_boards(store, SCOPE, since=started)
                                      if Board(r['ats'], r['board'], bool(r['eu'])).key not in configured]
        summarize(result)


def judge_missing(store, result, facts):
    rid = 'finder'
    targets = result['targets']
    fact_ids = {fact['id'] for fact in facts}
    for identity, job in result['verified'].items():
        if result['judgments'].get(identity, {}).get('tier'):
            continue
        sources = sorted({hit.get('source') or hit['origin'] for hit in result['observations']['boards']
                          if hit['identity'] == identity})
        store.event(SCOPE, rid, 'eval_unit', {'stage': 'finder', 'sources': sources, 'identity': identity})
        invalid = {'identity': identity, 'reason': 'Invalid relevance judgment'}
        try:
            decision = judge(store, rid, Relevance, 'rate_posting', RUBRIC,
                             relevance_context(job, targets, facts), 700)
            judgment = decision.check_citations(fact_ids)
            result['judgments'][identity] = judgment
            result['verified'][identity] = {**job, **tier_fields(judgment), 'judgment': judgment}
            result['errors'] = [error for error in result['errors'] if error != invalid]
        except BudgetStop:
            raise
        except ValueError:
            if invalid not in result['errors']:
                result['errors'].append(invalid)


def select(finder, limit):
    candidates = [{**finder['verified'][key], **tier_fields(j), 'identity': key, 'judgment': j}
                  for key, j in finder['judgments'].items() if key in finder['verified'] and j.get('tier') in QUEUE_TIERS]
    candidates.sort(key=lambda job: (*queue_rank(job), job['identity']))
    ordered = []
    # Preserve employer diversity within a tier and overlap band. Keep all fits ahead of stretches.
    for _, band in groupby(candidates, key=lambda job: queue_rank(job)[:2]):
        seen, repeats = set(), []
        for job in band:
            company = job['company'].casefold()
            (repeats if company in seen else ordered).append(job)
            seen.add(company)
        ordered.extend(repeats)
    return ordered[:limit]
