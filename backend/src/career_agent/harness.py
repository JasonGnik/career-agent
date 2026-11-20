"""Opportunity discovery: compact context, batched tools, goal-driven decisions."""
import hashlib
import json
import math
import re
import time
from pathlib import Path
from urllib.parse import urlsplit
from .models import DiscoverySubmission, DiscoveryResult, MemoryInput, ReadPostings
from .providers import AnthropicProvider, BudgetStop
from .store import now
from .learning import evaluate_job, preference_episode_allowed
from .postings import inspect_posting, validated_checks
from .search_policy import posting_identity, linkedin_host
from .browser_source import BrowserStop
from .job_identity import job_identity_keys, identity_metadata
from .filters import annotate_checks, is_required, match_summary, preferred_locations

AGENTS = Path(__file__).resolve().parents[3] / 'agents/opportunity'
VERSION = 'opportunity-v0.13'
MAX_TURNS = 8
MAX_SEARCHES = 3
MAX_READS = 3
SUBMISSION_SCHEMA = DiscoverySubmission.model_json_schema()
# The model selects evidence, while the harness already owns posting identity
# and text. Avoid paying it to copy those fields back on every submission.
result_schema = SUBMISSION_SCHEMA['$defs']['DiscoveryResult']
for field in ('title', 'url', 'location', 'description', 'experience_level'):
    result_schema['properties'].pop(field, None)
result_schema['required'] = ['source_id', 'reason', 'evidence_quote']
result_schema['properties']['company']['description'] = 'Only needed if the inspected source has no employer metadata.'
SUBMISSION_SCHEMA['properties']['rejected'] = {
    'type': 'array', 'maxItems': 30, 'items': {'type': 'object',
        'properties': {'source_id': {'type': 'string'}, 'reason': {'type': 'string', 'maxLength': 300}},
        'required': ['source_id', 'reason', 'category'], 'additionalProperties': False}}
SUBMISSION_SCHEMA['properties']['rejected']['items']['properties'].update({
    'category': {'type': 'string', 'enum': ['hard_filter_conflict', 'policy_exclusion', 'off_target_role', 'closed', 'already_applied', 'not_reviewed', 'source_identity_conflict'],
                 'description': 'Hard conflicts need posting evidence. policy_exclusion requires saved unknown_policy=exclude and unknown inspected checks. Not reviewed stays pending.'},
    'evidence_quote': {'type': 'string', 'maxLength': 500, 'description': 'Required exact body excerpt for source_identity_conflict: the description identifies a different employer than the header, not a mere vendor/product mention. Otherwise optional. Off-target judgments stay visible for relevance review.'}})
QUERY = {'type': 'object', 'properties': {'query': {'type': 'string', 'minLength': 1, 'maxLength': 300}}, 'required': ['query'], 'additionalProperties': False}
SEARCH_QUERY = {**QUERY, 'properties': {**QUERY['properties'], 'location': {'type': 'string', 'maxLength': 200, 'description': 'One saved location. Required for LinkedIn when multiple locations are saved. A job may match ANY selected location.'}, 'cursor': {'type': 'string', 'maxLength': 100, 'description': 'Optional issued LinkedIn cursor; keep the same query and location.'}}}
TOOLS = [
    {'name': 'search_jobs', 'description': 'Find a batch of up to ten posting leads in one search. Returns source evidence, not resume assessments. An issued cursor gets more leads from the same LinkedIn search.', 'input_schema': SEARCH_QUERY},
    {'name': 'read_postings', 'description': 'Read a batch of observed source IDs before selecting jobs. Returns page text, closure signals or read failures. Leads with cached_read_status=page_checked can be read without browser navigation even when navigation allowance is zero.', 'input_schema': ReadPostings.model_json_schema()},
    {'name': 'retrieve_memory', 'description': 'Retrieve relevant search preferences, feedback, Opportunity lessons and episodes when prior context would help.', 'input_schema': QUERY},
    {'name': 'load_skill', 'description': 'Load optional procedural guidance or its source-specific reference.', 'input_schema': {'type': 'object', 'properties': {'name': {'type': 'string', 'enum': ['discovery', 'web-search']}}, 'required': ['name'], 'additionalProperties': False}},
    {'name': 'retain_memory', 'description': 'Keep a useful preference, procedural lesson or source observation with an exact excerpt from retrieved evidence. Candidate biography is outside discovery.', 'input_schema': MemoryInput.model_json_schema()},
    {'name': 'submit_jobs', 'description': 'Save matching jobs toward the requested target. Accepted jobs accumulate. Finishes when target is reached or a run limit is reached; otherwise reports remaining work. Return source_id, a short reason and an exact evidence_quote; posting identity and text are filled from the source. Add other fields only when needed. Optional rejection entries are checked independently. Never submit known conflicts.', 'input_schema': SUBMISSION_SCHEMA},
]


def matches_observed_url(submitted, observed):
    if submitted == observed:
        return True
    # Models may omit LinkedIn's tracking query. Compare verified posting IDs,
    # never title slugs or arbitrary third-party redirect URLs.
    try:
        urls = [urlsplit(submitted), urlsplit(observed)]
        if any(p.scheme != 'https' or not linkedin_host((p.hostname or '').lower())
               or p.username is not None or p.password is not None or p.port not in (None, 443) for p in urls):
            return False
        identity = posting_identity(observed)
        return bool(identity and identity.startswith('linkedin:') and posting_identity(submitted) == identity)
    except ValueError:
        return False


def retrieve(store, scope, query, facts=None):
    words = set(re.findall(r'\w{3,}', query.casefold()))
    def matches(value):
        return bool(words.intersection(re.findall(r'\w{3,}', value.casefold())))
    def eligible(e):
        d = e['details']
        return d.get('mode') != 'rehearsal' and d.get('source') != 'fixtures' and not d.get('job_id', '').startswith('fixture:') and (d.get('kind') != 'user_feedback' or preference_episode_allowed(store, scope, e['id']))
    episodes = store.search_episodes(scope, 'opportunity', query, limit=5, predicate=eligible)
    return {'facts': [f for f in store.all(scope, 'fact') if f.get('kind') == 'preference' and matches(f['text'])][:5],
            'agent_facts': [f for f in store.all(scope, 'agent_fact') if f.get('agent') == 'opportunity' and matches(f['text'])][:5],
            'procedures': [f for f in store.active_procedures(scope, 'opportunity') if f.get('agent', 'opportunity') == 'opportunity' and matches(f['text'])][:3],
            'episodes': [{k: e[k] for k in ('id', 'summary', 'created_at')} for e in episodes]}


