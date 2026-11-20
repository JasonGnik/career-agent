'use client';
import { useId, useState } from 'react';
import { Button } from '@astryxdesign/core/Button';
import type { ReactNode } from 'react';
import type { Agent, TraceEvent } from './types';

type Source = { path: string; symbol: string };
type Node = { id: string; title: string; sub: string; detail: string; x: number; y: number; w?: number; h?: number; event?: string; manual?: boolean; diamond?: boolean; sources: Source[] };
type Edge = { d: string; dashed?: boolean; label?: string; x?: number; y?: number };
const backend = (file: string, symbol: string): Source => ({ path: `backend/src/career_agent/${file}.py`, symbol });
const harness = (symbol: string) => backend('harness', symbol);
const opsNodes = (x: number, y: number): Node[] => [
  { id: 'trace', title: 'Trace', sub: 'Events · one timeline per run', detail: 'Every recorded event has a run ID, timestamp and payload. Trace events live in application.db, not in the episodic database. Inspect actual events in the LLM Ops tab.', x, y, event: 'run_started', sources: [backend('store', 'Store.event / Store.events'), harness('execute')] },
  { id: 'observe', title: 'Observability', sub: 'Tokens · time · searches · cost', detail: 'Model and Tavily requests reserve estimated cost, then record token usage or search credits and latency separately. Tavily cost uses its PAYG equivalent, including when free credits apply. Uncertain charges remain reserved. This is estimated spend, not an invoice guarantee.', x, y: y + 120, event: 'usage', sources: [backend('providers', 'AnthropicProvider.generate'), backend('store', 'Store.reserve / Store.settle')] },
  { id: 'checks', title: 'Execution checks', sub: 'Schemas · evidence IDs · limits', detail: 'Automatic checks validate references, result counts and filter uncertainty. Passing does not prove a job is relevant or that a source supports every generated claim.', x, y: y + 240, event: 'evaluation', sources: [harness('submit_jobs branch'), backend('models', 'DiscoverySubmission'), backend('filters', 'apply_filters')] },
  { id: 'quality', title: 'Quality review', sub: 'Local fit checks + user feedback', detail: 'Opportunity fit checks inspect experience requirements and explicit feedback. Saved-job replay records results without new search or model calls. Automatic findings remain distinct from user preferences; other agents still use separate human quality review. No LLM judge is implemented.', x, y: y + 360, event: 'quality_review', sources: [backend('api', 'review'), { path: 'web/app/page.tsx', symbol: 'QualityForm' }] },
  { id: 'release', title: 'Diagnose + improve', sub: 'Feedback → memory · skills gated', detail: 'Explicit job feedback can update candidate preference memory and the next discovery context. Automatic outliers create review findings. New Opportunity procedural memories are proposed, not active; regression evaluation and a versioned engineering change are required before promotion. No autonomous skill release is implemented.', x, y: y + 480, manual: true, sources: [{ path: 'backend/tests/test_live_workspace.py', symbol: 'Live-path tests with fake providers' }, { path: 'agents/opportunity/system.md', symbol: 'Versioned instructions' }] },
];

