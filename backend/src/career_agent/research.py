"""Evidence-first company and recruiter specialists, without application/outreach tools."""
import hashlib
import json
import re
import time
from pathlib import Path
from urllib.parse import urlsplit
from .providers import create_provider, BudgetStop
from .research_models import ResearchSubmission, SourceRead, ResearchMemory, known_employer
from .research_sources import saved_sources, search_sources, read_sources, source_id, source_evidence, evidence_view
from .discovery import public_url
from .store import now

ROOT = Path(__file__).resolve().parents[3]
MAX_TURNS, MAX_SEARCHES, MAX_READS = 6, 2, 2
QUERY = {'type': 'object', 'properties': {'query': {'type': 'string', 'minLength': 1, 'maxLength': 300}}, 'required': ['query'], 'additionalProperties': False}
EMPTY = {'type': 'object', 'properties': {}, 'additionalProperties': False}
TOOLS = [
    {'name': 'search_sources', 'description': 'Search saved employer postings and recently cached public pages in this workspace. No live web access. Read results before citing them.', 'input_schema': QUERY},
    {'name': 'read_sources', 'description': 'Read up to five observed source IDs together. Returns bounded exact evidence excerpts with IDs; cite source_id + evidence_id instead of retyping Markdown. For contacts select excerpts covering name, professional title and employer. Only saved pages can be read.', 'input_schema': SourceRead.model_json_schema()},
    {'name': 'retrieve_memory', 'description': 'Retrieve this specialist’s relevant prior knowledge, lessons or episode summaries when useful.', 'input_schema': QUERY},
    {'name': 'load_skill', 'description': 'Load this specialist’s procedural guidance for evidence and uncertainty.', 'input_schema': EMPTY},
    {'name': 'retain_memory', 'description': 'Save useful source-linked specialist knowledge or a procedural lesson. Cannot store candidate biography or send messages.', 'input_schema': ResearchMemory.model_json_schema()},
    {'name': 'submit_research', 'description': 'Submit up to five concise atomic findings and up to three contacts. Prefer citations using source_id + evidence_id from read_sources; the server inserts exact quotes. Select excerpts supporting the whole claim. Contacts require excerpts covering name, exact professional title and affiliation. Valid items are saved independently; rejected items get at most one compact repair pass.', 'input_schema': ResearchSubmission.model_json_schema()},
]


def normalized(text):
    return ' '.join(re.findall(r'\w+', text.casefold()))


def company_tokens(name):
    return [t for t in normalized(name).split() if t not in {'inc', 'llc', 'ltd', 'limited', 'corp', 'corporation', 'the', 'company'}]


def identity_present(name, text):
    words = company_tokens(name)
    observed = set(normalized(text).split())
    return bool(words) and all(w in observed for w in words)


def employer_url_identity(url):
    """Normalize an observed employer link, never infer a company/domain from a name."""
    if not isinstance(url, str) or not public_url(url):
        return None
    parsed = urlsplit(url)
    host = (parsed.hostname or '').casefold().removeprefix('www.')
    if host == 'linkedin.com' or host.endswith('.linkedin.com'):
        match = re.match(r'^/company/([^/]+)(?:/|$)', parsed.path, re.I)
        return ('linkedin_company', match[1].casefold()) if match else None
    return ('employer_url', host, parsed.path.rstrip('/'))


def employer_identity(job, pages):
    anchor = employer_url_identity(job.get('company_url'))
    matching = [p['id'] for p in pages.values() if p.get('read_status') == 'page_checked'
                and anchor is not None and employer_url_identity(p.get('url')) == anchor
                and identity_present(job['company'], p.get('content', ''))]
    # A known name on some other page is not enough to disambiguate a company.
    return {'status': 'observed_employer_source_read' if matching else 'unresolved',
            'observed_company_url': job.get('company_url'), 'source_ids': matching,
            'note': 'The observed employer link was read; attribution of other sources still needs review.' if matching
                    else 'Employer identity is not independently anchored to the company link from the selected posting.'}


