"""Concurrent source searches share one admission ledger and a deterministic rules engine."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, fields, replace
from datetime import datetime, timezone
from hashlib import sha256
from itertools import batched, zip_longest
from threading import Event, Lock
import httpx

from ..job_identity import canonical_posting
from ..providers import BudgetStop
from ..posting_guard import clean_posting
from .backlog import APPLIED, LISTED, SKIPPED, Backlog, SEEN, company_key
from .job_key import job_key
from ..ats_schema import parse_deck_posting
from .employer_url import demo_board, destination
from .criteria import decide, source_rejection, checks_for
from .levels import posting_level
from .overlap import overlap_key
from .outcome import feed_warning, finished_outcome
from .preferences import eligibility, load_preferences
from .profile import profile_summary, ranking_profile
from .ranking import prioritize_titles, signals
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
    """Deduplicate postings and alternate requisition URLs across workers."""
    def __init__(self, backlog):
        self.backlog = backlog
        self.lock = Lock()
        self.stop = Event()
        self.seen = set()
        self.saved_aliases = set()
        self.reason = None

    def halt(self, reason):
        with self.lock:
            self.reason = self.reason or reason
            self.stop.set()

    def claim(self, key, company, identity):
        with self.lock:
            if key in self.seen:
                return SEEN
            if reason := self.backlog.duplicate_reason(key, company, identity):
                return reason
            self.seen.add(key)
            return None

    def admit(self, *aliases):
        keys = set(aliases) - {None}
        with self.lock:
            if keys & self.saved_aliases:
                return False
            self.saved_aliases.update(keys)
            return True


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
        if kind in ('dedupe_skip', 'filter_reject'):
            reasons = payload.setdefault('rule_reasons', [])
            if not any(reason['action'] == 'cut' for reason in reasons):
                reason = payload['reason']
                state = {APPLIED: 'applied', LISTED: 'seen', SKIPPED: 'declined'}.get(reason)
                if state and state in self.graph.backlog.skip:
                    reasons.append(dict(rule='skip', fact=[state], setting=sorted(self.graph.backlog.skip), action='cut'))
                else:
                    reasons.append(dict(rule=kind, fact=reason, setting=True, action='cut'))
        self.graph.event(kind, route=self.source.route, title_variant=self.title, progress=asdict(self.stats), **payload)

    def consider(self, job):
        g, stats = self.graph, self.stats
        # Optional row-stream sources can omit feed totals. Apply the same admission rule here.
        if not self.source_counts_feed:
            stats.scanned += 1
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
            self.event('dedupe_skip', **identity, reason=skip)
            return
        stats.unique += 1
        decision = decide(job, g.criteria, g.today, g.profile)
        identity['rule_reasons'] = [r.model_dump() for r in decision.reasons]
        reason = source_rejection(job, g.criteria, g.today)
        if not reason and decision.cut:
            reason = decision.cut.rule
        if not reason:
            reason, unverified = eligibility(job, g.preferences, g.criteria.rule_profile)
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
        # Only claim aliases after checks, so an ineligible location cannot suppress a remote opening.
        if not g.admissions.admit(stable_key, requisition_key(url) or employer_key, mirror_key(job)):
            self.event('dedupe_skip', **identity, reason=SEEN)
            return
        saved = g.backlog.save(g.run_id, job, key, company, checks_for(decision),
                               eligibility_unverified=unverified, employer=employer, identity=stable_key)
        if saved is None:
            self.event('dedupe_skip', **identity, reason=g.backlog.duplicate_reason(key, company, stable_key) or SEEN)
            return
        stats.passed_filter += 1
        stats.good_saved += 1
        self.event('save', **identity, job_id=saved, posting_level=asdict(posting_level(job)),
                   position=g.backlog.save_position(g.run_id, saved))

    def run(self):
        g = self.graph
        limit = g.criteria.per_branch_search_budget * getattr(self.source, 'pages_per_search', 1)
        try:
            if g.admissions.stop.is_set():
                return
            self.event('branch_start', search_budget=limit)
            budget = BranchBudget(limit, g.admissions.stop.is_set, self.event, priority=g.priority)
            rows = iter(self.source.search(self.query, g.criteria, budget)) if limit else iter(())
            while not g.admissions.stop.is_set():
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


class Finder:
    def __init__(self, store, scope, run_id, criteria, provider, sources, *, check_link=None, facts=None):
        self.store, self.scope, self.run_id = store, scope, run_id
        self.criteria, self.sources = criteria, sources
        self.check_link = check_link
        self.preferences = load_preferences(store, scope)
        self.today = datetime.now(timezone.utc)
        if criteria.local_workplace is None:  # Legacy criteria use UTC calendar days.
            self.today = self.today.date()
        self.backlog = Backlog(store, scope, skip=criteria.profile.skip)
        self.admissions = Admissions(self.backlog)
        self.facts = facts if facts is not None else profile_summary(store, scope)['facts']
        self.priority = overlap_key(self.facts, self.preferences)

    def event(self, kind, **payload):
        self.store.event(self.scope, self.run_id, 'finder_' + kind, {'cost_usd': 0, **payload})

    def run(self):
        c = self.criteria
        c.validate_for_run()
        self.profile = ranking_profile(c.profile, self.facts)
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
        branches = []
        if active:
            try:
                titles = list(dict.fromkeys(c.seed_titles + c.target_roles))
                with self.store.db() as db:
                    titles = prioritize_titles(titles, signals(db, self.scope, self.today))
                # Interleave routes so direct searches can start alongside the board searches.
                queries = [batched(titles, source.batch_size) if hasattr(source, 'batch_size') else titles
                           for source in active]
                branches = [Branch(self, query, source) for group in zip_longest(*queries)
                            for source, query in zip(active, group) if query is not None]
                self.backlog.archive_expired(c, self.today)
                self.fan_out(branches)
            except BudgetStop as exc:
                self.admissions.halt('budget_stop')
                self.event('budget_stop', reason=str(exc))
            except (RuntimeError, OSError, ValueError) as exc:
                self.admissions.halt('failed')
                self.event('search_error', error_type=type(exc).__name__)
        for branch in branches:
            routes[branch.source.route].add(branch.stats)
        self.event('rank_started')
        ranked, trimmed = self.backlog.rank(c, self.today, profile=self.profile)
        self.event('rank', ranked=[{'id': r['id'], 'rank': r['rule_rank']} for r in ranked], trimmed=trimmed)
        self.reconcile_costs(routes)
        overall = Stats()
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
        summary = {'run_id': self.run_id, 'stop_reason': stopped, 'target_count': 0,
                   'rewrite_usd': 0, 'routes': {r: s.report() for r, s in routes.items()},
                   'overall': overall.report(), 'disabled_routes': disabled}
        if stopped == 'sources_disabled':
            summary['warning'] = 'Search stopped because all selected sources are disabled.'
        with self.store.db() as db:
            summary['outcome'] = finished_outcome(db, self.scope, self.run_id, summary['overall'])
        if notice := feed_warning(summary['outcome']):
            summary['warning'] = ' '.join(filter(None, (summary.get('warning'), notice)))
        self.event('summary', **{k: v for k, v in summary.items() if k != 'run_id'})
        return ranked, summary

    def fan_out(self, branches):
        with ThreadPoolExecutor(max_workers=min(12, len(branches))) as pool:
            futures = [pool.submit(branch.run) for branch in branches]
            # Wait for all workers (including in-flight requests) before totaling costs and ranking.
            for future in futures:
                future.result()

    def reconcile_costs(self, routes):
        """Only read accounting events. Provider request payloads may contain full postings."""
        with self.store.db() as db:
            charges = db.execute("""SELECT json_extract(e.payload,'$.route') AS route, count(*) AS calls,
                    sum(coalesce(c.actual,0)) AS cost,
                    sum(CASE WHEN c.actual IS NULL THEN c.reserved ELSE 0 END) AS held
                FROM events e JOIN charges c ON c.id=json_extract(e.payload,'$.charge_id')
                WHERE e.scope=? AND e.run_id=? AND kind='search_request_started'
                GROUP BY route""", (self.scope, self.run_id)).fetchall()
        for row in charges:
            stats = routes[row['route']]
            stats.search_usd = row['cost']
            stats.search_credits = row['cost'] / self.criteria.tavily_credit_usd
            stats.searches = row['calls']
            stats.held_usd += row['held']