export function HarnessDiagram({ agent, events = [] }: { agent: Agent; events?: TraceEvent[] }) {
  if (agent.id === 'applying') return <Diagram title="Application · checkpointed browser workflow" events={events} width={1100} height={580} nodes={[
    {id:'input',title:'Job + frozen materials',sub:'Original resume · job-bound letter',detail:'Uses the saved job description, immutable material versions and candidate facts. Source requirements cannot establish candidate qualifications.',x:40,y:80,w:290,event:'run_started',sources:[backend('applying','execute_application'),backend('application_materials','resolve_materials')]},
    {id:'loop',title:'Observe → choose → verify',sub:'One browser · persisted checkpoint',detail:'The model chooses bounded tools. Each successful action is observed and checkpointed. Per-run limits are recorded in the trace; retries do not discard verified state.',x:400,y:80,w:290,event:'tool_started',sources:[backend('applying','execute_application')]},
    {id:'finish',title:'Receipt → dashboard',sub:'Authorized submission only',detail:'Checks job identity, selected answers and attachments. Claims one submission attempt. Uncertain attempts are reconciled before any retry; a confirmed receipt updates the tracker.',x:760,y:80,w:290,event:'run_finished',sources:[backend('application_submission','validate_submission / reconcile_submission_observation')]},
    {id:'memory',title:'Evidence retrieval',sub:'Resume · answers · scoped lessons',detail:'Candidate evidence stays separate from employer context and generated drafts. Confirmed answers retain provenance. Missing evidence pauses this job rather than fabricating a qualification.',x:200,y:300,w:300,event:'answer_evidence_retrieved',sources:[backend('application_judgment','assess_questions'),backend('consolidation','consolidate')]},
    {id:'ops',title:'Per-job LLM Ops',sub:'Tools · answers · cost · checks',detail:'Inspect actual request/model, source IDs, judgments, browser actions, receipts and outcomes. Local validation is distinguished from semantic quality evaluation.',x:650,y:300,w:300,event:'evaluation',sources:[backend('providers','generate'),backend('application_submission','record_confirmed_submission')]}
  ]} edges={[{d:'M330 120H400'},{d:'M690 120H760'},{d:'M350 300V210H500V162',dashed:true},{d:'M900 162V250H800V300'}]} />;
  if (agent.implemented && agent.id === 'writing') return <WritingDiagram agent={agent} events={events} />;
  if (agent.implemented && ['company', 'recruiter'].includes(agent.id)) return <ResearchDiagram agent={agent} events={events} />;
  // Planned specialists have a conceptual topology, never Opportunity's source map or limits.
  if (!agent.implemented) return <Diagram key={agent.id} title={`${agent.name} · proposed harness`} planned events={[]} width={1040} height={410}
    nodes={[
      { id: 'input', title: 'Assignment', sub: 'Inputs to be finalized', detail: agent.inputs.join(' · '), x: 55, y: 100, w: 270, sources: [backend('registry', 'AGENTS')] },
      { id: 'specialist', title: agent.name, sub: 'Harness not implemented', detail: `${agent.purpose} Its model, retrieval policy, memory-write rules and execution limits still need their own implementation.`, x: 385, y: 100, w: 270, sources: [backend('registry', 'AGENTS')] },
      { id: 'output', title: 'Deliverables', sub: 'Contract only', detail: agent.outputs.join(' · '), x: 715, y: 100, w: 270, sources: [backend('registry', 'AGENTS')] },
      { id: 'memory', title: 'Specialist memory', sub: 'Separate scope + shared candidate', detail: 'The catalog exposes separate specialist memory namespaces. No model runs or memory-writing loop exist for this specialist yet.', x: 385, y: 275, w: 270, sources: [backend('registry', 'inspect_agent')] },
    ]} edges={[{ d: 'M325 141H385' }, { d: 'M655 141H715' }, { d: 'M520 275V182', dashed: true }]} />;
  const nodes: Node[] = [
    { id: 'input', title: 'Request + queue', sub: 'Goal · filters · job target', detail: 'Run Opportunity posts to /runs; preparation batches enter through /campaigns. Setup is checked, Store.enqueue saves an immutable input snapshot, and the independent worker claims it. The API is an entry point; the worker runs the harness.', x: 50, y: 150, w: 185, event: 'run_started', sources: [backend('api', 'create_run'), backend('store', 'Store.enqueue'), backend('worker', 'main')] },
    { id: 'context', title: 'Working memory', sub: 'Context assembled for this run', detail: 'Initial context contains search settings, the job target and the date. No resume, biography or full memory dump. The agent can retrieve relevant feedback and load skills when useful. Tool replies accumulate within the bounded run.', x: 275, y: 150, w: 235, event: 'context', sources: [backend('store', 'Store.snapshot'), harness('execute · initial messages'), { path: 'agents/opportunity/system.md', symbol: 'System instructions' }] },
    { id: 'model', title: 'LLM agent', sub: 'Reason · choose next tool', detail: `Configured model: ${agent.model}. A bounded number of model turns scales with the requested batch target. The model selects permitted tools; Python executes them and feeds back results or recoverable validation errors. submit_jobs saves matches cumulatively; below-target submissions continue until a search, read, decision or spending endpoint.`, x: 565, y: 150, w: 210, event: 'model_turn', sources: [harness('execute · MAX_TURNS / endpoint'), backend('providers', 'AnthropicProvider.respond')] },
    { id: 'tools', title: 'Tool calls', sub: 'Search batch · read pages · finish', detail: 'search_jobs returns a batch of leads without an extra model extraction call. read_postings reads up to ten observed pages together and caches them. Memory and skill tools are optional. submit_jobs checkpoints accepted jobs and reports the remaining target. The chosen source is public web, employer boards, or the dedicated LinkedIn browser. Browser access is serialized with persistent action limits and stops on challenges; it cannot apply or message. Company and recruiter research are optional separate stages, queued after discovery when selected.', x: 565, y: 285, w: 210, event: 'tool_result', sources: [harness('TOOLS / execute tool dispatch'), backend('discovery', 'web_jobs'), backend('tavily_search', 'search / web_jobs'), backend('sources', 'greenhouse'), backend('browser_source', 'search_leads / read_postings')] },
    { id: 'output', title: 'Validate + finish', sub: 'Jobs · source quotes · unknowns', detail: 'Results must reference readable observed postings and exact supporting quotes. Closed, duplicate and known-conflicting postings are excluded. Unreadable pages and repair-needed outputs remain distinct pending outcomes. Reaching the target completes the run; reaching a limit yields partial results and an explicit stop reason. The output explains search relevance, not resume fit. Human review evaluates usefulness; readable does not mean certified open.', x: 825, y: 150, w: 190, event: 'evaluation', sources: [harness('submit_jobs / completion / exception handler'), backend('store', 'Store.finish')] },
    { id: 'retrieve', title: 'Retrieval gate', sub: 'Retrieve only when useful', detail: 'Initial context skips memory. The model may call retrieve_memory for matching preferences, feedback, specialist knowledge or procedures. Retrieval uses keyword overlap and records selected IDs; no embeddings, FTS5 or graph traversal are implemented.', x: 275, y: 440, w: 235, h: 125, diamond: true, event: 'retrieval_gate', sources: [harness('retrieve / initial retrieval_gate event')] },
    { id: 'procedural', title: 'Procedural', sub: 'Baseline skill + learned lessons', detail: 'The discovery skill description is advertised initially. load_skill loads SKILL.md or its web-search reference only when chosen. Learned procedures are retrieved separately and treated as advisory evidence. Skill files are versioned; the model does not autonomously rewrite them.', x: 70, y: 665, w: 270, sources: [{ path: 'agents/opportunity/skills/discovery/SKILL.md', symbol: 'Baseline procedural memory' }, harness('retain_memory · procedure'), backend('store', 'Store.snapshot')] },
    { id: 'semantic', title: 'Semantic', sub: 'Candidate facts + agent knowledge', detail: 'application.db records use fact for shared candidate knowledge and agent_fact for Opportunity knowledge. Entries retain source ID, exact excerpt, origin and run ID. Matching a source excerpt is a provenance check, not proof that the saved interpretation is true. Contradiction resolution is not implemented.', x: 370, y: 665, w: 270, sources: [backend('store', 'records table / Store.snapshot'), harness('retain_memory · experience / preference / agent_knowledge')] },
    { id: 'episodic', title: 'Episodic', sub: 'Separate episodic.db · dated runs', detail: 'Run outcomes and job feedback are stored in a separate SQLite database with candidate and agent scopes. Current summaries are brief outcomes, not full conversation transcripts. Full tool events live separately in application.db. Later runs can retrieve these episodes and distill useful lessons.', x: 670, y: 665, w: 270, sources: [backend('store', 'Store.episode / Store.episodes'), backend('api', 'feedback'), harness('completion and failure paths')] },
    { id: 'retain', title: 'Distill + retain', sub: 'Inside the loop · source-linked · optional', detail: 'The LLM calls retain_memory when something is worth saving. Retrieved episodes can supply preferences and lessons; inspected postings can supply specialist knowledge. Discovery does not distill resume biography. Up to five writes, within the existing loop. No periodic consolidation or dreaming worker runs.', x: 355, y: 855, w: 350, event: 'memory_retained', sources: [harness('retain_memory branch'), backend('models', 'MemoryInput'), backend('store', 'Store.put')] },
    ...opsNodes(1060, 150),
  ];
  const edges: Edge[] = [
    { d: 'M235 191H275' }, { d: 'M510 191H565' },
    { d: 'M655 232V285', label: 'call', x: 620, y: 263 }, { d: 'M695 285V232', label: 'result', x: 705, y: 263 },
    { d: 'M775 191H825' },
    { d: 'M392 440V232', dashed: true, label: 'retrieved context', x: 410, y: 405 },
    { d: 'M565 326H520V502H510', dashed: true, label: 'retrieve_memory', x: 535, y: 460 },
    { d: 'M205 665V270H330V232', dashed: true, label: 'optional skill / lessons', x: 65, y: 255 }, { d: 'M505 665L450 550', dashed: true }, { d: 'M805 665L510 520', dashed: true },
    { d: 'M920 232V610H805V665', label: 'save dated outcome', x: 765, y: 585 },
    { d: 'M805 747V896H705', dashed: true, label: 'source episodes', x: 820, y: 822 },
    { d: 'M505 855V747', label: 'distill facts', x: 520, y: 810 }, { d: 'M355 896H205V747', label: 'retain lessons', x: 220, y: 810 },
    { d: 'M1015 191H1060' },
    ...[232, 352, 472, 592].map(y => ({ d: `M1177 ${y}V${y + 38}` })),
    { d: 'M1295 671H1320V85H670V150', dashed: true, label: 'manual feedback → prompt / tool / model changes', x: 735, y: 76 },
  ];
  return <Diagram key={agent.id} title={`${agent.name} · harness architecture`} nodes={nodes} edges={edges} events={events} width={1360} height={990}>
    <rect className="diagram-boundary" x="24" y="110" width="1306" height="855" rx="22" />
    <text className="diagram-caption" x="50" y="53">HARNESS — LOCAL WORKER · PERSISTED RUN STATE</text>
    <rect className="diagram-loop" x="545" y="125" width="250" height="270" rx="20" />
    <text className="diagram-caption accent" x="565" y="115">BOUNDED LOOP · TARGET-AWARE LIMITS</text>
    <text className="diagram-caption" x="70" y="616">MEMORY — CANDIDATE + SPECIALIST SCOPES</text>
    <rect className="diagram-memory" x="50" y="635" width="910" height="142" rx="18" />
    <rect className="diagram-ops" x="1040" y="125" width="275" height="638" rx="20" />
    <text className="diagram-caption accent" x="1060" y="115">LLM OPS</text>
    <text className="diagram-label" x="565" y="425">Turn limit · search limit · spend guard</text>
    <text className="diagram-label" x="70" y="947">Search settings + recent explicit feedback start the run. Other memory and skills load on demand.</text>
  </Diagram>;
}