def citations_for(items, pages):
    citations = []
    seen = set()
    for item in items:
        page = pages.get(item.source_id)
        if not page or page.get('read_status') != 'page_checked':
            raise ValueError(f'citations.source_id {item.source_id}: cite only observed sources read successfully by read_sources')
        quote = item.quote
        if item.evidence_id:
            quote = next((e['quote'] for e in source_evidence(page) if e['evidence_id'] == item.evidence_id), None)
            if quote is None:
                raise ValueError(f'citations.evidence_id for {item.source_id}: select an evidence ID returned for this read source')
        if quote not in page['content']:
            raise ValueError(f'citations.quote for {item.source_id}: quote must occur exactly in the inspected source')
        key = (item.source_id, quote)
        if key not in seen:
            citations.append({**item.model_dump(exclude_none=True), 'quote': quote, 'url': page['url'], 'title': page.get('title', ''), 'fetched_at': page.get('fetched_at')})
            seen.add(key)
    return citations


def validate_report(parsed, agent, job, pages):
    if agent == 'company' and parsed.contacts:
        raise ValueError('Company research cannot submit recruiter contacts')
    findings = []
    for finding in parsed.findings:
        citations = citations_for(finding.citations, pages)
        # Evidence must be about this employer, not a similarly named firm.
        text = '\n'.join(pages[c['source_id']]['content'] for c in citations)
        if not identity_present(job['company'], text):
            raise ValueError('Company findings need source evidence identifying the selected employer')
        findings.append({**finding.model_dump(exclude={'citations', 'repair_id'}), 'citations': citations})
    contacts, seen_names = [], set()
    for person in parsed.contacts:
        citations = citations_for(person.citations, pages)
        quotes = '\n'.join(c['quote'] for c in citations)
        evidence = normalized(quotes)
        if normalized(person.name) not in evidence:
            raise ValueError(f'name "{person.name}" is missing from cited quotes; cite the profile heading or text that names this person')
        if normalized(person.role) not in evidence:
            raise ValueError(f'role "{person.role}" is not the exact professional title in cited quotes; remove explanations from role and cite the observed title')
        if not identity_present(person.company, quotes) or not identity_present(job['company'], quotes):
            raise ValueError('Recruiter affiliation and target employer must be supported in cited quotes')
        same_employer = set(company_tokens(person.company)) == set(company_tokens(job['company']))
        if person.relationship in ('employer_recruiter', 'hiring_manager') and not same_employer:
            raise ValueError('An employer contact must work for the selected employer, not an agency')
        # Exact cited talent-leadership titles can identify a relevant contact
        # without asserting they recruit for this particular vacancy. Keep this
        # narrow: talent development/marketing alone is not recruiting evidence.
        talent_leader = re.fullmatch(r'(?:head|director|vice president|vp) (?:of )?(?:global )?talent', normalized(person.role))
        if person.relationship == 'employer_recruiter' and not talent_leader and not re.search(r'recruit|talent acquisition|staffing', person.role, re.I):
            raise ValueError('Employer recruiter role must explicitly concern recruiting')
        if person.relationship == 'hiring_manager' and not re.search(r'manager|director|head|team lead', person.role, re.I):
            raise ValueError('Hiring-manager classification requires an evidenced management role')
        if person.relationship == 'agency_for_role':
            connection = re.compile(r'\b(?:recruiting|recruitment|staffing)(?: partner)? for\b|\bon behalf of\b', re.I)
            if same_employer or not any(identity_present(person.company, c['quote']) and identity_present(job['company'], c['quote']) and connection.search(c['quote']) for c in citations):
                raise ValueError('Agency contacts need an explicit agency-to-employer recruiting connection in one quote')
        if not talent_leader and not re.search(r'\b(recruit\w*|talent acquisition|hiring|staffing)\b', quotes, re.I):
            raise ValueError('Evidence must support a recruiting or hiring relationship')
        if re.search(r'\b(former(?:ly)?|previously|ex-recruiter|no longer)\b', quotes, re.I):
            raise ValueError('Historical affiliation alone is not a current recruiting contact')
        employer_pattern = r'\s+'.join(re.escape(t) for t in company_tokens(person.company))
        if re.search(r'\b(?:was|worked|served)\b.{0,160}\b(?:at|for|with)\s+' + employer_pattern + r'\b', normalized(quotes)):
            raise ValueError('Historical affiliation alone is not a current recruiting contact')
        if person.profile_url not in {pages[c['source_id']]['url'] for c in citations}:
            raise ValueError('Profile URL must be one of this contact’s inspected citation URLs')
        key = normalized(person.name)
        if key in seen_names:
            raise ValueError('Duplicate recruiter identity')
        seen_names.add(key)
        contacts.append({**person.model_dump(exclude={'citations', 'repair_id'}), 'citations': citations,
                         'verification': 'public_affiliation_evidence', 'role_assignment': 'not_confirmed'})
    return assemble_report(agent, job, pages, findings, contacts, parsed.unknowns)


