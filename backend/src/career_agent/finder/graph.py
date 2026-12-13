"""Concurrent title/source branches save passing jobs toward one shared target."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, fields, replace
from datetime import datetime, timezone
from hashlib import sha256
from itertools import batched, zip_longest
from threading import Condition, Event
import httpx

from ..job_identity import canonical_posting
from ..providers import BudgetStop, ProviderLimit
from ..config import CLI_SETUP
from ..posting_guard import clean_posting
from .backlog import Backlog, SEEN, company_key
from .job_key import job_key
from ..ats_schema import parse_deck_posting
from .employer_url import demo_board, destination
from .criteria import JobRecord, matches_title, rejection, rule_checks, title_patterns
from .model import judge, rewrite
from .freehire import Freehire
from .overlap import overlap_key
from .outcome import feed_warning, finished_outcome
from .preferences import eligibility, load_preferences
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
    good_saved: int = 0
    above_threshold: int = 0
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
        self.judged_keys = set()
        self.saved_aliases = set()
        self.pending_companies = set()
        self.saved = 0
        self.reason = None

    def halt(self, reason):
        with self.lock:
            self.reason = self.reason or reason
            self.stop.set()
            self.lock.notify_all()

    def search_stopped(self):
        # When the last slots are being judged, wait before asking a source for more work.
        with self.lock:
            self.lock.wait_for(lambda: self.stop.is_set() or
                               self.saved + len(self.pending_companies) < self.target)
            return self.stop.is_set()

    def claim(self, key, company, identity):
        with self.lock:
            self.lock.wait_for(lambda: self.stop.is_set() or key in self.seen or (
                company not in self.pending_companies and self.saved + len(self.pending_companies) < self.target))
            if self.stop.is_set():
                return 'stopped'
            if key in self.seen:
                return SEEN
            if reason := self.backlog.duplicate_reason(key, company, identity):
                return reason
            self.seen.add(key)
            # One pending company is one reserved slot, held through the SQLite save.
            self.pending_companies.add(company)
            return None

    def admit_judge(self, *aliases):
        keys = set(aliases) - {None}
        with self.lock:
            if self.stop.is_set():
                return 'stopped'
            if keys & self.judged_keys:
                return SEEN
            self.judged_keys.update(keys)
            return None

    def finish(self, company, saved, aliases=()):
        with self.lock:
            self.pending_companies.remove(company)
            self.saved += int(saved)
            if saved:
                self.saved_aliases.update(alias for alias in aliases if alias)
            if self.saved == self.target:
                self.halt('target_reached')
            self.lock.notify_all()


class Branch:
    def __init__(self, graph, title, source):
        self.graph, self.query, self.source = graph, title, source
        self.title = ' / '.join(title) if isinstance(title, tuple) else title
        self.stats = Stats()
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
        description, flagged = clean_posting(job.description)
        job = replace(job, description=description, posting_flag=flagged or job.posting_flag)
        identity = {'posting_flag': job.posting_flag, 'company': job.company, 'job_title': job.title, 'url': job.url}
        self.event('found', **identity)
        key, company = canonical_posting(job.url), company_key(job.company)
        if not key or not company or job.route != self.source.route:
            self.event('filter_reject', **identity, reason='invalid source identity')
            return
        stable_key = job_key(job.company, job.title, job.url, job.provider_id)
        skip = g.admissions.claim(key, company, stable_key)
        if skip:
            if skip != 'stopped':
                self.event('dedupe_skip', **identity, reason=skip)
            return
        saved = None
        aliases = ()
        try:
            stats.unique += 1
            reason = rejection(job, g.criteria, g.today, patterns=g.patterns)
            if not reason:
                reason, unverified = eligibility(job, g.preferences)
            if not reason and g.check_link and not job.detail_verified and not g.check_link(job.url):
                reason = 'posting link unavailable'
            if reason:
                self.event('filter_reject', **identity, location=job.location, reason=reason)
                return
            try:
                employer = destination(job.url, job.apply_url, transport=getattr(self.source, 'transport', None),
                                       direct_apply=job.direct_apply)
            except (ValueError, httpx.HTTPError):
                employer = {}
            url = employer.get('employer_url', '')
            if demo_board(url=url):
                self.event('filter_reject', **identity, reason='demo or test employer board')
                return
            employer_key = canonical_posting(url)
            if employer_key and (reason := g.backlog.duplicate_reason(employer_key, company, stable_key)):
                self.event('dedupe_skip', **identity, reason=reason)
                return
            if (g.criteria.auto_apply_only and job.route in ('freehire_search','linkedin_guest_search',
                    'greenhouse_site_search','ashby_site_search') and not parse_deck_posting(url)):
                self.event('filter_reject', **identity, reason='No verified auto-apply destination')
                return
            stats.passed_filter += 1
            # A rejected location at one URL must not suppress a remote opening with the same title.
            aliases = (stable_key, requisition_key(url) or employer_key, mirror_key(job))
            skip = g.admissions.admit_judge(*aliases)
            if skip:
                if skip != 'stopped':
                    self.event('dedupe_skip', **identity, reason=skip)
                return
            self.event('judge_started', **identity)
            for attempt in (1, 2):
                reply = judge(g.provider, job, g.criteria, g.facts, g.preferences)
                stats.llm_usd += reply.cost
                verdict = reply.value
                if verdict is not None:
                    break
                self.event('judge_retry' if attempt == 1 else 'judge_invalid', **identity, cost_usd=reply.cost,
                           call_id=reply.call_id, stop_reason=reply.stop_reason, reason=reply.error)
            if verdict is None:
                return
            self.event('judge', **identity, cost_usd=reply.cost, call_id=reply.call_id,
                       judgment=verdict.model_dump(), overall_score=verdict.scores.overall,
                       valid=True, truncated=reply.truncated)
            saved = g.backlog.save(g.run_id, job, verdict, key, company, rule_checks(job, g.criteria, g.today),
                                   eligibility_unverified=unverified, employer=employer)
            if saved is None:
                self.event('dedupe_skip', **identity, reason=g.backlog.duplicate_reason(key, company, stable_key) or SEEN)
            else:
                stats.good_saved += 1
                stats.above_threshold += int(verdict.scores.overall >= g.criteria.apply_threshold)
                self.event('save', **identity, job_id=saved, position=g.backlog.save_position(g.run_id, saved))
        except ProviderLimit as exc:
            with g.admissions.lock:
                g.admissions.halt('provider_limit')
                g.refused.append((exc, asdict(job)))
        except BudgetStop:
            g.admissions.halt('budget_stop')
            raise
        finally:
            g.admissions.finish(company, saved is not None, aliases)

    def run(self):
        g = self.graph
        limit = g.criteria.per_branch_search_budget * getattr(self.source, 'pages_per_search', 1)
        try:
            if g.admissions.search_stopped():
                return
            self.event('branch_start', search_budget=limit)
            budget = BranchBudget(limit, g.admissions.search_stopped, self.event, g.patterns, priority=g.priority)
            rows = iter(self.source.search(self.query, g.criteria, budget)) if limit else iter(())
            while not g.admissions.search_stopped():
                job = next(rows, None)
                if job is None:
                    if not g.admissions.stop.is_set():
                        self.stop_reason = budget.end_reason or ('search_budget' if self.stats.searches >= limit else 'supply_exhausted')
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
            self.stop_reason = self.stop_reason or g.admissions.reason
            self.event('branch_stop', reason=self.stop_reason, **self.stats.report())


def mirror_key(job):
    """Detect identical cross-board ads even when a syndicator changes the company label."""
    if len(job.description) < 1000 or job.location.strip().casefold() in ('', 'unknown'):
        return None
    fields = (job.title, job.location, job.description)
    content = '\n'.join(' '.join(value.casefold().split()) for value in fields)
    return 'mirror:' + sha256(content.encode()).hexdigest()


def requisition_key(url):
    """Ignore Workday locale and application suffix on aliases of the same job."""
    posting = parse_deck_posting(url)
    if posting and posting.ats == 'workday':
        return f'workday:{posting.host}:{posting.board}:{posting.job_id}'
    return canonical_posting(url) if posting else None


def extra_batches(source, criteria, titles):
    if source.route != Freehire.route or not hasattr(source, 'batch_size'):
        return
    covered = {t.casefold() for t in titles}
    for batch in batched(criteria.seed_titles, source.batch_size):
        if any(t.casefold() not in covered for t in batch):
            yield batch


class Finder:
    def __init__(self, store, scope, run_id, criteria, provider, sources, *, check_link=None, facts=None):
        self.store, self.scope, self.run_id = store, scope, run_id
        self.criteria, self.provider, self.sources = criteria, provider, sources
        self.check_link = check_link
        self.refused = []
        self.preferences = load_preferences(store, scope)
        self.today = datetime.now(timezone.utc)
        if criteria.local_workplace is None:  # Legacy criteria use UTC calendar days.
            self.today = self.today.date()
        self.backlog = Backlog(store, scope)
        self.admissions = Admissions(criteria.target_count, self.backlog)
        self.facts = facts if facts is not None else profile_summary(store, scope)['facts']
        self.priority = overlap_key(self.facts, self.preferences)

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
        remaining = []
        if active:
            try:
                pending = self.store.get(self.scope, 'finder_retry', self.run_id)
                if pending:
                    titles = pending['titles']
                    self.admissions.saved_aliases.update(pending.get('saved_aliases', []))
                    self.admissions.judged_keys.update(self.admissions.saved_aliases)
                    routes = {r: Stats(**stats) for r, stats in pending['routes'].items()}
                    self.admissions.saved = sum(stats.good_saved for stats in routes.values())
                elif getattr(self.provider, 'name', None) in CLI_SETUP:
                    titles = list(dict.fromkeys(c.seed_titles + c.target_roles))
                else:
                    self.event('rewrite_started')
                    reply = rewrite(self.provider, c)
                    rewrite_cost = reply.cost
                    titles = reply.value.titles if reply.value else (c.seed_titles or c.target_roles)
                    self.event('rewrite', titles=titles, fallback=reply.value is None, reason=reply.error,
                               stop_reason=reply.stop_reason, call_id=reply.call_id, cost_usd=rewrite_cost)
                self.patterns = title_patterns(c, titles)
                # Interleave routes so direct searches can start alongside the board searches.
                queries = [batched(titles, source.batch_size) if hasattr(source, 'batch_size') else titles
                           for source in active]
                branches = [Branch(self, query, source) for group in zip_longest(*queries)
                            for source, query in zip(active, group) if query is not None]
                self.backlog.archive_expired(c, self.today)
                if pending:
                    remaining = pending['jobs']
                    while remaining and not self.admissions.stop.is_set():
                        job = JobRecord(**remaining.pop(0))
                        branch = Branch(self, job.title, self.sources[job.route])
                        branch.stats = routes[job.route]
                        branch.consider(job)
                if not self.admissions.stop.is_set():
                    self.fan_out(branches)
                # Supplemental searches must not crowd the primary queries out of a capped run.
                if not self.admissions.stop.is_set():
                    extra = [Branch(self, batch, source) for source in active
                             for batch in extra_batches(source, c, titles)]
                    if extra:
                        branches.extend(extra)
                        self.fan_out(extra)
            except BudgetStop as exc:
                self.admissions.halt('budget_stop')
                self.event('budget_stop', reason=str(exc))
            except (RuntimeError, OSError, ValueError) as exc:
                self.admissions.halt('failed')
                self.event('rewrite_error', error_type=type(exc).__name__)
        for branch in branches:
            routes[branch.source.route].add(branch.stats)
        if self.refused:
            jobs = [row for _, row in self.refused]
            jobs.extend(remaining)
            self.store.put(self.scope, 'finder_retry', self.run_id, dict(titles=titles, jobs=jobs,
                           saved_aliases=sorted(self.admissions.saved_aliases),
                           routes={r: asdict(stats) for r, stats in routes.items()}))
            raise max((exc for exc, _ in self.refused), key=lambda e: e.retry_after or 0)
        self.store.remove(self.scope, 'finder_retry', self.run_id)
        self.event('rank_started')
        ranked, trimmed = self.backlog.rank(c, self.today)
        self.event('rank', ranked=[{'id': r['id'], 'score': r['overall']} for r in ranked], trimmed=trimmed)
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
            summary['warning'] = ('All judgments were unreadable after retry. No jobs were saved.' if overall.judge_invalid == overall.judged
                                  else 'Most judgments were unreadable after retry.')
        if stopped == 'sources_disabled':
            summary['warning'] = 'Search stopped because all selected sources are disabled.'
        with self.store.db() as db:
            summary['outcome'] = finished_outcome(db, self.scope, self.run_id, summary['overall'])
        if stopped != 'target_reached' and (notice := feed_warning(summary['outcome'])):
            summary['warning'] = ' '.join(filter(None, (summary.get('warning'), notice)))
        self.event('summary', **{k: v for k, v in summary.items() if k != 'run_id'})
        return ranked, summary

    def fan_out(self, branches):
        with ThreadPoolExecutor(max_workers=min(12, len(branches))) as pool:
            # Submit each title/source pair once. Any branch can fill every remaining slot.
            futures = [pool.submit(branch.run) for branch in branches]
            # Wait for all workers (including in-flight requests) before totaling costs and ranking.
            for future in futures:
                future.result()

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