function ResearchDiagram({ agent, events }: { agent: Agent; events: TraceEvent[] }) {
  const nodes: Node[] = [
    { id: 'input', title: 'Selected opportunity', sub: 'Immutable job + company identity', detail: 'Choose a discovered job. Research is queued with a saved job snapshot. Repeat clicks reuse work; refreshing a report is explicit.', x: 45, y: 95, w: 290, event: 'run_started', sources: [backend('api', 'create_research'), backend('store', 'enqueue_research / claim')] },
    { id: 'context', title: 'Working memory', sub: 'Job · company report · date', detail: 'Recruiter research may use a company report as untrusted background. Its source URLs must still be read before supporting new claims. No resume or private messages enter this context.', x: 405, y: 95, w: 290, event: 'context', sources: [backend('research', 'execute_research')] },
    { id: 'model', title: agent.name, sub: 'Choose tools · ≤ 6 decisions', detail: 'Each specialist has separate instructions, skills and memory. Two searches and two read batches bound the work; they are not mandatory quotas.', x: 765, y: 95, w: 290, event: 'model_turn', sources: [backend('research', 'execute_research'), { path: `agents/${agent.id}/system.md`, symbol: 'Specialist instructions' }] },
    { id: 'retrieve', title: 'Scoped memory', sub: 'Semantic · procedural · episodic', detail: 'Optional keyword retrieval loads this specialist’s prior facts, learned procedures and dated episodes. Source-linked memory writes are explicit tools. No dreaming worker.', x: 405, y: 285, w: 290, event: 'retrieval_gate', sources: [backend('research', 'retrieve / retain_memory'), { path: `agents/${agent.id}/skills/SKILL.md`, symbol: 'Optional research skill' }] },
    { id: 'tools', title: 'Search + read', sub: 'Shared cache · shared allowance', detail: 'One application worker executes queued agents sequentially. Public research uses metered Tavily requests and shared evidence. No application, messaging or arbitrary browser actions are exposed.', x: 765, y: 285, w: 290, event: 'tool_result', sources: [backend('research_sources', 'search_sources / read_sources'), backend('worker', 'main'), backend('store', 'reserve')] },
    { id: 'output', title: 'Validate report', sub: 'Quotes · identity · uncertainty', detail: 'Citations quote inspected pages exactly. Recruiter name, role and affiliation require cited evidence. No emails are guessed. Public affiliation does not prove ownership of this vacancy; uncertainty remains visible.', x: 45, y: 485, w: 290, event: 'evaluation', sources: [backend('research', 'validate_report / finish')] },
    { id: 'trace', title: 'Trace + cost', sub: 'Each tool · response · fee', detail: 'Each run has its own trace, source evidence and usage-based costs. All paid calls share one experiment allowance. Open LLM Ops to inspect it.', x: 405, y: 485, w: 290, event: 'usage', sources: [backend('store', 'event / experiment_budget'), { path: 'web/app/ops.tsx', symbol: 'RunTrace / OpsMetrics' }] },
    { id: 'episode', title: 'Saved outcome', sub: 'Report + specialist episode', detail: 'Reports and dated outcomes persist in separate specialist scopes. No applications or messages are sent.', x: 765, y: 485, w: 290, event: 'run_finished', sources: [backend('research', 'finish'), backend('store', 'episode')] },
  ];
  return <Diagram key={agent.id} title={`${agent.name} · evidence workflow`} events={events} nodes={nodes} width={1100} height={690} edges={[
    { d: 'M335 136H405' }, { d: 'M695 136H765' }, { d: 'M890 177V285', label: 'tool call', x: 795, y: 240 }, { d: 'M930 285V177' },
    { d: 'M550 285V177', dashed: true, label: 'optional', x: 570, y: 240 }, { d: 'M765 326H695', dashed: true },
    { d: 'M765 326H190V485', label: 'submit cited report', x: 205, y: 435 }, { d: 'M335 526H405' }, { d: 'M695 526H765' },
  ]}><rect className="diagram-boundary" x="20" y="50" width="1060" height="590" rx="22" /><text className="diagram-caption" x="45" y="35">ONE SHARED WORKER · SEPARATE SPECIALIST HARNESSES</text><rect className="diagram-loop" x="745" y="75" width="330" height="310" rx="18" /></Diagram>;
}

