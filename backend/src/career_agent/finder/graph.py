"""Concurrent title/source branches grade all passing jobs locally."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, fields, replace
from datetime import datetime, timezone
from hashlib import sha256
from itertools import batched, zip_longest
from threading import Event, Lock
import httpx
import json

from ..job_identity import canonical_posting
from ..providers import BudgetStop
from ..posting_guard import clean_posting
from .backlog import APPLIED, Backlog, SEEN, company_key
from .job_key import job_key
from ..ats_schema import parse_deck_posting
from .employer_url import demo_board, destination
from .criteria import JobRecord, rule_checks, title_patterns
from .levels import posting_level
from .decision import decide, from_posting, source_alias
from .seen import seen_jobs, identity_keys
from .roles import role_variants
from .freehire import Freehire
from .overlap import overlap_key
from .outcome import feed_warning, finished_outcome
from .preferences import load_preferences
from .profile import profile_summary, skill_names
from .ranking import prioritize_titles, signals
from .sources import BranchBudget, DOMAINS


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
    """Coordinate duplicate detection across source workers."""
    def __init__(self, backlog):
        self.backlog = backlog
        self.lock = Lock()
        self.stop = Event()
        self.saved_aliases = set()
        self.reason = None

    def halt(self, reason):
        with self.lock:
            self.reason = self.reason or reason
            self.stop.set()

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
        self.pending = []
        self.stream = False
        self.committed = set()
        self.suppressed = set()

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
            stats.jobs_found += 1
        description, flagged = clean_posting(job.description)
        job = replace(job, description=description, posting_flag=flagged or job.posting_flag)
        identity = {'posting_flag': job.posting_flag, 'company': job.company, 'job_title': job.title, 'url': job.url}
        self.event('found', **identity)
        key, company = canonical_posting(job.url), company_key(job.company)
        if not key or not company or job.route != self.source.route:
            self.event('filter_reject', **identity, reason='invalid source identity')
            return
        stable_key = job_key(job.company, job.title, job.url, job.provider_id, location=job.location)
        skip = SEEN if key in self.committed else g.backlog.duplicate_reason(key, company, stable_key)
        if skip:
            if g.history.contains(job):
                self.suppressed.update(identity_keys(job))
            if skip != APPLIED and not g.delivered.contains(job):
                g.backlog.merge_alias(key, job, g.criteria, g.today, g.preferences, g.skills)
            self.event('dedupe_skip', **identity, reason=skip)
            return
        stats.unique += 1
        if g.history.contains(job):
            self.suppressed.update(identity_keys(job))
            self.event('dedupe_skip', **identity, reason='Already seen')
            return
        result = decide(job, g.criteria, g.today, g.preferences, g.skills)
        reason = result.reason if result.decision == 'cut' else None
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
        aliases = {stable_key, key, requisition_key(url) or employer_key, mirror_key(job), *identity_keys(job)} - {None}
        candidate = (job, result, employer, aliases, key, company, stable_key, identity)
        if self.stream and job.description.strip():
            self.commit(*candidate)
        else:
            self.pending.append(candidate)

    def commit(self, job, result, employer, aliases, key, company, stable_key, identity):
        g, stats = self.graph, self.stats
        if not g.admissions.admit(*aliases):
            self.event('dedupe_skip', **identity, reason=SEEN)
            return
        saved = g.backlog.save(g.run_id, job, key, company, rule_checks(job, g.criteria, g.today),
                               decision=result, eligibility_unverified=result.decision == "maybe", employer=employer, identity=stable_key)
        if saved is None:
            self.event('dedupe_skip', **identity, reason=g.backlog.duplicate_reason(key, company, stable_key) or SEEN)
            return
        self.committed.add(key)
        stats.passed_filter += 1
        stats.good_saved += 1
        self.event('save', **identity, job_id=saved, posting_level=asdict(posting_level(job)),
                   position=g.backlog.save_position(g.run_id, saved))
        self.event('judge', **identity, job_id=saved, overall_score=result.score, reason=result.reason, valid=True)

    def run(self):
        g = self.graph
        limit = g.criteria.per_branch_search_budget * getattr(self.source, 'pages_per_search', 1)
        try:
            if g.admissions.stop.is_set():
                return
            self.event('branch_start', search_budget=limit)
            budget = BranchBudget(limit, g.admissions.stop.is_set, self.event, g.patterns, priority=g.priority)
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
        self.preferences = load_preferences(store, scope)
        self.today = datetime.now(timezone.utc)
        if criteria.local_workplace is None:  # Legacy criteria use UTC calendar days.
            self.today = self.today.date()
        self.backlog = Backlog(store, scope)
        self.admissions = Admissions(self.backlog)
        self.history = seen_jobs(store, scope)
        self.delivered = seen_jobs(store, scope, for_delivery=True) if self.history else self.history
        with store.db() as db:
            prior = db.execute('SELECT posting FROM finder_jobs WHERE scope=? AND run_id=?', (scope, run_id))
            for (posting,) in prior:
                job = from_posting(json.loads(posting))
                self.admissions.admit(mirror_key(job), *identity_keys(job))
        self.facts = facts if facts is not None else profile_summary(store, scope)['facts']
        self.skills = skill_names(self.facts)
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
        if active:
            try:
                explicit = list(dict.fromkeys(c.seed_titles + c.target_roles))
                titles = list(dict.fromkeys(explicit + role_variants(c.target_roles)))
                with self.store.db() as db:
                    titles = prioritize_titles(titles, signals(db, self.scope, self.today))
                self.patterns = title_patterns(c, titles)
                # Interleave routes so direct searches can start alongside the board searches.
                # Synonyms must not multiply metered index requests.
                queries = [explicit if source.route in DOMAINS else
                           batched(titles, source.batch_size) if hasattr(source, 'batch_size') else titles
                           for source in active]
                branches = [Branch(self, query, source) for group in zip_longest(*queries)
                            for source, query in zip(active, group) if query is not None]
                self.backlog.archive_expired(c, self.today)
                if not self.admissions.stop.is_set():
                    self.fan_out(branches)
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
        self.store.remove(self.scope, 'finder_retry', self.run_id)
        self.event('rank_started')
        ranked, trimmed = self.backlog.rank(c, self.today, skills=self.skills)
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
            summary['warning'] = f'{overall.judge_invalid} judgments were unreadable after retry. Those jobs were saved unscored.'
        if stopped == 'sources_disabled':
            summary['warning'] = 'Search stopped because all selected sources are disabled.'
        with self.store.db() as db:
            summary['outcome'] = finished_outcome(db, self.scope, self.run_id, summary['overall'])
        if notice := feed_warning(summary['outcome']):
            summary['warning'] = ' '.join(filter(None, (summary.get('warning'), notice)))
        self.event('summary', **{k: v for k, v in summary.items() if k != 'run_id'})
        return ranked, summary

    def fan_out(self, branches):
        if len(branches) == 1 and branches[0].source.route in DOMAINS and not self.history:
            branches[0].stream = True
        with ThreadPoolExecutor(max_workers=min(12, len(branches))) as pool:
            futures = [pool.submit(branch.run) for branch in branches]
            # Wait for all workers (including in-flight requests) before totaling costs and ranking.
            for future in futures:
                future.result()

        # Keep source and query order for independent rows. For competing aliases
        # prefer the strongest evidence before allocating persistent IDs.
        pending = [(branch, row) for branch in branches for row in branch.pending]
        # Connect aliases transitively. A syndicator can share a role key
        # with one listing and the employer URL with another.
        parent = list(range(len(pending)))

        def root(i):
            while i != parent[i]:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        first = {}
        for index, (_, row) in enumerate(pending):
            for alias in row[3]:
                a, b = root(index), root(first.setdefault(alias, index))
                parent[max(a, b)] = min(a, b)

        groups = {}
        for index, item in enumerate(pending):
            groups.setdefault(root(index), []).append(item)

        def priority(item):
            job, result = item[1][:2]
            return (result.decision != 'keep', not job.detail_verified, -result.score,
                    -len(job.description), job.url)

        suppressed = set().union(*(branch.suppressed for branch in branches))
        for group in groups.values():
            branch, row = min(group, key=priority)
            job, result, employer, _, *rest = row
            aliases = set().union(*(candidate[3] for _, candidate in group))
            if not aliases.isdisjoint(suppressed):
                for other, candidate in group:
                    other.event('dedupe_skip', **candidate[-1], reason='Already seen')
                continue
            if len(group) > 1:
                employer = {**employer, 'source_aliases': [
                    source_alias(candidate[0], job.description)
                    for _, candidate in group if candidate is not row]}
            branch.commit(job, result, employer, aliases, *rest)
            for other, candidate in group:
                if candidate is not row:
                    other.event('dedupe_skip', **candidate[-1], reason=SEEN)
        for branch in branches:
            branch.pending.clear()
            branch.event('branch_stop', reason=branch.stop_reason, **branch.stats.report())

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