def assemble_report(agent, job, pages, findings, contacts, gaps, rejections=None):
    unknowns = [u[:600] for u in gaps if u.strip()]
    identity = employer_identity(job, pages)
    if identity['status'] == 'unresolved':
        unknowns.append('Employer identity needs confirmation against the selected posting’s observed company link; matching the company name alone does not rule out namesakes.')
    if agent == 'recruiter':
        unknowns.append('Public affiliation evidence does not confirm this person owns the vacancy or is currently available; no outreach has been sent.')
        if not contacts:
            unknowns.append('No recruiting contact met the evidence requirements in the saved sources.')
    rejections = rejections or []
    unknowns.extend('Not included: ' + error['message'] for error in rejections)
    return {'agent': agent, 'job_id': job['id'], 'company': job['company'], 'findings': findings,
            'contacts': contacts, 'unknowns': list(dict.fromkeys(unknowns)), 'identity': identity, 'checked_at': now(),
            'status': 'partial_evidence' if rejections else 'supported_findings' if findings and agent == 'company' else 'contacts_found' if contacts else 'no_supported_contacts' if agent == 'recruiter' else 'insufficient_evidence',
            'rejections': rejections,
            'sources': [{k: p.get(k) for k in ('id', 'url', 'title', 'read_status', 'fetched_at')} for p in pages.values()]}


def validate_submission_items(args, agent, job, pages):
    """Validate siblings independently so one bad citation cannot erase good work."""
    accepted = {'findings': [], 'contacts': []}
    errors, resolved = {}, set()
    if not isinstance(args, dict):
        return accepted, {'submission': {'key': 'submission', 'message': 'submission: expected an object'}}, resolved, []
    resolved.add('submission')
    extras = set(args) - {'findings', 'contacts', 'unknowns'}
    if extras:
        errors['fields'] = {'key': 'fields', 'message': 'submission: unsupported fields ' + ', '.join(sorted(extras))}
    else:
        resolved.add('fields')
    for kind, limit, identifier in [('findings', 5, 'claim'), ('contacts', 3, 'name')]:
        rows = args.get(kind, [])
        if not isinstance(rows, list):
            errors[kind] = {'key': kind, 'message': f'{kind}: expected a list'}
            continue
        resolved.add(kind)
        if len(rows) > limit:
            errors[kind + '.limit'] = {'key': kind + '.limit', 'message': f'{kind}: maximum {limit}; extra items were not included'}
        else:
            resolved.add(kind + '.limit')
        for index, item in enumerate(rows[:limit]):
            label = str(item.get(identifier, f'item {index+1}'))[:160] if isinstance(item, dict) else f'item {index+1}'
            key = kind + ':' + normalized(label)
            try:
                parsed = ResearchSubmission(**{kind: [item]})
                result = validate_report(parsed, agent, job, pages)
                accepted[kind].extend(result[kind])
                resolved.add(key)
                repair_id = getattr(parsed, kind)[0].repair_id
                if repair_id and repair_id.startswith(kind + ':'):
                    resolved.add(repair_id)
            except ValueError as exc:
                errors[key] = {'key': key, 'repair_id': key, 'message': f'{kind}[{index}] ({label}): {str(exc)[:400]}'}
    try:
        gaps = ResearchSubmission(unknowns=args.get('unknowns', [])).unknowns
        resolved.add('unknowns')
    except ValueError:
        gaps = []
        errors['unknowns'] = {'key': 'unknowns', 'message': 'unknowns: supply at most eight unresolved gaps as strings'}
    return accepted, errors, resolved, gaps