function WritingDiagram({ agent, events }: { agent: Agent; events: TraceEvent[] }) {
  return <Diagram title="Writing · uploaded base-letter adaptation" events={events} width={1100} height={580} nodes={[
    {id:'input',title:'Frozen source bundle',sub:'Resume · base letter · job description',detail:'Uses versioned uploads and the inspected job description. Candidate facts and employer requirements remain separate. The original resume bytes are preserved.',x:40,y:80,w:290,event:'context',sources:[backend('writing_store','writing_snapshot'),backend('writing_structured','execute_structured_writing')]},
    {id:'model',title:'Adapt the base letter',sub:'One call · no automatic reviewer',detail:`Configured model: ${agent.model}. The uploaded-base path makes one structured drafting call. No web search, browser, memory tools or five-turn writing loop are exposed. Other legacy formats have different paths. Inspect the run configuration for the actual model and prompt.`,x:400,y:80,w:290,event:'model_request',sources:[backend('writing_structured','execute_structured_writing'),{path:'agents/writing/base-letter-system.md',symbol:'Base adaptation prompt'}]},
    {id:'output',title:'Validate + render',sub:'Letter diff · job-bound PDF',detail:'Checks source references and candidate boundaries, preserves the resume, and saves an integrity-checked cover letter linked to this job and run. Mechanical checks are not proof of excellent prose.',x:760,y:80,w:290,event:'evaluation',sources:[backend('writing_documents','validate_tailored_materials / render_documents'),backend('application_materials','resolve_materials')]},
    {id:'memory',title:'Retrieval gate: skip',sub:'Sources already provide this task',detail:'The base-edit path uses its frozen documents rather than retrieving historical reports. It records a writing episode. Scoped archive and consolidation remain available to the system; generated letter text is not new candidate truth.',x:200,y:300,w:300,event:'retrieval_gate',sources:[backend('writing_structured','execute_structured_writing'),backend('consolidation','record_run_memory')]},
    {id:'ops',title:'Writing LLM Ops',sub:'Actual request · diff · tokens · cost',detail:'Trace the actual prompt, tools, model, input/output tokens, source checks, render outcome and usage-based cost. Editorial review is explicitly not run for single-pass base editing.',x:650,y:300,w:300,event:'usage',sources:[backend('providers','generate'),backend('writing_structured','evaluation')]}
  ]} edges={[{d:'M330 120H400'},{d:'M690 120H760'},{d:'M350 300V210H500V162',dashed:true},{d:'M900 162V250H800V300'}]} />;
}

