"""A fixed graph. Each branch advances its own lazy source iterator and saves as it goes."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, fields
from datetime import datetime, timezone
from itertools import product
from math import ceil
from threading import Condition, Event

from ..job_identity import canonical_posting
from ..providers import BudgetStop
from ..relevance import QUEUE_TIERS
from .backlog import Backlog, company_key
from .criteria import matches_title, rejection, rule_checks, title_patterns
from .model import judge, rewrite
from .outcome import feed_warning, finished_outcome
from .profile import profile_summary
from .sources import BranchBudget


@dataclass
class Stats:
    scanned: int = 0
    jobs_found: int = 0
    dedupe_skips: int = 0
    filter_rejects: int = 0
    judged: int = 0
    judge_invalid: int = 0
    unique: int = 0
    passed_filter: int = 0
    judged_fit: int = 0
    judged_stretch: int = 0
    good_saved: int = 0
    searches: int = 0
    search_credits: float = 0
    search_usd: float = 0
    llm_usd: float = 0
    held_usd: float = 0

    def add(self, other):
        for f in fields(self):
            setattr(self, f.name, getattr(self, f.name) + getattr(other, f.name))

    def report(self):
        cost = self.llm_usd + self.search_usd
        return {**asdict(self), 'cost_usd': cost,
                'cost_per_good_job': cost / self.good_saved if self.good_saved else None}


class Admissions:
    """Reserve one of N slots and both identity keys before a branch can pay for a judgment."""
    def __init__(self, target, backlog):
        self.target, self.backlog = target, backlog
        self.lock = Condition()
        self.stop = Event()
        self.seen = set()
        self.pending_companies = set()
        self.saved = 0
        self.reason = None

    def halt(self, reason):
        with self.lock:
            self.reason = self.reason or reason
            self.stop.set()
            self.lock.notify_all()

    def claim(self, key, company):
        with self.lock:
            self.lock.wait_for(lambda: self.stop.is_set() or key in self.seen or (
                company not in self.pending_companies and self.saved + len(self.pending_companies) < self.target))
            if self.stop.is_set():
                return 'stopped'
            if key in self.seen:
                return 'posting already seen in this run'
            if reason := self.backlog.duplicate_reason(key, company):
                return reason
            self.seen.add(key)
            self.pending_companies.add(company)
            return None

    def finish(self, company, saved):
        with self.lock:
            self.pending_companies.remove(company)
            self.saved += int(saved)
            if self.saved == self.target:
                self.halt('target_reached')
            self.lock.notify_all()


class Branch:
    def __init__(self, graph, title, source):
        self.graph, self.title, self.source = graph, title, source
        self.stats = Stats()
        self.rows = None
        self.stop_reason = None
        self.source_counts_feed = False

    def event(self, kind, **payload):
        if kind == 'feed_fetch':
            if 'scanned' in payload:
                self.source_counts_feed = True
                self.stats.scanned += payload['scanned']
                self.stats.jobs_found += payload['title_matches']
        elif kind == 'search':
            self.stats.searches += 1
            self.stats.search_credits += payload['credits']
            self.stats.search_usd += payload['cost_usd']
        elif kind == 'dedupe_skip':
            self.stats.dedupe_skips += 1
        elif kind == 'filter_reject':
            self.stats.filter_rejects += 1
        elif kind in ('judge', 'judge_invalid'):
            self.stats.judged += 1
            self.stats.judge_invalid += int(kind == 'judge_invalid')
        self.graph.event(kind, route=self.source.route, title_variant=self.title, progress=asdict(self.stats), **payload)

    def consider(self, job):
        g, stats = self.graph, self.stats
        # Optional row-stream sources can omit feed totals. Apply the same admission rule here.
        if not self.source_counts_feed:
            stats.scanned += 1
        if not matches_title(job.title, g.patterns):
            return
        if not self.source_counts_feed:
            stats.jobs_found += 1
        identity = {'company': job.company, 'job_title': job.title, 'url': job.url}
        self.event('found', **identity)
        key, company = canonical_posting(job.url), company_key(job.company)
        if not key or not company or job.route != self.source.route:
            self.event('filter_reject', **identity, reason='invalid source identity')
            return
        skip = g.admissions.claim(key, company)
        if skip:
            if skip != 'stopped':
                self.event('dedupe_skip', **identity, reason=skip)
            return
        saved = None
        try:
            stats.unique += 1
            reason = rejection(job, g.criteria, g.today, patterns=g.patterns)
            if not reason and g.check_link and not g.check_link(job.url):
                reason = 'posting link unavailable'
            if reason:
                self.event('filter_reject', **identity, reason=reason)
                return
            stats.passed_filter += 1
            if g.admissions.stop.is_set():
                return
            self.event('judge_started', **identity)
            reply = judge(g.provider, job, g.criteria, g.facts)
            stats.llm_usd += reply.cost
            verdict = reply.value
            if verdict is None:
                self.event('judge_invalid', **identity, cost_usd=reply.cost, call_id=reply.call_id,
                           stop_reason=reply.stop_reason, reason=reply.error)
                return
            if verdict.tier == 'fit':
                stats.judged_fit += 1
            elif verdict.tier == 'stretch':
                stats.judged_stretch += 1
            self.event('judge', **identity, cost_usd=reply.cost, call_id=reply.call_id,
                       judgment=verdict.model_dump(), valid=True, truncated=reply.truncated)
            if verdict.tier not in QUEUE_TIERS:
                return
            saved = g.backlog.save(g.run_id, job, verdict, key, company, rule_checks(job, g.criteria, g.today))
            if saved is None:
                self.event('dedupe_skip', **identity, reason='concurrent backlog insert or application')
            else:
                stats.good_saved += 1
                self.event('save', **identity, job_id=saved, position=g.backlog.save_position(g.run_id, saved))
        except BudgetStop:
            g.admissions.halt('budget_stop')
            raise
        finally:
            g.admissions.finish(company, saved is not None)

    def advance(self, share):
        g = self.graph
        try:
            limit = g.criteria.per_branch_search_budget
            if g.admissions.stop.is_set():
                return
            if self.rows is None:
                self.event('branch_start', share=share, search_budget=limit)
                budget = BranchBudget(limit, g.admissions.stop.is_set, self.event, g.patterns)
                self.rows = iter(self.source.search(self.title, g.criteria, budget)) if limit and not g.admissions.stop.is_set() else iter(())
            else:
                self.event('branch_resume')
            before = self.stats.good_saved
            while not g.admissions.stop.is_set() and self.stats.good_saved - before < share:
                job = next(self.rows, None)
                if job is None:
                    self.stop_reason = 'search_budget' if self.stats.searches >= limit else 'supply_exhausted'
                    break
                self.consider(job)
        except BudgetStop as exc:
            g.admissions.halt('budget_stop')
            self.stop_reason = 'budget_stop'
            self.event('branch_error', reason=str(exc))
        except (RuntimeError, OSError, ValueError) as exc:
            g.admissions.halt('failed')
            self.stop_reason = 'failed'
            self.event('branch_error', error_type=type(exc).__name__)
        finally:
            if self.stop_reason:
                self.event('branch_stop', reason=self.stop_reason, **self.stats.report())
            elif not g.admissions.stop.is_set():
                self.event('branch_wait')


class Finder:
    def __init__(self, store, scope, run_id, criteria, provider, sources, *, check_link=None, facts=None):
        self.store, self.scope, self.run_id = store, scope, run_id
        self.criteria, self.provider, self.sources = criteria, provider, sources
        self.check_link = check_link
        self.today = datetime.now(timezone.utc)
        if criteria.local_workplace is None:  # Legacy criteria use UTC calendar days.
            self.today = self.today.date()
        self.backlog = Backlog(store, scope)
        self.admissions = Admissions(criteria.target_count, self.backlog)
        self.facts = facts if facts is not None else profile_summary(store, scope)['facts']

    def event(self, kind, **payload):
        self.store.event(self.scope, self.run_id, 'finder_' + kind, {'cost_usd': 0, **payload})

    def run(self):
        c = self.criteria
        c.validate_for_run()
        unknown = set(c.enabled_routes) - self.sources.keys()
        if unknown:
            raise ValueError('Unknown Finder routes: ' + ', '.join(sorted(unknown)))
        routes = {r: Stats() for r in c.enabled_routes}
        active, disabled = [], {}
        for route in routes:
            source = self.sources[route]
            if reason := getattr(source, 'disabled_reason', None):
                disabled[route] = reason
                self.event('source_disabled', route=route, reason=reason)
            else:
                active.append(source)
        branches, rewrite_cost = [], 0
        if active:
            try:
                self.event('rewrite_started')
                reply = rewrite(self.provider, c)
                rewrite_cost = reply.cost
                titles = reply.value.titles if reply.value else (c.seed_titles or c.target_roles)
                self.patterns = title_patterns(c, titles)
                self.event('rewrite', titles=titles, fallback=reply.value is None, reason=reply.error,
                           stop_reason=reply.stop_reason, call_id=reply.call_id, cost_usd=rewrite_cost)
                branches = [Branch(self, title, source) for title, source in product(titles, active)]
                self.fan_out(branches)
            except BudgetStop as exc:
                self.admissions.halt('budget_stop')
                self.event('budget_stop', reason=str(exc))
            except (RuntimeError, OSError, ValueError) as exc:
                self.admissions.halt('failed')
                self.event('rewrite_error', error_type=type(exc).__name__)
        for branch in branches:
            if not branch.stop_reason:
                branch.event('branch_stop', reason=self.admissions.reason, **branch.stats.report())
            routes[branch.source.route].add(branch.stats)
        self.event('rank_started')
        ranked, trimmed = self.backlog.rank(c, self.today)
        self.event('rank', ranked=[{'id': r['id'], 'score': r['rank_score']} for r in ranked], trimmed=trimmed)
        # Provider failures can retain reservations; reconcile live charges even when no reply returned.
        rewrite_cost, rewrite_held = self.reconcile_costs(routes, rewrite_cost)
        overall = Stats(llm_usd=rewrite_cost, held_usd=rewrite_held)
        for stats in routes.values():
            overall.add(stats)
        stopped = self.admissions.reason
        if not stopped:
            if not active:
                stopped = 'sources_disabled'
            elif all(b.stop_reason == 'search_budget' for b in branches):
                stopped = 'search_budget'
            else:
                stopped = 'supply_exhausted'
        summary = {'run_id': self.run_id, 'stop_reason': stopped, 'target_count': c.target_count,
                   'rewrite_usd': rewrite_cost, 'routes': {r: s.report() for r, s in routes.items()},
                   'overall': overall.report(), 'disabled_routes': disabled}
        if overall.judge_invalid * 2 > overall.judged:
            summary['warning'] = ('The fit judge returned unreadable answers; nothing was saved.' if not overall.good_saved
                                  else 'Most fit judgments were unreadable. Available matches were kept.')
        elif stopped in ('search_budget', 'supply_exhausted') and overall.judge_invalid:
            summary['warning'] = 'Some fit judgments were unreadable.'
        if stopped == 'sources_disabled':
            summary['warning'] = 'Search stopped because all selected sources are disabled.'
        with self.store.db() as db:
            summary['outcome'] = finished_outcome(db, self.scope, self.run_id, summary['overall'])
        if stopped != 'target_reached' and (notice := feed_warning(summary['outcome'])):
            summary['warning'] = ' '.join(filter(None, (summary.get('warning'), notice)))
        self.event('summary', **{k: v for k, v in summary.items() if k != 'run_id'})
        return ranked, summary

    def fan_out(self, branches):
        remaining = branches
        with ThreadPoolExecutor(max_workers=min(12, len(branches))) as pool:
            while remaining and not self.admissions.stop.is_set():
                share = ceil((self.criteria.target_count - self.admissions.saved) / len(remaining))
                futures = [pool.submit(branch.advance, share) for branch in remaining]
                for future in futures:
                    future.result()
                remaining = [branch for branch in remaining if branch.stop_reason is None]

    def reconcile_costs(self, routes, rewrite_cost):
        """Only read accounting events. Provider request payloads may contain full postings."""
        with self.store.db() as db:
            charges = db.execute("""SELECT kind, json_extract(e.payload,'$.route') AS route,
                    json_extract(e.payload,'$.stage') AS stage, count(*) AS calls,
                    sum(coalesce(c.actual,0)) AS cost,
                    sum(CASE WHEN c.actual IS NULL THEN c.reserved ELSE 0 END) AS held
                FROM events e JOIN charges c ON c.id=json_extract(e.payload,'$.charge_id')
                WHERE e.scope=? AND e.run_id=? AND kind IN ('request_started','search_request_started')
                GROUP BY kind, route, stage""", (self.scope, self.run_id)).fetchall()
        rewrite_held = 0
        for row in charges:
            if row['stage'] == 'finder_rewrite':
                rewrite_cost, rewrite_held = row['cost'], row['held']
                continue
            if row['kind'] == 'search_request_started':
                stats = routes[row['route']]
                stats.search_usd = row['cost']
                stats.search_credits = row['cost'] / self.criteria.tavily_credit_usd
                stats.searches = row['calls']
            else:
                route = row['stage'].removeprefix('finder_judge/')
                stats = routes[route]
                stats.llm_usd = row['cost']
            stats.held_usd += row['held']
        return rewrite_cost, rewrite_held
