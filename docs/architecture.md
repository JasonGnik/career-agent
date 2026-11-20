# Agent workspace architecture

The interactive diagrams in `web/app/diagrams.tsx` are the product entry point.
`registry.py` lists each implemented/planned agent, its tools, inputs, outputs and rubric.
Only Opportunity is dispatchable. Planned specialists have design views, not simulated runs.

## Opportunity harness

Task and immutable inputs → role/instructions/skill → initial retrieval → model/tool loop
→ validated assessments → persisted result, trace and episode.

The loop can retrieve more memory, call metered public web discovery, fetch configured
employer boards, and retain useful memory. Up to eight model turns, three discovery calls,
one Tavily basic search and one extraction request per discovery call,
five memory writes, and one-to-ten returned results. Limits are independent of cost:
provider generation reserves token/search spend before execution and settles returned usage.

Candidate semantic knowledge is shared. Agent knowledge, procedures and dated episodes
carry candidate and agent scopes. Episodic memory resides in its own physical database.
Model-selected distillation happens inside the loop; no dreaming or automatic extra calls.
Source excerpts and IDs are required. Learned procedures cannot expand permissions.

## LLM Ops

Trace → observe tokens/latency/cost → deterministic execution checks → human quality
review → manual diagnosis → code change and re-evaluation. The app shows this diagram
separately from the harness. It does not equate valid references with semantic truth.
LLM-as-judge, auto-diagnosis and automated release gates remain planned.

Public web discovery defaults to Tavily basic search plus one bounded model extraction.
An explicit legacy option uses Anthropic server search. Search credits and model
tokens are metered separately. CLI OAuth is separate from the product API key.
The adapter rejects URLs absent from actual search output. It does not locally fetch
arbitrary URLs or use a logged-in LinkedIn session. Observed URLs do not independently
prove extracted facts or vacancy availability. Radius/industry/free-text checks may
remain unknown; strict unknown exclusion can return no jobs.

## Local execution boundary

FastAPI and the queue worker share scoped SQLite state; Next.js is the inspector/control
surface. A browser/API disconnect does not stop a run. A worker restart marks in-flight
work interrupted without replaying uncertain paid steps. The fixed local HTTP identity
is not hosted authentication. No applications, messages, schedules or specialist handoffs
are triggered. The first live run requires configuration and explicit enablement.

## Proposed next workflow — 2026-11-09, not implemented

Discovery and application preparation should be separate persisted stages:

Coordinator → Opportunity batch → deduplicated work queue → Company Research and
Recruiter Research → Application Writing → supported application workflow → receipt.

Opportunity should aim for a configurable batch (for example 20 suitable new jobs),
persisting leads as they arrive. It may need several searches; one batch is not one
LLM call. Stop on quality, source exhaustion or budget rather than filling a quota.
The existing result schema still permits at most ten results, and there is no new
backlog or applied-job exclusion yet. This section records a proposal, not a release.

Keep company/recruiter research as bounded specialist agents with separate outputs,
memory, traces and rubrics. The coordinator can invoke each through a task/tool
interface. Each owns skills and uses shared search/browser adapters; separate agents
do not require different models or always-running processes. Reuse fresh company
research across jobs at the same employer, adding role-specific context. Recruiter
research can legitimately return no supported contact and must not stall writing.

Maintain application status as structured database state, separate from model
memory. Deduplicate by employer posting/requisition identity and canonical URL, with
careful cross-board matching. Exclude already-applied, active and explicitly skipped
items before research and recheck atomically before submission. Import or record
prior applications made outside this app. An uncertain submission needs verification,
not an automatic retry. Queue/retry/metrics bookkeeping does not need LLM calls.

The eight-turn setting is a provisional discovery guard, not a team-wide budget or
eight turns for all twenty jobs. Benchmark each stage separately and preserve partial
progress. The first measured discovery test can still use three results before
expanding the batch target and writing the remaining specialists.

Waku reference inspected read-only: `waku/memory/retrieval_gate.py` in the local
agent-lab project uses a small model to return retrieve/query/reason and retrieves
on gate errors. Its runtime loads matching procedural skills separately. No Waku
code or runtime data was copied. For our narrower task, load current resume/settings
unconditionally, use database checks for application state, and consider a cheap gate
only for additional historical memory. Skip a gate call when there is no relevant
memory store to search. Keep tool contracts, source/scope rules and retrieval limits
explicit without prescribing the model's internal reasoning. Current retrieval still
uses the fixed initial policy until this change is implemented and evaluated.