def observed_experience_level(page):
    """An explicit source level, never a model inference from required years."""
    aliases = {'entry': 'entry', 'entry level': 'entry', 'associate': 'associate',
               'internship': 'internship', 'mid_senior': 'mid_senior', 'mid-senior level': 'mid_senior',
               'director': 'director', 'executive': 'executive'}
    value = str(page.get('experience_level') or '').strip().casefold()
    if value in aliases: return aliases[value]
    label = re.search(r'(?im)^\s*#*\s*seniority level\s*\n+\s*([^\n]+)', page.get('content', ''))
    if label: return aliases.get(label[1].strip().casefold())
    title = page.get('title', '')
    if re.search(r'(?i)\b(?:senior|sr\.?|principal)\b', title): return 'mid_senior'
    if re.search(r'(?i)\bdirector\b', title): return 'director'
    if re.search(r'(?i)\bassociate\b', title): return 'associate'
    if re.search(r'(?i)\bentry[ -]level\b', title): return 'entry'
    if re.search(r'(?i)\bintern(?:ship)?\b', title): return 'internship'
    band_levels = {band['level'] for band in compensation_level_bands(page)}
    if len(band_levels) == 1: return next(iter(band_levels))
    return None


def compensation_level_bands(page):
    """Explicit level headings in compensation, never years or salary magnitude."""
    content = page.get('content', '')
    start = re.search(r'(?im)^[ \t#]*(?:base salary|compensation(?: and benefits)?|salary(?: range)?)[ \t:]*$', content)
    if not start: return []
    section = content[start.end():]
    end = re.search(r'(?im)^[ \t#]*(?:benefits(?: & perks)?|equal opportunity.*|on being remote|what you.ll receive)[ \t:]*$', section)
    if end: section = section[:end.start()]
    labels = list(re.finditer(r'(?im)^[ \t#]*(entry[ -]level|junior|associate|mid[ -]level|senior(?:[ -]level)?|internship|director|executive)[ \t:]*$', section))
    bands = []
    for index, label in enumerate(labels):
        next_start = labels[index+1].start() if index+1 < len(labels) else len(section)
        following = section[label.end():min(next_start, label.end()+350)]
        money = re.search(r'(?:[$£€]\s*\d[\d,.]*|\b\d[\d,.]*\s*(?:USD|CAD|EUR|GBP)\b)', following)
        if not money: continue
        name = label[1].casefold()
        level = 'mid_senior' if name.startswith(('mid', 'senior')) else 'entry' if name.startswith(('entry', 'junior')) else name
        bands.append({'level': level, 'label': label[1], 'quote': section[label.start():label.end()+money.end()].strip()})
    return bands


def discovery_checks(job, page, prefs):
    checks = validated_checks(job, page, prefs)
    selected = set(prefs.get('experience_levels', []))
    bands = compensation_level_bands(page)
    if selected and bands and not selected.intersection(band['level'] for band in bands):
        checks.append({'filter': 'source_compensation_seniority', 'status': 'conflict',
            'detail': 'Explicit compensation level bands do not include selected levels: '+', '.join(band['label'] for band in bands),
            'evidence_quotes': [band['quote'] for band in bands]})
    return annotate_checks(checks, prefs)


def source_quality_holds(page):
    """Narrow source contradictions need review, not an invented fit decision."""
    text = page.get('content', '')
    holds = []
    partner = re.search(r'(?i)\b(?:this\s+)?(?:position|role|job) is (?:listed|posted|advertised) on behalf of (?:a|an|our) (?:partner company|client)(?:\s*[,;]?\s*(?:who|which)\b[^.!?\n]{0,200})?\s*[.!?]', text)
    if partner:
        holds.append({'rule': 'unnamed_hiring_employer', 'reason': 'Listing identifies the poster as an intermediary but does not name the hiring employer in that disclosure; resolve employer identity before research or writing.', 'quote': partner[0]})
    location = re.search(r'(?im)^[ \t#]*(?:where you.ll work|work(?:place)? location|working location|location and work arrangement)[ \t:]*\n', text)
    if location and page.get('remote_status') == 'remote':
        paragraph = text[location.end():].lstrip().split('\n', 1)[0]
        onsite = re.search(r'(?i)(?:^|(?<=[.!?])\s+)([^.!?\n]{0,100}\b(?:labs?|team|role|position)\s+(?:works?|is based|will be based|operates?)\s+in[ -]person\b[^.!?\n]*[.!?]?)', paragraph)
        if onsite and not re.search(r'(?i)occasionally|retreat|optional|not required', onsite[1]):
            holds.append({'rule': 'contradictory_workplace', 'reason': 'Remote header conflicts with an in-person statement in the work-location section; confirm whether it applies to this role.', 'quote': onsite[1].strip()})
    return holds