def retrieve(store, scope, agent, query):
    words = set(normalized(query).split())
    def match(text):
        return bool(words.intersection(normalized(text).split()))
    return {'facts': [r for r in store.all(scope, 'agent_fact') if r.get('agent') == agent and match(r.get('text', ''))][:4],
            'procedures': [r for r in store.active_procedures(scope, agent) if match(r.get('text', ''))][:3],
            'episodes': [{'id': r['id'], 'summary': r['summary'], 'created_at': r['created_at']}
                         for r in store.search_episodes(scope, agent, query, limit=3)]}


def execute_research(store, run, provider=None, source_loader=None, page_reader=None):
    scope, run_id, payload = run['scope'], run['id'], run['payload']
    agent, job = payload.get('agent'), payload.get('job', {})
    pages, sources, search_cache, retained_evidence = {}, {}, {}, {}
    searches = reads = writes = truncations = 0
    started = time.monotonic()
    report = None
    step = 0
    accepted_findings, accepted_contacts, pending_errors = {}, {}, {}
    submission_count = 0
    repair_pending = False
    report_gaps = []
    recovered = False
    prior_report = payload.get('report')
    if not (isinstance(prior_report, dict) and prior_report.get('agent') == agent
            and prior_report.get('job_id') == job.get('id')
            and prior_report.get('company') == job.get('company')
            and all(isinstance(prior_report.get(k), list) for k in ('findings', 'contacts', 'unknowns', 'sources'))
            and isinstance(prior_report.get('identity'), dict)):
        prior_report = None

    def save_submission_checkpoint():
        # Evidence and repair state commit with the validated report. A restart must
        # neither erase accepted siblings nor buy the same completed report again.
        return {'version': 1, 'agent': agent, 'job': job, 'report': report,
                'pages': pages, 'sources': sources, 'search_cache': search_cache,
                'searches': searches, 'reads': reads, 'writes': writes, 'step': step,
                'submission_count': submission_count, 'repair_pending': repair_pending,
                'accepted_findings': accepted_findings, 'accepted_contacts': accepted_contacts,
                'pending_errors': pending_errors, 'report_gaps': report_gaps}

    def finish(status, reason):
        retained_report = report or prior_report
        result = retained_report or {'agent': agent, 'job_id': job.get('id'), 'company': job.get('company'),
            'findings': [], 'contacts': [], 'unknowns': ['Research did not complete: ' + reason.replace('_', ' ')],
            'sources': [{k: p.get(k) for k in ('id', 'url', 'title', 'read_status', 'fetched_at')} for p in pages.values()],
            'status': 'incomplete', 'checked_at': now()}
        summary = (f"Company research: {len(result['findings'])} supported findings." if agent == 'company'
                   else f"Recruiter research: {len(result['contacts'])} evidence-linked contacts.")
        summary += ' Research uses saved sources only.'
        if status != 'completed': summary += ' Stopped: ' + reason.replace('_', ' ') + '.'
        evaluation = {'source_quotes': 'passed_for_accepted_items' if retained_report and (retained_report['findings'] or retained_report['contacts']) else 'no_results' if retained_report else 'not_evaluated',
                      'identity_checks': retained_report['identity'].get('status', 'unresolved') if retained_report else 'not_evaluated',
                      'item_validation': 'partial' if pending_errors or (retained_report or {}).get('rejections') else 'passed' if retained_report else 'not_evaluated',
                      'relevance': 'needs_human_review', 'current_affiliation': 'not_independently_confirmed',
                      'rubric': f'{agent}-research-v1'}
        store.event(scope, run_id, 'evaluation', evaluation)
        store.finish(scope, run_id, status, {'result_type': 'research', 'report': result, 'summary': summary,
            'stop_reason': reason, 'evaluation': evaluation, 'duration_ms': round((time.monotonic()-started)*1000), 'finished_at': now()})
        store.episode(scope, run_id, summary, {'run_id': run_id, 'agent': agent, 'job_id': job.get('id'),
                      'mode': 'anthropic', 'source': 'web', 'stop_reason': reason}, agent=agent)
        from .consolidation import record_run_memory
        record_run_memory(store, scope, agent, run_id)
        store.event(scope, run_id, 'run_finished', {'status': status, 'summary': summary, 'stop_reason': reason,
                     'cost': store.run_cost(scope, run_id), 'agent': agent})

    try:
        if agent not in ('company', 'recruiter') or payload.get('mode') != 'anthropic':
            raise ValueError('Only company/recruiter live research runs are supported')
        if not known_employer(job.get('company')):
            raise ValueError('Employer identity is missing; refresh the posting before researching it')
        if not all(isinstance(job.get(k), str) and job[k].strip() for k in ('id', 'title', 'company', 'url')) or not public_url(job['url']):
            raise ValueError('Research requires a selected source-linked job snapshot')
        try:
            store.assert_job_usable(scope, job)
        except ValueError as exc:
            current = store.get(scope, 'job', job['id']) or {}
            reason = current.get('review_reason') or job.get('review_reason') or str(exc)
            store.finish(scope, run_id, 'running', {'review_status': 'blocked', 'review_reason': reason})
            store.event(scope, run_id, 'source_quality_blocked', {'job_id': job['id'], 'reason': reason})
            finish('partial', 'source_quality_blocked')
            return
        checkpoint = payload.get('research_checkpoint')
        if (isinstance(checkpoint, dict) and checkpoint.get('version') == 1
                and checkpoint.get('agent') == agent and checkpoint.get('job') == job
                and prior_report and checkpoint.get('report') == prior_report
                and all(isinstance(checkpoint.get(k), dict) for k in
                        ('pages', 'sources', 'search_cache', 'accepted_findings', 'accepted_contacts', 'pending_errors'))
                and all(type(checkpoint.get(k)) is int and checkpoint[k] >= 0 for k in
                        ('searches', 'reads', 'writes', 'step', 'submission_count'))
                and type(checkpoint.get('repair_pending')) is bool
                and isinstance(checkpoint.get('report_gaps'), list)):
            report = prior_report
            pages, sources, search_cache = (checkpoint[k] for k in ('pages', 'sources', 'search_cache'))
            searches, reads, writes, step, submission_count = (checkpoint[k] for k in
                ('searches', 'reads', 'writes', 'step', 'submission_count'))
            accepted_findings, accepted_contacts, pending_errors = (checkpoint[k] for k in
                ('accepted_findings', 'accepted_contacts', 'pending_errors'))
            repair_pending, report_gaps = checkpoint['repair_pending'], checkpoint['report_gaps']
            recovered = True
            store.event(scope, run_id, 'checkpoint_reused', {'agent': agent,
                'reason': 'Saved submission and evidence restored', 'repair_pending': repair_pending})
            if not repair_pending:
                partial = bool(pending_errors) or report['status'] == 'insufficient_evidence'
                finish('partial' if partial else 'completed', 'checkpoint_recovered')
                return
        elif (checkpoint is None and prior_report and not prior_report.get('rejections') and prior_report.get('status') in
                ('supported_findings', 'contacts_found', 'no_supported_contacts')):
            # Compatibility for already-saved server-validated terminal reports.
            report = prior_report
            store.event(scope, run_id, 'checkpoint_reused', {'agent': agent,
                'reason': 'Validated terminal report recovered; no provider request'})
            finish('completed', 'checkpoint_recovered')
            return
        saved = saved_sources(store, scope, job)
        if not saved and not (source_loader or page_reader or recovered):
            finish('partial', 'no_saved_source_evidence')
            return
        provider = provider or create_provider(store, scope, run_id)
        from .harness_contracts import record_contract
        record_contract(store, scope, run_id, agent, model=getattr(provider, 'model', None))
        store.finish(scope, run_id, 'running', {'summary': f"Researching {job['company']} {'company context' if agent == 'company' else 'recruiting contacts'}…"})
        sources[source_id(job['url'])] = {'id': source_id(job['url']), 'url': job['url'], 'title': job['title'], 'content': '', 'read_status': 'not_read'}
        if isinstance(job.get('company_url'), str) and public_url(job['company_url']):
            sources[source_id(job['company_url'])] = {'id': source_id(job['company_url']), 'url': job['company_url'],
                'title': job['company'] + ' — employer link observed in the posting', 'content': '', 'read_status': 'not_read'}
        prior = payload.get('company_report') or {}
        if not isinstance(prior, dict): prior = {}
        for row in prior.get('sources', [])[:10]:
            if isinstance(row, dict) and isinstance(row.get('url'), str) and public_url(row['url']):
                sid = source_id(row['url'])
                sources[sid] = {'id': sid, 'url': row['url'], 'title': str(row.get('title', ''))[:300], 'content': '', 'read_status': 'not_read'}
        initial = {'goal': 'Research the selected employer and relevant company context' if agent == 'company' else 'Find publicly evidenced recruiting or hiring contacts for the selected employer and role, or report none',
                   'job': {k: job.get(k) for k in ('id', 'title', 'company', 'company_url', 'url', 'location', 'description')},
                   'observed_sources': list(sources.values()), 'today_utc': now()[:10]}
        if recovered:
            initial['submission_checkpoint'] = {'report': report, 'rejected': list(pending_errors.values()),
                'evidence': [evidence_view(p) for p in pages.values()],
                'instruction': 'One bounded correction remains. Submit only corrections to rejected fields using saved evidence; accepted items remain saved. No additional searches or reads.'}
        if agent == 'recruiter' and prior:
            initial['prior_company_findings_untrusted'] = prior.get('findings', [])[:5]
            initial['company_run_status'] = payload.get('company_run_status', 'unknown')
        messages = [{'role': 'user', 'content': json.dumps(initial)}]
        system = (ROOT / f'agents/{agent}/system.md').read_text(encoding='utf-8')
        store.event(scope, run_id, 'run_started', {'agent': agent, 'harness_version': f'{agent}-v0.1', 'job_id': job['id'],
                    'max_turns': MAX_TURNS, 'max_searches': MAX_SEARCHES, 'max_read_batches': MAX_READS})
        store.event(scope, run_id, 'context', {'agent': agent, 'job': initial['job'], 'resume_included': False,
                    'company_report_included': bool(prior), 'skills_loaded': []})
        store.event(scope, run_id, 'retrieval_gate', {'decision': 'skip', 'reason': 'Selected job provides initial context; scoped memory is optional'})
        for step in range(step + 1, MAX_TURNS + 1):
            reply = provider.generate(messages, TOOLS, system, stage=f'{agent}_research', output_limit=3000)
            store.event(scope, run_id, 'model_turn', {'step': step, 'call_id': reply.call_id, 'blocks': reply.blocks,
                        'stop_reason': reply.stop_reason, 'tool_names': [b.get('name') for b in reply.blocks if b.get('type') == 'tool_use'],
                        'input_tokens': reply.input_tokens, 'output_tokens': reply.output_tokens})
            if reply.stop_reason == 'max_tokens':
                store.event(scope, run_id, 'output_truncated', {'step': step, 'action': 'incomplete tools discarded'})
                truncations += 1
                if repair_pending:
                    finish('partial', 'repair_output_truncated')
                    return
                if truncations > 1:
                    finish('partial', 'repeated_output_truncation')
                    return
                if step >= MAX_TURNS: break
                messages.append({'role': 'user', 'content': 'Output was truncated. Use a compact tool call and fewer cited findings.'})
                continue
            messages.append({'role': 'assistant', 'content': reply.blocks})
            calls = [b for b in reply.blocks if b.get('type') == 'tool_use']
            if not calls:
                if repair_pending:
                    finish('partial', 'validation_partial')
                    return
                messages.append({'role': 'user', 'content': 'Finish using submit_research with cited evidence or explicit unknowns.'})
                continue
            results = []
            repair_turn = repair_pending
            for call in calls:
                name, args = call.get('name'), call.get('input')
                meta = {'tool_call_id': call['id'], 'parent_call_id': reply.call_id, 'step': step, 'tool': name, 'arguments': args}
                began = time.monotonic()
                store.event(scope, run_id, 'tool_started', meta)
                provider.parent_tool_call_id = call['id']
                try:
                    if report is not None and not repair_pending: raise ValueError('No tools after report submission')
                    if repair_pending and name != 'submit_research':
                        raise ValueError('One compact repair is available: use submit_research only; no additional searches or reads')
                    if name in ('search_sources', 'retrieve_memory') and (not isinstance(args, dict) or set(args) != {'query'} or not isinstance(args['query'], str) or not 1 <= len(args['query'].strip()) <= 300):
                        raise ValueError('Supply one query of 1–300 characters')
                    if name == 'search_sources':
                        key = normalized(args['query'])
                        if key not in search_cache:
                            if searches >= MAX_SEARCHES: raise ValueError('Search limit reached; use available evidence or submit unknowns')
                            searches += 1
                            rows = source_loader(args['query'], job) if source_loader else search_sources(args['query'], saved)
                            if isinstance(rows, tuple): rows = rows[0]
                            for row in rows:
                                if not isinstance(row, dict) or not isinstance(row.get('url'), str) or not public_url(row['url']): continue
                                sid = row.get('id') or source_id(row['url'])
                                sources[sid] = {**row, 'id': sid, 'read_status': 'not_read'}
                            search_cache[key] = [sources[r.get('id') or source_id(r['url'])] for r in rows if isinstance(r, dict) and isinstance(r.get('url'), str) and public_url(r['url'])]
                        result = {'sources': search_cache[key]}
                    elif name == 'read_sources':
                        ids = list(dict.fromkeys(SourceRead.model_validate(args).source_ids))
                        if any(id not in sources for id in ids): raise ValueError('Read only observed source IDs')
                        pending = [sources[id] for id in ids if id not in pages]
                        if pending:
                            if reads >= MAX_READS: raise ValueError('Read limit reached; submit available evidence and unknowns')
                            reads += 1
                            fetched = page_reader(pending) if page_reader else read_sources(pending, saved)
                            store.event(scope, run_id, 'source_checks', {'pages': fetched, 'purpose': 'research'})
                            allowed = {p['id']: p['url'] for p in pending}
                            for p in fetched:
                                if allowed.get(p['id']) == p['url']: pages[p['id']] = p
                            for p in pending:
                                if p['id'] not in pages: pages[p['id']] = {**p, 'read_status': 'unreadable', 'content': ''}
                        result = {'pages': [evidence_view(pages[id]) for id in ids]}
                    elif name == 'load_skill':
                        if args != {}: raise ValueError('load_skill takes no arguments')
                        result = {'content': (ROOT / f'agents/{agent}/skills/SKILL.md').read_text(encoding='utf-8')}
                        store.event(scope, run_id, 'skill_loaded', {'agent': agent, 'name': agent + '-research'})
                    elif name == 'retrieve_memory':
                        result = retrieve(store, scope, agent, args['query'])
                        for rows in result.values():
                            for row in rows: retained_evidence[row['id']] = row.get('text', row.get('summary', ''))
                        store.event(scope, run_id, 'retrieval_gate', {'decision': 'retrieve', 'agent': agent, 'query': args['query'], 'memory_ids': list(retained_evidence)})
                    elif name == 'retain_memory':
                        item = ResearchMemory.model_validate(args)
                        citation = citations_for([item.citation], pages)[0]
                        if writes >= 2: raise ValueError('Memory write limit reached')
                        key = hashlib.sha256(f'{agent}:{item.text}:{citation["source_id"]}'.encode()).hexdigest()[:32]
                        result = store.put(scope, 'procedure' if item.kind == 'procedure' else 'agent_fact', key,
                            {'agent': agent, 'kind': item.kind, 'text': item.text, 'source_id': citation['source_id'],
                             'excerpt': citation['quote'], 'url': citation['url'], 'origin': 'model', 'run_id': run_id,
                             **({'status': 'proposed', 'release_gate': 'regression_evaluation_required'} if item.kind == 'procedure' else {})})
                        writes += 1
                        store.event(scope, run_id, 'memory_retained', {'id': key, 'agent': agent, 'source_id': citation['source_id']})
                    elif name == 'submit_research':
                        if not searches and not reads: raise ValueError('Inspect sources before concluding research')
                        submission_count += 1
                        accepted, errors, resolved, gaps = validate_submission_items(args, agent, job, pages)
                        for key in resolved:
                            pending_errors.pop(key, None)
                        pending_errors.update(errors)
                        for finding in accepted['findings']:
                            key = finding['category'] + ':' + normalized(finding['claim'])
                            if key in accepted_findings or len(accepted_findings) < 5:
                                accepted_findings[key] = finding
                            else:
                                pending_errors['findings.limit'] = {'key': 'findings.limit', 'message': 'findings: cumulative maximum five; additional finding omitted'}
                        for contact in accepted['contacts']:
                            key = normalized(contact['name'])
                            if key in accepted_contacts or len(accepted_contacts) < 3:
                                accepted_contacts[key] = contact
                            else:
                                pending_errors['contacts.limit'] = {'key': 'contacts.limit', 'message': 'contacts: cumulative maximum three; additional contact omitted'}
                        # A repair adds information; it cannot silently retract
                        # an earlier source conflict or uncertainty warning.
                        report_gaps = list(dict.fromkeys([*report_gaps, *gaps]))
                        report = assemble_report(agent, job, pages, list(accepted_findings.values()),
                            list(accepted_contacts.values()), report_gaps, list(pending_errors.values()))
                        repair_pending = bool(pending_errors) and submission_count < 2
                        result = {'accepted': {'findings': len(report['findings']), 'contacts': len(report['contacts'])},
                            'rejected': list(pending_errors.values()), 'action': 'repair_once' if repair_pending else 'finish',
                            'next': 'Correct only rejected fields with exact observed evidence; copy each rejected item repair_id into its replacement, including when changing its claim/name. Valid items are already saved. Put title explanations in unknowns, not role. No further searches or reads.' if repair_pending else 'Report saved.'}
                        store.finish(scope, run_id, 'running', {'report': report,
                            'research_checkpoint': save_submission_checkpoint(),
                            'summary': f"Saved {len(report['findings'])} findings and {len(report['contacts'])} contacts; {'repairing rejected evidence' if repair_pending else 'finishing research'}."})
                        store.event(scope, run_id, 'research_report', report)
                        if pending_errors:
                            store.event(scope, run_id, 'research_items_rejected', {'items': list(pending_errors.values()), 'repair_available': repair_pending})
                    else: raise ValueError('Tool is unavailable; applications, contact and browser actions are not permitted')
                    result['remaining'] = {'searches': MAX_SEARCHES-searches, 'read_batches': MAX_READS-reads, 'decisions': MAX_TURNS-step}
                    store.event(scope, run_id, 'tool_result', {**meta, 'result': result, 'latency_ms': round((time.monotonic()-began)*1000)})
                    results.append({'type': 'tool_result', 'tool_use_id': call['id'], 'content': json.dumps(result)})
                except BudgetStop:
                    store.event(scope, run_id, 'tool_error', {**meta, 'terminal': True, 'message': 'Budget/accounting stop'})
                    raise
                except ValueError as exc:
                    store.event(scope, run_id, 'tool_error', {**meta, 'terminal': False, 'message': str(exc)[:500]})
                    results.append({'type': 'tool_result', 'tool_use_id': call['id'], 'content': str(exc)[:500], 'is_error': True})
                except Exception as exc:
                    store.event(scope, run_id, 'tool_error', {**meta, 'terminal': True, 'error_type': type(exc).__name__})
                    raise
                finally:
                    provider.parent_tool_call_id = None
            messages.append({'role': 'user', 'content': results})
            if report is not None:
                if not repair_pending or repair_turn:
                    partial = bool(pending_errors) or report['status'] == 'insufficient_evidence'
                    finish('partial' if partial else 'completed', 'validation_partial' if pending_errors else 'insufficient_evidence' if partial else 'report_submitted')
                    return
        finish('partial', 'decision_limit')
    except BudgetStop:
        finish('partial', 'budget_or_accounting_limit')
    except Exception as exc:
        store.event(scope, run_id, 'stopped', {'error_type': type(exc).__name__, 'message': str(exc)[:300] if isinstance(exc, ValueError) else 'Research execution failed; inspect trace'})
        finish('failed', 'execution_error')
