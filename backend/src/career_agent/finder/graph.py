"""Concurrent source searches share one admission ledger and a deterministic rules engine."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, fields, replace
from datetime import datetime, timezone
from hashlib import sha256
from itertools import batched, islice, zip_longest
from threading import Event, RLock
from typing import NamedTuple

import httpx

from ..job_identity import canonical_posting
from ..providers import BudgetStop
from ..posting_guard import clean_posting
from .backlog import APPLIED, SKIPPED, Backlog, SEEN, company_key
from .job_key import job_key
from ..ats_schema import parse_deck_posting
from .employer_url import demo_board, destination
from .rules import Decision
from .criteria import JobRecord, record, decide, source_rejection, checks_for
from .levels import posting_level
from .overlap import overlap_key
from .outcome import feed_warning, finished_outcome
from .preferences import eligibility, load_preferences
from .fit import evidence
from .profile import profile_summary, ranking_profile
from .ranking import prioritize_titles, signals
from .sources import BranchBudget, SeedBoards
from .pool import active_ids, eligible_ids, pool_target, replace_pool
from .searches import DEFAULT_SEARCH
from .widening import search_tiers


@dataclass
class Stats:
    scanned: int = 0
    jobs_found: int = 0
    dedupe_skips: int = 0
    filter_rejects: int = 0
    unavailable: int = 0
    judged: int = 0
    judge_invalid: int = 0
    unique: int = 0
    passed_filter: int = 0
    good_saved: int = 0
    searches: int = 0
    llm_usd: float = 0
    held_usd: float = 0

    def add(self, other):
        for f in fields(self):
            setattr(self, f.name, getattr(self, f.name) + getattr(other, f.name))

    def report(self):
        cost = self.llm_usd
        return {**asdict(self), 'cost_usd': cost,
                'cost_per_good_job': cost / self.good_saved if self.good_saved else None}


class Admissions:
    """Deduplicate postings and alternate requisition URLs across workers."""
    def __init__(self, backlog):
        self.backlog = backlog
        self.lock = RLock()
        self.count = 0
        self.stop = Event()
        self.saved_aliases = set()
        self.rejected = set()
        self.reason = None

    def halt(self, reason):
        with self.lock:
            self.reason = self.reason or reason
            self.stop.set()

    def duplicate_reason(self, key, company, identity):
        with self.lock:
            if key in self.saved_aliases:
                return SEEN
            return self.backlog.duplicate_reason(key, company, identity)

    def admit(self, *aliases):
        keys = set(aliases) - {None}
        with self.lock:
            if keys & self.saved_aliases:
                return False
            self.saved_aliases.update(keys)
            return True


class Candidate(NamedTuple):
    job: JobRecord
    key: str
    company: str
    stable_key: str
    decision: Decision
    unverified: bool
    identity: dict


class Branch:
    def __init__(self, graph, title, source):
        self.graph, self.query, self.source = graph, title, source
        self.title = ' / '.join(title) if isinstance(title, tuple) else title
        if len(graph.tiers) > 1:
            self.title += f' · Tier {graph.tier + 1}'
        self.stats = Stats()
        self.stop_reason = None
        self.source_counts_feed = False
        self.pending = []

    def event(self, kind, **payload):
        if kind == 'feed_fetch':
            if 'scanned' in payload:
                self.source_counts_feed = True
                self.stats.scanned += payload['scanned']
                self.stats.jobs_found += payload['title_matches']
        elif kind == 'search':
            self.stats.searches += 1
        elif kind == 'dedupe_skip':
            self.stats.dedupe_skips += 1
        elif kind == 'filter_reject':
            self.stats.filter_rejects += 1
        if kind in ('dedupe_skip', 'filter_reject'):
            reasons = payload.setdefault('rule_reasons', [])
            if not any(reason['action'] == 'cut' for reason in reasons):
                reason = payload['reason']
                state = {APPLIED: 'applied', SKIPPED: 'declined'}.get(reason)
                if state:
                    reasons.append(dict(rule='skip', fact=[state], setting=self.graph.profile.skip, action='cut'))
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
        identity = {'board': job.board, 'posting_flag': job.posting_flag, 'company': job.company, 'job_title': job.title, 'url': job.url}
        if not g.verify:
            self.event('found', **identity)
        key, company = canonical_posting(job.url), company_key(job.company)
        if not key or not company or job.route != self.source.route:
            self.event('filter_reject', **identity, reason='invalid source identity')
            return
        stable_key = job_key(job.company, job.title, job.url, job.provider_id)
        skip = g.admissions.duplicate_reason(key, company, stable_key)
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
        if reason:
            with g.admissions.lock:
                if job in g.admissions.rejected:
                    self.event('dedupe_skip', **identity, reason=SEEN)
                    return
                g.admissions.rejected.add(job)
            self.event('filter_reject', **identity, location=job.location, reason=reason)
            return
        candidate = Candidate(job, key, company, stable_key, decision, unverified, identity)
        if g.verify:
            tier = decision.location_tier if decision.location_tier is not None else len(g.tiers) - 1
            if tier > g.tier:
                g.deferred[tier].append((self, candidate))
                return
            if self.source_counts_feed:
                self.pending.append(candidate)
                return
        self.save(candidate, self.resolve(job))

    def resolve(self, job):
        try:
            employer = destination(job.url, job.apply_url, transport=getattr(self.source, 'transport', None),
                                   direct_apply=job.direct_apply)
        except (ValueError, httpx.HTTPError):
            employer = {}
        url = employer.get('employer_url', '')
        if demo_board(url=url):
            return None
        if self.graph.verify:
            if not url or (self.graph.criteria.auto_apply_only and not parse_deck_posting(url)):
                return None
            live = self.graph.verify(replace(job, url=url))
            if live is None:
                return f"{employer['ats']} verification temporarily unavailable"
            if not live:
                return None
        return employer

    def flush(self):
        g = self.graph
        pending, self.pending = self.pending, []
        pending.sort(key=lambda c: (-g.timestamp(c.job), c.decision.rank))
        candidates = iter(pending)
        while not g.admissions.stop.is_set():
            size = min(8, g.target - g.admissions.count)
            batch = list(islice(candidates, size))
            if not batch:
                break
            for candidate, employer in zip(batch, g.probes.map(self.resolve, (c.job for c in batch))):
                self.save(candidate, employer)

    def save(self, candidate, employer):
        g, stats = self.graph, self.stats
        job, key, company, stable_key, decision, unverified, identity = candidate
        if isinstance(employer, str):
            self.event('verification_pending', **identity, reason=employer)
            return
        if employer is None:
            stats.unavailable += 1
            self.event('filter_reject', **identity, reason='posting link unavailable')
            return
        url = employer.get('employer_url', '')
        if g.verify:
            job = replace(job, detail_verified=True)
        employer_key = canonical_posting(url)
        if employer_key and employer_key != key and (reason := g.backlog.duplicate_reason(employer_key, company, stable_key)):
            self.event('dedupe_skip', **identity, reason=reason)
            return
        if (g.criteria.auto_apply_only and job.route in ('freehire_search', 'linkedin_guest_search')
                and not parse_deck_posting(url)):
            self.event('filter_reject', **identity, reason='No verified auto-apply destination')
            return
        with g.admissions.lock:
            if g.admissions.stop.is_set():
                return
            # Only claim aliases after checks, so an ineligible location cannot suppress a remote opening.
            if not g.admissions.admit(key, stable_key, requisition_key(url) or employer_key, mirror_key(job)):
                self.event('dedupe_skip', **identity, reason=SEEN)
                return
            saved = g.backlog.save(g.run_id, job, key, company, checks_for(decision),
                                   eligibility_unverified=unverified, employer=employer, identity=stable_key, candidate=g.candidate)
            if saved is None:
                self.event('dedupe_skip', **identity, reason=g.backlog.duplicate_reason(key, company, stable_key) or SEEN)
                return
            g.admissions.count += 1
            if g.admissions.count >= g.target:
                g.admissions.halt('target_reached')
        stats.passed_filter += 1
        stats.good_saved += 1
        self.event('save', **identity, job_id=saved, posting_level=asdict(posting_level(job)),
                   position=g.backlog.save_position(g.run_id, saved))

    def run(self, *, one_batch=False):
        g = self.graph
        limit = g.criteria.per_branch_search_budget * getattr(self.source, 'pages_per_search', 1)
        try:
            if g.admissions.stop.is_set():
                return
            self.event('branch_start', search_budget=limit)
            budget = BranchBudget(limit, g.admissions.stop.is_set, self.event, priority=None if g.verify else g.priority,
                                  page_done=None if one_batch else self.flush)
            rows = iter(self.source.search(self.query, g.tiers[g.tier], budget)) if limit else iter(())
            while not g.admissions.stop.is_set():
                job = next(rows, None)
                if job is None:
                    self.flush()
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
    def __init__(self, store, scope, run_id, criteria, sources, *, facts=None, verify=None):
        self.store, self.scope, self.run_id = store, scope, run_id
        self.criteria, self.sources = criteria, sources
        self.verify = verify
        run = store.get_run(scope, run_id) or {}
        self.search_id = run.get('search_id', DEFAULT_SEARCH)
        self.daily_discovery = bool(run.get('discovery_day'))
        with store.db() as db:
            self.target = run.get('pool_target') or pool_target(db, scope, self.search_id)
        self.tiers = search_tiers(criteria) if verify else [criteria]
        self.deferred = [[] for _ in self.tiers]
        self.preferences = load_preferences(store, scope)
        self.today = datetime.now(timezone.utc)
        if criteria.local_workplace is None:  # Legacy criteria use UTC calendar days.
            self.today = self.today.date()
        self.backlog = Backlog(store, scope, self.search_id)
        self.admissions = Admissions(self.backlog)
        self.facts = facts if facts is not None else profile_summary(store, scope)['facts']
        self.priority = overlap_key(self.facts, self.preferences)

    @staticmethod
    def timestamp(job):
        try:
            posted = datetime.fromisoformat(job.posted_at)
            stamp = (posted if posted.tzinfo else posted.replace(tzinfo=timezone.utc)).timestamp()
        except (TypeError, ValueError, OverflowError):
            stamp = 0
        return stamp

    def refresh(self):
        rows, _ = self.backlog.rank(self.criteria, self.today, profile=self.profile, inventory=True)
        with self.store.db() as db:
            eligible = eligible_ids(db, self.scope, [row['id'] for row in rows], self.search_id, rediscover=True)
            rows = [row for row in rows if row['id'] in eligible]
            previous = active_ids(db, self.scope, self.search_id)
            if previous is None:
                replace_pool(db, self.scope, [], self.run_id, self.search_id)
        kept = []

        def live(row):
            if row['run_id'] == self.run_id and row.get('detail_verified'):
                return True
            job = record(row)
            url = row.get('employer_url') or job.url
            if eligibility(job, self.preferences, self.criteria.rule_profile)[0]:
                return False
            if self.criteria.auto_apply_only and not parse_deck_posting(url):
                return False
            return self.verify(replace(job, url=url))

        for batch in batched(rows, 8):
            if len(kept) >= self.target:
                break
            for row, ok in zip(batch, self.probes.map(live, batch)):
                if ok is None:
                    self.event("verification_pending", job_id=row["id"], board=row.get("board"))
                    if previous and row["id"] in previous:
                        kept.append(row["id"])
                elif ok:
                    kept.append(row['id'])
                else:
                    self.event('unavailable', job_id=row['id'])
        with self.store.db() as db:
            replace_pool(db, self.scope, kept[:self.target], self.run_id, self.search_id)
            self.admissions.count = len(active_ids(db, self.scope, self.search_id))
        if self.admissions.count >= self.target:
            self.admissions.halt('target_reached')

    def event(self, kind, **payload):
        self.store.event(self.scope, self.run_id, 'finder_' + kind, {'cost_usd': 0, **payload})

    def run(self):
        c = self.criteria
        c.validate_for_run()
        self.profile = ranking_profile(c.profile, self.facts)
        self.candidate = evidence(self.store, self.scope, self.profile)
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
                    titles = prioritize_titles(titles, signals(db, self.scope, self.today, self.search_id))
                self.backlog.archive_expired(c, self.today)
                with ThreadPoolExecutor(max_workers=8) as self.probes:
                    if self.verify and not self.daily_discovery:
                        self.refresh()
                    for self.tier, deferred in enumerate(self.deferred):
                        if self.admissions.stop.is_set():
                            break
                        for branch, candidate in deferred:
                            branch.pending.append(candidate)
                        for branch in branches:
                            branch.flush()
                        if self.admissions.stop.is_set():
                            break
                        sources = [source for source in active if not self.tier or
                                   source.route not in ('ats_board_seed', 'public_boards')]
                        queries = [batched(titles, source.batch_size) if hasattr(source, 'batch_size') else titles
                                   for source in sources]
                        current = [Branch(self, query, source) for group in zip_longest(*queries)
                                   for source, query in zip(sources, group) if query is not None]
                        if self.daily_discovery and c.seed_boards:
                            # Rank all followed boards together before a fast source can fill today's pool.
                            for branch in current:
                                if isinstance(branch.source, SeedBoards):
                                    first, branch.source = branch.source.split_followed(c)
                                    followed = Branch(self, branch.query, first)
                                    branches.append(followed)
                                    followed.run(one_batch=True)
                        branches.extend(current)
                        if current:
                            self.fan_out(current)
                    if self.verify and self.daily_discovery:
                        self.refresh()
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
        summary = {'run_id': self.run_id, 'stop_reason': stopped, 'target_count': self.target, 'pool_count': len(ranked),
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
            for future in futures:
                future.result()