export function OpsDiagram({ events = [] }: { events?: TraceEvent[] }) {
  const nodes = opsNodes(60, 105).map((node, i) => ({ ...node, x: [60, 390, 720, 720, 390][i], y: i < 3 ? 105 : 305, w: 260 }));
  return <Diagram title="LLM Ops · observe, evaluate, improve" nodes={nodes} events={events} width={1040} height={470} edges={[
    { d: 'M320 146H390' }, { d: 'M650 146H720' }, { d: 'M850 187V305' },
    { d: 'M720 346H650', dashed: true }, { d: 'M390 346H190V187', dashed: true, label: 'tested changes', x: 210, y: 278 },
  ]}><rect className="diagram-boundary" x="25" y="55" width="990" height="370" rx="20" /><text className="diagram-caption" x="60" y="85">EXECUTION HEALTH ≠ OUTPUT QUALITY</text></Diagram>;
}

function Diagram({ title, nodes, edges, events, planned = false, width, height, children }: { title: string; nodes: Node[]; edges: Edge[]; events: TraceEvent[]; planned?: boolean; width: number; height: number; children?: ReactNode }) {
  const [selected, setSelected] = useState('');
  const [expanded, setExpanded] = useState(false);
  const [copied, setCopied] = useState('');
  const node = nodes.find(n => n.id === selected);
  const last = events[events.length - 1];
  const live = !!last && !events.some(e => e.kind === 'run_finished');
  const hasNode = (id: string) => nodes.some(n => n.id === id);
  const stage = !live ? '' : /retrieval/.test(last.kind) ? (hasNode('retrieve') ? 'retrieve' : 'memory') : /context/.test(last.kind) ? 'context' : /evaluation/.test(last.kind) ? (hasNode('output') ? 'output' : 'validate') : /tool_started|browser_|search_|posting_checks|web_sources|skill_loaded/.test(last.kind) ? 'tools' : /memory_retained/.test(last.kind) ? (hasNode('retain') ? 'retain' : 'memory') : 'model';
  const activeNode = !live ? '' : hasNode(stage) ? stage : nodes.find(n => n.event === last.kind)?.id || '';
  const marker = useId().replaceAll(':', '');
  async function copyPath(path: string) {
    try { await navigator.clipboard.writeText(path); setCopied(path); }
    catch { setCopied('Copy unavailable; select the path below.'); }
  }
  return <section className="diagram-panel architecture"><div className="diagram-heading"><div><span className="diagram-eyebrow">ARCHITECTURE / CLICK ANY BOX</span><h3>{title}</h3></div><Button label={expanded ? 'Fit view' : 'Larger view'} variant="secondary" className="diagram-size" aria-pressed={expanded} onClick={() => setExpanded(!expanded)} /></div>
    <div className="diagram-legend"><span>{planned ? 'Design only · no active harness' : events.length ? 'Green = observed · blue outline = current stage while running' : 'Definition view · no run events'}</span><span>Solid → execution / data · Dashed → retrieval / feedback</span></div>
    <div className="diagram-scroll" tabIndex={0} role="region" aria-label="Scrollable architecture canvas"><svg style={expanded ? { width, minWidth: width } : undefined} viewBox={`0 0 ${width} ${height}`} role="group" aria-label={title}>
      <defs><marker id={marker} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0L10 5L0 10Z" fill="var(--diagram-edge)" /></marker></defs>
      {children}
      {edges.map((edge, i) => <g key={i}><path d={edge.d} fill="none" stroke="var(--diagram-edge)" strokeWidth="1.6" strokeDasharray={edge.dashed ? '5 5' : undefined} markerEnd={`url(#${marker})`} />{edge.label && <text className="diagram-label" x={edge.x} y={edge.y}>{edge.label}</text>}</g>)}
      {nodes.map(n => { const seen = !planned && n.event && events.some(e => e.kind === n.event); const w = n.w || 235, h = n.h || 82; return <g key={n.id} role="button" tabIndex={0} aria-label={`Inspect ${n.title}`} aria-pressed={selected === n.id} onClick={() => { setSelected(n.id); setCopied(''); }} onKeyDown={e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setSelected(n.id); setCopied(''); } }} className={`diagram-node ${seen ? 'observed' : ''} ${activeNode === n.id ? 'active-node' : ''} ${selected === n.id ? 'chosen' : ''} ${n.diamond ? 'gate' : ''}`}>
        {n.diamond ? <path className="node-shape" d={`M${n.x + w / 2} ${n.y}L${n.x + w} ${n.y + h / 2}L${n.x + w / 2} ${n.y + h}L${n.x} ${n.y + h / 2}Z`} /> : <rect className="node-shape" x={n.x} y={n.y} width={w} height={h} rx="12" strokeDasharray={planned || n.manual ? '5 4' : undefined} />}
        <text x={n.diamond ? n.x + w / 2 : n.x + 17} y={n.diamond ? n.y + 59 : n.y + 34} textAnchor={n.diamond ? 'middle' : undefined} className="node-title">{n.title}</text><text x={n.diamond ? n.x + w / 2 : n.x + 17} y={n.diamond ? n.y + 80 : n.y + 58} textAnchor={n.diamond ? 'middle' : undefined} className="node-sub">{n.sub}</text>
        {seen && <circle cx={n.x + w - 12} cy={n.y + 12} r="4" fill="var(--color-text-success)" />}
      </g>; })}
    </svg></div>
    <div className="diagram-detail" aria-live="polite"><span className="diagram-eyebrow">{node ? 'INSPECTING COMPONENT' : 'IMPLEMENTATION INSPECTOR'}</span><h4>{node?.title || 'Follow a request through the harness'}</h4><p>{node?.detail || 'Select a box to see what it actually does and which files implement it. In VS Code, open the career-agent folder, then press Cmd+P and paste a file path below.'}</p>
      {node && <div className="diagram-sources"><span>FILES · CLICK TO COPY · OPEN WITH CMD+P IN VS CODE</span>{node.sources.map(s => <button key={s.path + s.symbol} onClick={() => copyPath(s.path)} title={`Copy ${s.path}`}><code>{s.path}</code><small>{copied === s.path ? 'Copied path' : s.symbol}</small></button>)}{copied.startsWith('Copy unavailable') && <p>{copied}</p>}</div>}
    </div></section>;
}