def execute(store, run, provider=None, source_loader=None, page_reader=None):
    scope, run_id, payload = run['scope'], run['id'], run['payload']
    prefs = payload['snapshot']['preferences']
    feedback_context = payload['snapshot'].get('feedback_memories', [])
    context = {'preferences': prefs, 'max_results': payload.get('max_results', 3), 'jobs': []}
    extra_batches = max(0, math.ceil(context['max_results'] / 5) - 1)
    # An explicit Resume grants another bounded work window, not a reset of
    # completed work, browser allowance, or the cumulative per-run spending cap.
    attempts = 1 + min(max(int(payload.get('resume_attempts', 0)), 0), 2)
    max_turns, max_searches, max_reads = (attempts * n for n in
        (MAX_TURNS + 4 * extra_batches, MAX_SEARCHES + extra_batches, MAX_READS + extra_batches))
    from .harness_contracts import record_contract
    config = record_contract(store, scope, run_id, 'opportunity', max_results=context['max_results'], model=getattr(provider, 'model', None))
    store.event(scope, run_id, 'execution_limits', {'model_turns':max_turns,'search_calls':max_searches,'read_batches':max_reads,'resume_attempts':attempts-1})
    checkpoint = payload.get('discovery_checkpoint', {})
    leads, pages, cache, memory_sources = checkpoint.get('leads', {}), checkpoint.get('pages', {}), {}, {}
    continuations = checkpoint.get('continuations', {})
    searches, reads, writes = (checkpoint.get(k, 0) for k in ('searches', 'reads', 'writes'))
    submitted = None
    accepted_jobs = {j['id']: j for j in payload.get('jobs', [])} if checkpoint else {}
    rejected_jobs = checkpoint.get('rejected_jobs', {})
    deferred_jobs = checkpoint.get('deferred_jobs', {})
    inspected_decisions = set()
    no_tool_turns = 0
    stalled_tool_turns = 0
    excluded_ids=set(payload.get('exclude_job_ids', []))
    applied_ids, applied_urls = set(), set()
    excluded_urls = set().union(*(job_identity_keys(j) for j in store.all(scope, 'job') if j['id'] in excluded_ids))
    # Only actual or explicitly reported submissions exclude repeat applications.
    # Preparing a packet is not applying, including a withdrawn preparation.
    for item in store.all(scope, 'application'):
        if item.get('status') in {'applied', 'submitted', 'interview', 'offer', 'accepted', 'rejected'} or (item.get('status') == 'withdrawn' and item.get('submitted_at')):
            if item.get('job_id'): applied_ids.add(item['job_id'])
            applied_urls.update(job_identity_keys(item))
            saved = store.get(scope, 'job', item.get('job_id', ''))
            if saved: applied_urls.update(job_identity_keys(saved))
    step = checkpoint.get('step', 0)
    started = time.monotonic()
    browser_limits = {}
    quarantined_jobs = {j['id']: j for j in store.all(scope, 'job') if j.get('review_status') == 'blocked'}

    def quarantined(row):
        if row.get('id') in quarantined_jobs: return True
        identity = posting_identity(row.get('url', ''))
        return bool(identity and any(posting_identity(j.get('url', '')) == identity for j in quarantined_jobs.values()))

    def pending_ids():
        return {id for id, row in leads.items() if id not in accepted_jobs and id not in rejected_jobs and not quarantined(row)}

    def refresh_browser_limits():
        if payload['source'] == 'linkedin_browser':
            from .browser_source import browser_status
            status = browser_status(store)
            browser_limits.update(searches_remaining=max(0, status.get('search_limit', 0)-status.get('searches_used', 0)),
                                  posting_reads_remaining=max(0, status.get('posting_read_limit', 0)-status.get('posting_reads_used', 0)-payload.get('reserved_application_reads',0)))

    def save_checkpoint():
        store.finish(scope, run_id, 'running', {'discovery_checkpoint': {'leads': leads, 'pages': pages,
            'rejected_jobs': rejected_jobs, 'deferred_jobs': deferred_jobs, 'continuations': continuations, 'searches': searches, 'reads': reads, 'writes': writes, 'step': step},
            'jobs': list(accepted_jobs.values()), 'goal': progress()})

    def available_continuations():
        return [c for c in continuations.values() if not c.get('requires_navigation') or browser_limits.get('searches_remaining', 0) > 0]

    def progress():
        return {'target_count': context['max_results'], 'accepted_count': len(accepted_jobs),
                'remaining_count': max(0, context['max_results'] - len(accepted_jobs)),
                'searches_remaining': min(max(0, max_searches-searches), browser_limits.get('searches_remaining', max_searches)),
                'read_batches_remaining': max(0, max_reads-reads),
                'decisions_remaining': max(0, max_turns-step),
                'accepted_ids': list(accepted_jobs),
                'unreviewed_ids': sorted(pending_ids()),
                'held_for_review_count': sum(quarantined(row) for row in leads.values()),
                **({'available_continuations': available_continuations(), 'browser_search_navigations_remaining': browser_limits['searches_remaining']} if browser_limits else {}),
                **({'browser_posting_reads_remaining': browser_limits['posting_reads_remaining']} if browser_limits else {})}

    def endpoint():
        if len(accepted_jobs) >= context['max_results']: return 'target_reached'
        unreviewed = pending_ids()
        cached_available = {id for id in unreviewed if id not in pages and leads[id].get('cached_read_status') == 'page_checked'} if browser_limits else set()
        readable_available = {id for id in unreviewed-inspected_decisions if pages.get(id, {}).get('read_status') == 'page_checked'} | cached_available
        if browser_limits and progress()['searches_remaining'] <= 0 and browser_limits['posting_reads_remaining'] <= 0 and not readable_available:
            return 'browser_limit'
        if progress()['searches_remaining'] <= 0 and not unreviewed and not available_continuations(): return 'search_limit'
        if reads >= max_reads and not readable_available and not any(pages.get(id, {}).get('read_status') == 'page_checked' for id in unreviewed): return 'page_read_limit'
        if step >= max_turns: return 'decision_limit'
        return None

    def reject(source_id, reason, origin='model'):
        row = leads.get(source_id, {})
        decision = {'source_id': source_id, 'title': row.get('title', ''), 'url': row.get('url', ''),
                    'reason': reason[:500], 'origin': origin}
        rejected_jobs[source_id] = decision
        deferred_jobs.pop(source_id, None)
        store.event(scope, run_id, 'candidate_rejected', decision)
        return decision

    def defer(source_id, reason, origin='model'):
        row = leads.get(source_id, {})
        decision = {'source_id': source_id, 'title': row.get('title', ''), 'url': row.get('url', ''),
                    'reason': reason[:500], 'origin': origin, 'inspected': pages.get(source_id, {}).get('read_status') == 'page_checked'}
        deferred_jobs[source_id] = decision
        store.event(scope, run_id, 'candidate_deferred', decision)
        return decision

    def hold_for_review(id, reason, quote, origin, rule=None):
        page = pages[id]
        previous = store.get(scope, 'job', id) or {}
        blocked = {**leads[id], **previous, 'review_status': 'blocked', 'review_origin': origin,
            'review_reason': reason, 'review_evidence': {'header_employer': page.get('company'), 'quote': quote,
                'url': page['url'], 'observed_at': page.get('observed_at'), 'run_id': run_id,
                **({'rule': rule} if rule else {})},
            'first_seen_at': previous.get('first_seen_at', now())}
        store.put(scope, 'job', id, blocked)
        quarantined_jobs[id] = blocked
        accepted_jobs.pop(id, None)
        return defer(id, reason, 'model_reported_identity_conflict' if origin == 'model_reported' else 'source_quality_review')

    def assess_rejection(decision):
        id, category = decision['source_id'], decision.get('category')
        if id in rejected_jobs: return None
        page = pages.get(id, {})
        supported, reason = False, decision['reason']
        if category == 'source_identity_conflict':
            quote = decision.get('evidence_quote', '')
            if page.get('read_status') == 'page_checked' and len(quote.strip()) >= 10 and quote in page.get('content', ''):
                return hold_for_review(id, reason, quote, 'model_reported')
            return defer(id, 'Employer contradiction requires an exact inspected body quote; source remains pending.', 'output_repair_needed')
        if category == 'already_applied':
            supported = id in applied_ids or posting_identity(leads[id]['url']) in applied_urls
        elif category == 'closed':
            supported = page.get('read_status') == 'closed'
        elif category == 'hard_filter_conflict' and page.get('read_status') == 'page_checked':
            observed = {'company': 'Unknown', **page, 'description': page.get('content', ''), 'experience_level': observed_experience_level(page)}
            conflicts = [c for c in discovery_checks(observed, page, prefs) if c['status'] == 'conflict' and is_required(c)]
            supported = bool(conflicts)
            if supported: reason = '; '.join(c['filter'] + ': ' + c['detail'] for c in conflicts)
        elif category == 'policy_exclusion' and page.get('read_status') == 'page_checked':
            observed = {'company': 'Unknown', **page, 'description': page.get('content', ''), 'experience_level': observed_experience_level(page)}
            unknowns = [c['filter'] for c in discovery_checks(observed, page, prefs) if c['status'] == 'unknown' and is_required(c)]
            supported = prefs.get('unknown_policy') == 'exclude' and bool(unknowns)
            if supported: reason = 'Saved strict-unknown policy excludes unverified ' + ', '.join(unknowns)
        elif category == 'off_target_role' and page.get('read_status') == 'page_checked':
            # Role judgment is useful for prioritization, but cannot establish a
            # user disqualifier. Keep it visible for review, not silently rejected.
            inspected_decisions.add(id)
            return defer(id, reason, 'role_review')
        if supported:
            result = reject(id, reason, 'model_role_judgment' if category == 'off_target_role' else 'user_policy' if category == 'policy_exclusion' else 'verified_rejection')
            result['category'] = category
            return None
        explanation = 'Not reviewed; read the cached posting before deciding.' if leads[id].get('cached_read_status') == 'page_checked' and id not in pages else 'No supported rejection established; retain for review.'
        if category == 'hard_filter_conflict' and page.get('read_status') == 'page_checked':
            explanation = 'Saved search settings and inspected evidence do not establish this hard-filter conflict. Required years do not establish seniority; missing level follows unknown_policy. Submit a relevant match with unknowns or inspect other leads.'
        if page.get('read_status') == 'page_checked': inspected_decisions.add(id)
        return defer(id, explanation)

    def funnel():
        return {'leads': len(leads), 'pages_read': sum(p.get('read_status') in ('page_checked', 'closed', 'unreadable') for p in pages.values()), 'accepted': len(accepted_jobs),
                'rejected': len(rejected_jobs), 'unreviewed': len(pending_ids()), 'held_for_review': sum(quarantined(row) for row in leads.values())}

    def finish(reason, note=''):
        for id in set(leads)-set(accepted_jobs)-set(rejected_jobs)-set(deferred_jobs):
            defer(id, 'Inspected; decision pending at the run endpoint.' if pages.get(id, {}).get('read_status') == 'page_checked' else 'Not inspected before the run endpoint.', 'run_endpoint')
        rows = sorted(accepted_jobs.values(), key=lambda j: ({'strong_match': 0, 'needs_review': 1, 'stretch': 2, 'poor_fit': 3}.get(j.get('fit', {}).get('label'), 1), len(j.get('preference_tradeoffs', [])), -sum(c['status'] == 'clear' and not is_required(c) for c in j.get('filter_checks', []))))
        status = 'completed' if reason == 'target_reached' else 'partial'
        summary = f"Found {len(rows)} of {context['max_results']} requested jobs. "
        summary += 'Target reached.' if reason == 'target_reached' else f"Stopped at {reason.replace('_', ' ')}."
        evaluation = {'result_limit': 'passed', 'target': 'met' if status == 'completed' else 'not_met',
                      'source_quotes': 'passed' if rows else 'no_results', 'posting_read': 'passed' if rows else 'no_results',
                      'known_conflicts': 'none_detected', 'availability': 'not_certified',
                      'relevance': 'needs_human_review', 'rubric': 'discovery-v3'}
        store.event(scope, run_id, 'evaluation', evaluation)
        store.finish(scope, run_id, status, {'jobs': rows, 'summary': summary, 'agent_note': note[:2000],
            'stop_reason': reason, 'goal': progress(), 'discovery_funnel': funnel(), 'rejections': list(rejected_jobs.values()), 'deferred': list(deferred_jobs.values()), 'result_type': 'discovery', 'assessments': [],
            'evaluation': evaluation, 'duration_ms': round((time.monotonic()-started)*1000), 'finished_at': now()})
        store.episode(scope, run_id, summary, {'run_id': run_id, 'mode': payload['mode'], 'source': payload['source'],
                      'job_ids': list(accepted_jobs), 'stop_reason': reason})
        from .consolidation import record_run_memory
        record_run_memory(store, scope, 'opportunity', run_id)
        store.event(scope, run_id, 'run_finished', {'status': status, 'summary': summary, 'stop_reason': reason,
                    'goal': progress(), 'discovery_funnel': funnel(), 'cost': store.run_cost(scope, run_id)})
    try:
        if payload['mode'] != 'anthropic':
            raise ValueError('Only live model runs are supported')
        for id, row in list(leads.items()):
            if quarantined(row):
                accepted_jobs.pop(id, None)
                rejected_jobs.pop(id, None)
                defer(id, 'Source is blocked pending employer-identity review.', 'source_review_required')
        if checkpoint and payload['source'] == 'linkedin_browser':
            from .browser_source import _cache_refresh_reason
            invalid = [id for id, page in pages.items() if _cache_refresh_reason(page)]
            for id in invalid:
                pages.pop(id, None)
                accepted_jobs.pop(id, None)
                rejected_jobs.pop(id, None)
                if not quarantined(leads.get(id, {})): deferred_jobs.pop(id, None)
                if id in leads: leads[id].update(cached_read_status='stale', needs_refresh=True)
            if invalid:
                store.event(scope, run_id, 'checkpoint_evidence_invalidated', {'source_ids': invalid,
                    'reason': 'Expired or earlier-parser posting evidence must be inspected again; counters preserved'})
        provider = provider or AnthropicProvider(store, scope, run_id, search_required=payload['source'] == 'web')
        store.event(scope, run_id, 'run_started', {'agent': 'opportunity', 'harness_version': VERSION, 'max_results': context['max_results'], 'source': payload['source'], 'max_turns': max_turns, 'max_searches': max_searches, 'max_read_batches': max_reads})
        store.event(scope, run_id, 'retrieval_gate', {'decision': 'retrieve' if feedback_context else 'skip', 'reason': 'Load explicit recent search feedback.' if feedback_context else 'Search settings suffice initially; the agent may request relevant memory.', 'memory_ids': [m['id'] for m in feedback_context]})
        store.event(scope, run_id, 'context', {'resume_included': False, 'facts_loaded': 0, 'skills_loaded': [], 'available_skills': ['discovery'], 'provider': provider.name})
        seeded = []
        if payload['source'] == 'linkedin_browser':
            from .browser_source import cached_leads
            refresh_browser_limits()
            for lead in cached_leads(store, prefs):
                leads[lead['id']] = lead
                if quarantined(lead):
                    defer(lead['id'], 'Source is blocked pending employer-identity review.', 'source_review_required')
                elif lead['id'] in excluded_ids:
                    reject(lead['id'], 'Previously discovered; this workflow requests a new job', 'workflow_exclusion')
                elif lead['id'] in applied_ids or posting_identity(lead['url']) in applied_urls:
                    reject(lead['id'], 'Already applied: explicit application record', 'application_record')
                else:
                    seeded.append({**lead, 'content': lead.get('content', '')[:1500]})
            context['jobs'] = seeded
            store.event(scope, run_id, 'browser_seeded', {'source_ids': [j['id'] for j in seeded], 'goal_progress': progress(), 'note': 'Reusing this milestone’s observed leads; inspect against current settings'})
        if checkpoint:
            seeded = [{**lead, 'content': lead.get('content', '')[:1000], 'cached_read_status': pages.get(id, {}).get('read_status', lead.get('cached_read_status', 'not_read'))} for id, lead in leads.items() if id in pending_ids()]
            context['jobs'] = seeded
            store.event(scope, run_id, 'discovery_resumed', {'accepted_ids': list(accepted_jobs), 'pending_ids': [r['id'] for r in seeded], 'previous_decisions': step})
        messages = [{'role': 'user', 'content': json.dumps({'goal': f"Find {context['max_results']} matching jobs; continue until the target or a run endpoint is reached", 'search_settings': prefs, **({'user_feedback': feedback_context} if feedback_context else {}), 'search_source': payload['source'], 'max_results': context['max_results'], 'today_utc': now()[:10], **({'available_leads': seeded, 'goal_progress': progress()} if payload['source'] == 'linkedin_browser' or checkpoint else {})})}]
        system = (AGENTS / 'system.md').read_text()
        if endpoint() == 'target_reached':
            finish('target_reached')
            return
        for step in range(step + 1, max_turns + 1):
            if endpoint() == 'browser_limit':
                finish('browser_limit')
                return
            context['progress'] = progress()
            store.finish(scope, run_id, 'running', {'goal': progress(),
                'summary': f"Found {len(accepted_jobs)} of {context['max_results']} requested jobs; discovering matches."})
            store.event(scope, run_id, 'goal_progress', progress())
            run_tools = TOOLS
            if payload['source'] == 'linkedin_browser':
                run_tools = [{**tool, 'description': 'Search LinkedIn with role keywords only. Other saved filters are requested separately, not guaranteed applied. New searches remaining: ' + str(progress()['searches_remaining']) + '. Issued cursors in goal_progress.available_continuations retrieve more leads from the SAME search, including cached batches when new searches remaining is zero. Use the exact query, location and cursor shown there.'} if tool['name'] == 'search_jobs' else tool for tool in TOOLS]
                if progress()['searches_remaining'] == 0 and not available_continuations():
                    run_tools = [tool for tool in run_tools if tool['name'] != 'search_jobs']
            reply = provider.respond(messages, run_tools, system, context)
            store.event(scope, run_id, 'model_turn', {'step': step, 'call_id': reply.call_id, 'blocks': reply.blocks, 'stop_reason': reply.stop_reason, 'tool_names': [b.get('name') for b in reply.blocks if b.get('type') == 'tool_use'], 'input_tokens': reply.input_tokens, 'output_tokens': reply.output_tokens})
            if reply.stop_reason == 'max_tokens':
                # Incomplete tool arguments are never executed. One recovery is
                # permitted; the failed response remains visible in the trace.
                store.event(scope, run_id, 'output_truncated', {'step': step, 'action': 'discard incomplete tool calls'})
                if any(m.get('content') == 'Your output was truncated. Return a compact tool call; fewer results are allowed.' for m in messages):
                    raise ValueError('Repeated truncated output; stopped without executing incomplete tools')
                messages.append({'role': 'user', 'content': 'Your output was truncated. Return a compact tool call; fewer results are allowed.'})
                continue
            messages.append({'role': 'assistant', 'content': reply.blocks})
            calls = [b for b in reply.blocks if b.get('type') == 'tool_use']
            if not calls:
                no_tool_turns += 1
                if endpoint():
                    finish(endpoint())
                    return
                if no_tool_turns >= 2:
                    finish('no_progress', 'Two consecutive model replies made no tool progress; stopped without forcing further turns.')
                    return
                messages.append({'role': 'user', 'content': json.dumps({'continue': 'The target is not met. Inspect more leads or refine the search, then submit jobs.', 'goal_progress': progress()})})
                continue
            no_tool_turns = 0
            before_progress = (len(leads), len(pages), len(accepted_jobs), len(rejected_jobs), len(deferred_jobs), searches, reads, writes)
            results = []
            for call in calls:
                name, args = call['name'], call['input']
                meta = {'tool_call_id': call['id'], 'parent_call_id': reply.call_id, 'step': step, 'tool': name, 'arguments': args}
                tool_start = time.monotonic()
                store.event(scope, run_id, 'tool_started', meta)
                provider.parent_tool_call_id = call['id']
                try:
                    if submitted is not None:
                        raise ValueError('No actions are permitted after submitting results')
                    if name in ('search_jobs', 'retrieve_memory') and (not isinstance(args, dict) or ('query' not in args or bool(set(args)-({'query', 'cursor', 'location'} if name == 'search_jobs' else {'query'}))) or not isinstance(args['query'], str) or not 1 <= len(args['query'].strip()) <= 300):
                        raise ValueError('Supply one nonempty query, at most 300 characters')
                    if name == 'search_jobs':
                        selected_location = args.get('location')
                        locations = preferred_locations(prefs)
                        if selected_location is not None and (not isinstance(selected_location, str) or selected_location not in locations):
                            raise ValueError('Choose a location from the saved location choices')
                        if payload['source'] == 'linkedin_browser' and len(locations) > 1 and selected_location is None:
                            raise ValueError('Choose one saved location for this search; keep it with any pagination cursor')
                        search_prefs = {**prefs, 'location': selected_location} if selected_location is not None else prefs
                        search_query = args['query'] + (' ' + selected_location if selected_location and payload['source'] == 'web' and prefs.get('workplace_types') != ['remote'] else '')
                        cursor = args.get('cursor')
                        if cursor is not None and (payload['source'] != 'linkedin_browser' or not isinstance(cursor, str) or not 1 <= len(cursor) <= 100):
                            raise ValueError('Cursors are issued only by LinkedIn search batches')
                        key = ' '.join(args['query'].casefold().split()) + ('@' + selected_location if selected_location else '') + (':' + cursor if cursor else '')
                        if key in cache:
                            result = {**cache[key], 'reused': True}
                            store.event(scope, run_id, 'search_reused', meta)
                        else:
                            if (searches >= max_searches or progress()['searches_remaining'] <= 0) and not cursor:
                                raise ValueError('Search ceiling reached; inspect existing leads or finish')
                            searches += 1
                            store.event(scope, run_id, 'search_started', {'query': args['query'], 'location': selected_location, 'effective_query': search_query, 'source': payload['source']})
                            if source_loader:
                                found, failures = source_loader(search_query, search_prefs)
                            elif payload['source'] == 'linkedin_browser':
                                from .browser_source import search_leads
                                found, failures = search_leads(args['query'], search_prefs, store, scope, run_id, cursor=cursor) if cursor else search_leads(args['query'], search_prefs, store, scope, run_id)
                                refresh_browser_limits()
                            elif payload['source'] == 'greenhouse':
                                from .sources import greenhouse
                                found, failures = greenhouse(prefs['boards'], args['query'])
                            else:
                                from .config import settings
                                if settings().get('CAREER_SEARCH_PROVIDER') == 'anthropic':
                                    from .discovery import anthropic_web_jobs
                                    found, failures = anthropic_web_jobs(provider, search_query, search_prefs, store, scope, run_id)
                                else:
                                    from .tavily_search import search_leads
                                    found, failures = search_leads(provider, search_query, search_prefs, store, scope, run_id)
                            normalized = []
                            for row in found:
                                lead = {**row, 'content': row.get('content', row.get('description', '')), 'read_status': 'not_read'}
                                leads[lead['id']] = lead
                                if quarantined(lead):
                                    defer(lead['id'], 'Source is blocked pending employer-identity review.', 'source_review_required')
                                    continue
                                if lead['id'] in excluded_ids:
                                    reject(lead['id'], 'Previously discovered; this workflow requests a new job', 'workflow_exclusion')
                                    continue
                                if lead['id'] in applied_ids or posting_identity(lead['url']) in applied_urls:
                                    reject(lead['id'], 'Already applied: explicit application record', 'application_record')
                                    continue
                                normalized.append(lead)
                                # Employer-board API already supplies individual posting content.
                                if payload['source'] == 'greenhouse':
                                    pages[lead['id']] = inspect_posting(lead, lead['content'])
                            context['jobs'] = [j for id, j in leads.items() if id not in rejected_jobs and not quarantined(j)]
                            result = {'leads': normalized, 'source_failures': failures}
                            if payload['source'] == 'linkedin_browser' and not source_loader:
                                from .browser_source import search_progress
                                result['pagination'] = search_progress(store, args['query'], search_prefs, cursor)
                                continuation_key = args['query'] + ('@' + selected_location if selected_location else '')
                                continuations.pop(continuation_key, None)
                                if result['pagination'].get('next_cursor'):
                                    continuations[continuation_key] = {'query': args['query'], **({'location': selected_location} if selected_location else {}), 'cursor': result['pagination']['next_cursor'],
                                        'cached_leads_remaining': result['pagination'].get('cached_leads_remaining', 0),
                                        'requires_navigation': result['pagination'].get('next_requires_navigation', False)}
                            cache[key] = result
                    elif name == 'read_postings':
                        ids = list(dict.fromkeys(ReadPostings.model_validate(args).source_ids))
                        if any(id not in leads for id in ids):
                            raise ValueError('Read only source IDs returned by search_jobs')
                        if any(quarantined(leads[id]) for id in ids):
                            raise ValueError('Source review required: blocked jobs cannot be read or selected until reviewed')
                        pending = [leads[id] for id in ids if id not in pages]
                        if pending:
                            cache_only = bool(browser_limits) and all(p.get('cached_read_status') == 'page_checked' and
                                not p.get('needs_refresh') for p in pending)
                            if reads >= max_reads and not cache_only:
                                raise ValueError('Page-read ceiling reached')
                            if not cache_only: reads += 1
                            if page_reader:
                                fetched = page_reader(pending)
                            elif payload['source'] == 'linkedin_browser':
                                from .browser_source import read_postings
                                reserved=payload.get('reserved_application_reads',0)
                                fetched = read_postings(pending, store, scope, run_id, **({'reserve_posting_reads':reserved} if reserved else {}))
                                refresh_browser_limits()
                            else:
                                from .tavily_search import read_postings
                                fetched = read_postings(provider, pending, store, scope, run_id)
                            pages.update({p['id']: p for p in fetched})
                        for id in ids:
                            if pages[id]['read_status'] == 'budget_skipped':
                                defer(id, pages[id].get('rejection_reason') or 'Not inspected; browser allowance exhausted', 'browser_limit')
                            elif pages[id]['read_status'] == 'closed':
                                reject(id, pages[id].get('rejection_reason') or 'Posting is closed', 'source_check')
                            elif pages[id]['read_status'] != 'page_checked':
                                defer(id, pages[id].get('rejection_reason') or 'Posting could not be read; suitability unknown', 'source_read_failure')
                            elif not quarantined(leads[id]):
                                holds = source_quality_holds(pages[id])
                                if holds:
                                    hold = holds[0]
                                    hold_for_review(id, hold['reason'], hold['quote'], 'source_rule', hold['rule'])
                        result = {'pages': [{**pages[id], 'observed_experience_level': observed_experience_level(pages[id]),
                            'source_quality_holds': source_quality_holds(pages[id]),
                            'source_filter_checks': discovery_checks({'company': 'Unknown', **pages[id], 'description': pages[id].get('content', ''), 'experience_level': observed_experience_level(pages[id])}, pages[id], prefs) if pages[id].get('read_status') == 'page_checked' else []} for id in ids]}
                    elif name == 'retrieve_memory':
                        result = retrieve(store, scope, args['query'])
                        for kind, rows in result.items():
                            for row in rows:
                                memory_sources[row['id']] = ('episode' if kind == 'episodes' else 'memory', row.get('text', row.get('summary', '')))
                        store.event(scope, run_id, 'retrieval_gate', {'decision': 'retrieve', 'query': args['query'], 'memory_ids': [r['id'] for rows in result.values() for r in rows]})
                    elif name == 'load_skill':
                        files = {'discovery': 'SKILL.md', 'web-search': 'web-search.md'}
                        if not isinstance(args, dict) or set(args) != {'name'} or args['name'] not in files:
                            raise ValueError('Unknown skill')
                        result = {'name': args['name'], 'content': (AGENTS / 'skills/discovery' / files[args['name']]).read_text()}
                        store.event(scope, run_id, 'skill_loaded', {'name': args['name']})
                    elif name == 'retain_memory':
                        item = MemoryInput.model_validate(args)
                        evidence = memory_sources.get(item.source_id)
                        if item.source_id in pages:
                            page = pages[item.source_id]
                            if page.get('read_status') != 'page_checked' or not isinstance(page.get('content'), str):
                                raise ValueError('Posting memory requires inspected, readable source content; skipped pages are not evidence')
                            evidence = ('posting', page['content'])
                        if item.kind == 'experience' or writes >= 5 or not evidence or item.excerpt not in evidence[1]:
                            raise ValueError('Discovery memory requires an exact excerpt from retrieved memory or posting evidence; no biography')
                        if item.kind == 'preference' and (evidence[0] != 'episode' or not preference_episode_allowed(store, scope, item.source_id)):
                            raise ValueError('User preferences require a current feedback episode with memory enabled')
                        key = hashlib.sha256(f'{item.kind}:{item.source_id}:{item.text}'.encode()).hexdigest()[:32]
                        kind = 'procedure' if item.kind == 'procedure' else 'fact' if item.kind == 'preference' else 'agent_fact'
                        result = store.put(scope, kind, key, {**item.model_dump(), 'agent': 'candidate' if kind == 'fact' else 'opportunity', 'origin': 'model', 'run_id': run_id, **({'status': 'proposed', 'release_gate': 'regression_evaluation_required'} if kind == 'procedure' else {})})
                        writes += 1
                        store.event(scope, run_id, 'memory_retained', {'id': key, 'kind': item.kind, 'source_id': item.source_id})
                    elif name == 'submit_jobs':
                        # Prose length must not burn model turns. Keep the raw
                        # submission in the trace; clip only the optional note.
                        candidate = dict(args) if isinstance(args, dict) else args
                        if isinstance(candidate, dict) and isinstance(candidate.get('summary'), str):
                            candidate['summary'] = candidate['summary'][:2000]
                        if not isinstance(candidate, dict):
                            raise ValueError('Supply a structured submission')
                        decisions = candidate.pop('rejected', [])
                        if not isinstance(decisions, list) or len(decisions) > 30:
                            raise ValueError('At most thirty rejection decisions per submission')
                        valid_decisions, decision_errors = [], []
                        for decision in decisions:
                            if (not isinstance(decision, dict) or not {'source_id', 'reason'} <= set(decision)
                                or set(decision)-{'source_id', 'reason', 'category', 'evidence_quote'}
                                or not isinstance(decision['source_id'], str) or decision['source_id'] not in leads
                                or not isinstance(decision['reason'], str) or not decision['reason'].strip()
                                or decision.get('category') not in SUBMISSION_SCHEMA['properties']['rejected']['items']['properties']['category']['enum']
                                or ('evidence_quote' in decision and not isinstance(decision['evidence_quote'], str))):
                                error = {'source_id': decision.get('source_id') if isinstance(decision, dict) else None,
                                         'message': 'Invalid rejection entry ignored; requires an observed source ID, reason and supported category.'}
                                decision_errors.append(error)
                                store.event(scope, run_id, 'submission_decision_error', {**meta, **error})
                                continue
                            valid_decisions.append(decision)
                        raw_jobs = candidate.get('jobs')
                        if not isinstance(raw_jobs, list) or len(raw_jobs) > min(10, context['max_results']):
                            raise ValueError('Submission exceeds maximum results or jobs is not a list')
                        # Validate the envelope separately. One bad job must not
                        # throw away other source-supported matches in this batch.
                        parsed = DiscoverySubmission.model_validate({**candidate, 'jobs': []})
                        deferred_decisions = []
                        for decision in valid_decisions:
                            if decision['source_id'] not in accepted_jobs or decision.get('category') == 'source_identity_conflict':
                                pending_decision = assess_rejection(decision)
                                if pending_decision: deferred_decisions.append(pending_decision)
                        accepted, seen, validation_rejections = [], set(), []
                        for raw_item in raw_jobs:
                            source_id = raw_item.get('source_id') if isinstance(raw_item, dict) else None
                            try:
                                # Compact submissions reference an inspected posting.
                                # Legacy full payloads are still validated for replay.
                                source = pages.get(source_id, {}) if isinstance(source_id, str) else {}
                                if isinstance(raw_item, dict) and source:
                                    raw_item = {'title': source.get('title', ''), 'company': source.get('company') or 'Unknown',
                                        'url': source.get('url', ''), 'location': source.get('location') or 'Unknown',
                                        'description': source.get('content', '')[:6000],
                                        'remote_status': source.get('remote_status') or 'unknown',
                                        'employment_type': source.get('employment_type'), **raw_item}
                                item = DiscoveryResult.model_validate(raw_item)
                                current = store.get(scope, 'job', item.source_id)
                                if current and current.get('review_status') == 'blocked': quarantined_jobs[item.source_id] = current
                                if quarantined({'id': item.source_id, 'url': item.url}):
                                    raise ValueError('Source review required: job is blocked pending employer-identity review')
                                page = pages.get(item.source_id)
                                if item.source_id in excluded_ids or job_identity_keys(page or {}) & excluded_urls:raise ValueError('Previously discovered: this workflow requests a new job')
                                if item.source_id in applied_ids or job_identity_keys(page or {'url': item.url}) & applied_urls:
                                    raise ValueError('Already applied: explicit application record')
                                if not page or page['read_status'] != 'page_checked' or item.source_id in seen or not matches_observed_url(item.url, page['url']):
                                    raise ValueError('Return distinct, readable postings with observed URLs or the same LinkedIn job ID; exclude closed or unreadable sources')
                                duplicate_keys = set().union(*(job_identity_keys(j) for j in [*accepted_jobs.values(), *accepted]))
                                if job_identity_keys(page) & duplicate_keys and item.source_id not in accepted_jobs:
                                    raise ValueError('Duplicate requisition: this posting already counts toward the target')
                                holds = source_quality_holds(page)
                                if holds:
                                    hold = holds[0]
                                    hold_for_review(item.source_id, hold['reason'], hold['quote'], 'source_rule', hold['rule'])
                                    raise ValueError('Source review required: '+hold['reason'])
                                if item.evidence_quote not in page['content']:
                                    raise ValueError('Supporting quote must occur in the inspected posting')
                                if item.role_alignment and item.role_alignment.evidence_quote not in page['content']:
                                    raise ValueError('Role alignment must cite the inspected responsibilities')
                                row = item.model_dump(exclude={'source_id', 'reason', 'evidence_quote', 'unknowns'})
                                row['url'] = page['url']
                                row['experience_level'] = observed_experience_level(page)
                                # Browser header metadata is directly observed, not
                                # a model field. Preserve it for research identity.
                                if page.get('source') == 'linkedin_browser':
                                    for field in ('title', 'company', 'location', 'remote_status', 'employment_type', 'company_url'):
                                        if page.get(field) and page[field] not in ('Unknown', 'unknown'):
                                            row[field] = page[field]
                                checks = discovery_checks(row, page, prefs)
                                store.event(scope, run_id, 'filter_checks', {'source_id': item.source_id, 'checks': checks})
                                conflicts = [c for c in checks if c['status'] == 'conflict' and is_required(c)]
                                if conflicts:
                                    raise ValueError('Conflicts with search settings: ' + '; '.join(c['filter'] + ': ' + c['detail'] for c in conflicts))
                                unknowns = [c['filter'].replace('_', ' ') + ': not verified' for c in checks if c['status'] == 'unknown']
                                if any(c['status'] == 'unknown' and is_required(c) for c in checks) and prefs.get('unknown_policy') == 'exclude':
                                    raise ValueError('Strict filtering excludes postings with missing evidence')
                                accepted.append({**row, **identity_metadata(row, page), 'posting_text': page['content'], 'posting_evidence': {'source_id': item.source_id, 'url': page['url'], 'observed_at': page.get('observed_at') or page.get('fetched_at'), 'content_hash': hashlib.sha256(page['content'].encode()).hexdigest()}, 'id': item.source_id, 'source': page.get('source', 'tavily'), 'availability': 'page_checked', 'last_checked_at': page.get('observed_at') or page.get('fetched_at'), 'assessed_at': now(), 'first_seen_at': now(), 'filter_checks': checks, **match_summary(checks), 'reason': item.reason, 'evidence_quote': item.evidence_quote, 'unknowns': list(dict.fromkeys(item.unknowns + unknowns)), 'is_fixture': False})
                                seen.add(item.source_id)
                            except ValueError as exc:
                                reason = str(exc)[:500]
                                validation_rejections.append({'source_id': source_id, 'reason': reason})
                                if isinstance(source_id, str) and source_id in leads and source_id not in accepted_jobs:
                                    if reason.startswith('Source review required:'):
                                        defer(source_id, reason, 'source_review_required')
                                    elif pages.get(source_id, {}).get('read_status') == 'budget_skipped':
                                        defer(source_id, 'Not inspected; browser allowance exhausted. Submission cannot establish a rejection.', 'browser_limit')
                                    elif reason.startswith(('Already applied:', 'Previously discovered:', 'Duplicate requisition:', 'Conflicts with search settings:', 'Strict filtering excludes')) or pages.get(source_id, {}).get('read_status') == 'closed':
                                        reject(source_id, reason, 'validation')
                                    else:
                                        defer(source_id, reason, 'output_repair_needed')
                                store.event(scope, run_id, 'submission_item_error', {**meta, 'source_id': source_id, 'message': reason})
                        if len(set(accepted_jobs) | {j['id'] for j in accepted}) > context['max_results']:
                            raise ValueError('Cumulative submission exceeds maximum results')
                        for job in accepted:
                            old = store.get(scope, 'job', job['id'])
                            if old: job['first_seen_at'] = old.get('first_seen_at', job['first_seen_at'])
                            if old and old.get('posting_evidence', {}).get('content_hash') == job['posting_evidence']['content_hash'] and 'review_notes' in old:
                                job['review_notes'] = old['review_notes']
                            job = evaluate_job(store, scope, job, prefs, run_id=run_id, frozen_feedback=payload['snapshot'])
                            if job['fit']['label'] == 'poor_fit':
                                defer(job['id'], '; '.join(job['fit']['reasons']), 'fit_evaluation')
                                continue
                            accepted_jobs[job['id']] = job
                            rejected_jobs.pop(job['id'], None)
                            deferred_jobs.pop(job['id'], None)
                            store.put(scope, 'job', job['id'], job)
                        # Checkpoint progress before further paid work. Budget or
                        # provider failures must not discard already accepted jobs.
                        store.finish(scope, run_id, 'running', {'jobs': list(accepted_jobs.values()),
                            'goal': progress(), 'discovery_funnel': funnel(), 'rejections': list(rejected_jobs.values()), 'deferred': list(deferred_jobs.values()), 'summary': f"Found {len(accepted_jobs)} of {context['max_results']} requested jobs; continuing discovery."})
                        result = {'accepted': len(accepted_jobs), 'validation_rejections': validation_rejections, 'decision_errors': decision_errors, 'deferred_rejections': deferred_decisions, 'goal_progress': progress(),
                                  'action': 'finish' if endpoint() else 'continue',
                                  'next': 'Inspect additional leads or refine the search. Missing evidence is allowed when include_flagged is selected; reject only supported conflicts.'}
                        store.event(scope, run_id, 'goal_progress', {**progress(), 'action': result['action']})
                        if endpoint():
                            submitted = {'reason': endpoint(), 'summary': parsed.summary}
                        else:
                            store.event(scope, run_id, 'continue_search', {'reason': 'Target not met; run limits remain', **progress()})
                    else:
                        raise ValueError('Tool is not available')
                    save_checkpoint()
                    store.event(scope, run_id, 'tool_result', {**meta, 'result': result, 'latency_ms': round((time.monotonic()-tool_start)*1000)})
                    results.append({'type': 'tool_result', 'tool_use_id': call['id'], 'content': json.dumps({**result, 'goal_progress': progress()})})
                except BrowserStop as exc:
                    store.event(scope, run_id, 'tool_error', {**meta, 'terminal': True, 'message': str(exc), 'reason': exc.reason})
                    raise
                except BudgetStop:
                    store.event(scope, run_id, 'tool_error', {**meta, 'terminal': True, 'message': 'Budget or accounting stop'})
                    raise
                except ValueError as exc:
                    message = str(exc)[:500]
                    store.event(scope, run_id, 'tool_error', {**meta, 'message': message, 'terminal': False})
                    results.append({'type': 'tool_result', 'tool_use_id': call['id'], 'content': message, 'is_error': True})
                except Exception as exc:
                    store.event(scope, run_id, 'tool_error', {**meta, 'terminal': True, 'error_type': type(exc).__name__})
                    raise
                finally:
                    provider.parent_tool_call_id = None
            after_progress = (len(leads), len(pages), len(accepted_jobs), len(rejected_jobs), len(deferred_jobs), searches, reads, writes)
            stalled_tool_turns = stalled_tool_turns + 1 if after_progress == before_progress and all(c['name'] in ('search_jobs', 'read_postings', 'submit_jobs') for c in calls) else 0
            messages.append({'role': 'user', 'content': results})
            if stalled_tool_turns >= 2 and submitted is None:
                finish('no_progress', 'Repeated tool calls added no new evidence or decisions; progress preserved.')
                return
            if submitted is not None:
                finish(submitted['reason'], submitted['summary'])
                return
        finish('decision_limit')
    except BrowserStop as exc:
        store.event(scope, run_id, 'stopped', {'message': str(exc)[:300], 'reason': exc.reason})
        finish(exc.reason, str(exc))
    except BudgetStop as exc:
        store.event(scope, run_id, 'stopped', {'message': str(exc)[:300], 'reason': 'budget_or_accounting_limit'})
        finish('budget_or_accounting_limit')
    except Exception as exc:
        message = str(exc)[:300] if isinstance(exc, ValueError) else f'{type(exc).__name__}: run stopped; inspect trace'
        store.event(scope, run_id, 'stopped', {'message': message})
        store.finish(scope, run_id, 'failed', {'summary': message, 'jobs': list(accepted_jobs.values()), 'goal': progress(), 'discovery_funnel': funnel(), 'rejections': list(rejected_jobs.values()), 'deferred': list(deferred_jobs.values()), 'stop_reason': 'execution_error', 'assessments': [], 'evaluation': {'execution': 'failed', 'relevance': 'not_evaluated'}, 'duration_ms': round((time.monotonic()-started)*1000), 'finished_at': now()})
        store.episode(scope, run_id, message, {'run_id': run_id, 'status': 'failed'})
        store.event(scope, run_id, 'run_finished', {'status': 'failed', 'cost': store.run_cost(scope, run_id)})
