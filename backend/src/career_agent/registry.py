"""Inspectable agent catalog. Planned entries cannot be dispatched."""
from pathlib import Path
from .config import readiness
from .harness_contracts import contract

ROOT = Path(__file__).resolve().parents[3]
AGENTS = [
    {'id': 'opportunity', 'name': 'Opportunity', 'implemented': True,
     'purpose': 'Find jobs using public web search or configured Greenhouse boards. LinkedIn browser automation is disabled.',
     'inputs': ['Search settings', 'Relevant feedback and memory on demand'],
     'tools': ['search_jobs (batch)', 'read_postings (batch)', 'retrieve_memory', 'load_skill', 'retain_memory', 'submit_jobs'],
     'outputs': ['Source-linked jobs', 'Search-match reasons and posting quotes', 'Per-filter checks', 'Run trace and validation report'],
     'evals': ['Source URL provenance', 'Exact posting quotes', 'Filter conflicts and unknowns', 'Result and tool limits', 'Human relevance and grounding review']},
    {'id': 'company', 'name': 'Company Research', 'implemented': True,
     'purpose': 'Research one employer and its context for a specific role.',
     'inputs': ['Selected opportunity and employer', 'Scoped company memory on demand'], 'tools': ['search_sources', 'read_sources', 'retrieve_memory', 'load_skill', 'retain_memory', 'submit_research'],
     'outputs': ['Cited company report', 'Unknowns and dated evidence'], 'evals': ['Source quality', 'Freshness', 'Role-specific usefulness']},
    {'id': 'recruiter', 'name': 'Recruiter Research', 'implemented': True,
     'purpose': 'Find publicly supported recruiting contacts for one role; no outreach.',
     'inputs': ['Selected opportunity', 'Employer identity', 'Company report when available'], 'tools': ['search_sources', 'read_sources', 'retrieve_memory', 'load_skill', 'retain_memory', 'submit_research'],
     'outputs': ['Evidence-linked contacts or no result'], 'evals': ['Current affiliation', 'Recruiting relevance', 'No guessed contact details']},
    {'id': 'coordinator', 'name': 'Coordinator', 'implemented': False,
     'purpose': 'Delegate work and react to completion events across the team.',
     'inputs': ['Search objective', 'Agent completion events'], 'tools': ['Dispatch tasks (planned)'],
     'outputs': ['Task assignments', 'Progress summaries'], 'evals': ['Correct routing', 'Duplicate prevention', 'Budget adherence']},
    {'id': 'writing', 'name': 'Application Writing', 'implemented': True,
     'purpose': 'Draft role-specific materials grounded in candidate experience.',
     'inputs': ['Versioned resume and editable cover-letter base', 'Selected job description', 'Optional company evidence'],
     'tools': ['submit_documents (single-pass base-letter editing)'],
     'outputs': ['Source-backed resume and adapted cover letter', 'Job-bound PDF, edit diff and source checks; no submission'],
     'evals': ['Exact source references', 'Protected factual details', 'Factual grounding review', 'Writing quality and role relevance']},
    {'id': 'applying', 'name': 'Application', 'implemented': True,
     'purpose': 'Prepare employer forms in the background for the review queue. A human approves each application before submission. Account creation, login and verification require user handoff. Applying has no Gmail access.',
     'inputs': ['Discovered job queue', 'Shared contact details', 'Base resume', 'Optional writer output'],
     'tools': ['Read Greenhouse, Lever and Ashby form schemas', 'Fill and verify controls by selector', 'Attach resume and cover letter', 'Human-approved executor submission'],
     'outputs': ['Final-review handoff or blocker', 'Per-action trace and cost', 'Episodic outcome and proposed platform lesson'],
     'evals': ['Correct employer and job', 'Factual answers', 'Correct attachment', 'Duplicate prevention', 'Verified submission outcome']},
    {'id': 'tracking', 'name': 'Application Tracking', 'implemented': False,
     'purpose': 'The read-only Gmail tool classifies untrusted mail as interview invitations, rejections, confirmations or other updates. Mail cannot trigger actions. Background polling is planned.',
     'inputs': ['Sender and time window'], 'tools': ['google_application_messages (status classification only)'],
     'outputs': ['Message ID, receipt time and status classification'], 'evals': ['Status classification', 'Read-only access']},
    {'id': 'interview', 'name': 'Interview Coach', 'implemented': False,
     'purpose': 'Prepare questions and practice using role and company research.',
     'inputs': ['Opportunity', 'Company/recruiter research', 'Candidate experience'], 'tools': ['Interview practice (planned)'],
     'outputs': ['Questions', 'Practice feedback'], 'evals': ['Question relevance', 'Grounding', 'Actionable feedback']},
]


def catalog():
    search = readiness()
    drafting = readiness(require_search=False)
    result = []
    for agent in AGENTS:
        if not agent['implemented']:
            result.append({**agent, 'status': 'planned', 'model': 'Not selected', 'version': 'Design only'})
            continue
        status = search if agent['id'] in ('company', 'recruiter') else drafting
        current = contract(agent['id'])
        result.append({**agent, 'status': 'ready' if status['ready'] else 'needs_setup',
                       'model': current['model'], 'version': current['version']})
    return result


def inspect_agent(store, scope, id):
    agent = next((a for a in catalog() if a['id'] == id), None)
    if not agent:
        return None
    live_ids = {r['id'] for r in store.runs(scope) if r.get('mode') in ('anthropic', 'codex', 'openai', 'claude') and r.get('source') != 'fixtures'}
    episodes = [e for e in store.episodes(scope, id) if e['details'].get('mode') != 'rehearsal'
                and not e['details'].get('job_id', '').startswith('fixture:')
                and (not e['details'].get('run_id') or e['details']['run_id'] in live_ids)]
    config = contract(id) if agent['implemented'] else {}
    return {**agent, 'configuration': config, 'memory': {'shared_semantic': store.all(scope, 'fact'),
                               'agent_semantic': [m for m in store.all(scope, 'agent_fact') if m.get('agent') == id],
                               'procedural': [m for m in store.all(scope, 'procedure') if m.get('agent', 'opportunity') == id],
                               'episodic': episodes if agent['implemented'] else []},
            'system_prompt': (ROOT / config['prompt_path']).read_text() if agent['implemented'] else '',
            'skill': (ROOT / ('agents/opportunity/skills/discovery/SKILL.md' if id == 'opportunity' else f'agents/{id}/skills/SKILL.md')).read_text() if agent['implemented'] else '',
            'limits': config.get('limits', {})}
