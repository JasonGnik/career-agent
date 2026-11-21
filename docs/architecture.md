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

## Resume and LinkedIn PDF import (CA-12)

The upload endpoints read the original file locally and normalize whitespace within each line.
With live execution enabled, AnthropicProvider sends this text as untrusted data to
`CAREER_PROFILE_IMPORT_MODEL` (default `claude-haiku-5-5`). One forced tool returns
observations with a category and supporting quote. Role observations specify company, title
and field, education observations specify school and field, and named entries such as skills
supply their printed names. The importer builds canonical keys using the offline parser's
slug rules. It also accepts earlier keys with or without their category prefix. Interests
have no supported profile field and appear in the drop report if proposed. Each experience
bullet gets its own fact. The importer checks each quote against the document, allowing only
whitespace differences, then stores the actual source span. It accepts common skill category
aliases and checks each value in a comma-separated list against the quote. A summary quoted
from a marked experience bullet can be reassigned using its position under a role header.

After each call, the importer checks accepted quotes against marked bullets, date-bearing role
headers, skills lines and education entries. Up to two follow-up calls receive the uncovered
lines with their nearest headers. Each call uses the same run ID and spending cap. The document
record and upload response contain the extractor version, coverage, remaining lines, rejected
observations, and each call's stop reason, output limit and token usage.

Every explicit upload runs extraction again. Identical bytes within a candidate and source
kind reuse the document, original attachment and matching fact IDs, including after a rename.
New observations are added and vanished ones are superseded. User corrections and removals
remain in the history. With live execution enabled, API startup runs the same extraction on
each stale document's stored text. If a pass reaches its token limit, verified complete rows
contribute to coverage and remaining candidates go through the same bounded follow-up loop.
On that import, reconciliation retains unmatched previous facts because the model may also
have omitted fields outside the coverage check. A provider or budget failure aborts the update.
With live execution disabled, explicit uploads use the offline parser. Offline startup
preserves existing model extractions. The live benchmark instructions include a standalone
evaluation for checking bullet coverage. [Live evaluation](live-test.md#evaluate-profile-import-alone)

## Review-packet resume tailoring (CA-12)

Explicit skill lists supply one quoted observation per entry. Imports, startup recovery and the private replay reconcile these observations with user edits and removals. The writer can substitute an equivalent whole skill name recognized by the host, such as PostgreSQL for Postgres. The skill's own observation must pass claim review. The host sorts the final skill names by posting match and retains the original skill inventory. Source education and role headers are immutable.

Before export the host compares the proposed resume with its grounded, rendered base on history, duplicates, parser safety, brevity and skills coverage. If the full proposal regresses, it checks the ordering and replays edits individually, recording each reversal in the diff. These checks run locally. For model-written packets, Haiku then grades both rendered texts with the same additive rubric. The packet exports the tailored version when it clears the configured margin. A smaller gain or incomplete grading selects the grounded base. The review card shows the fallback reason. [Operator replay](rubric-evals.md#five-posting-haiku-tailoring-replay)

Packet generation reads a selected structured resume and active, sufficiently confident profile observations in the same candidate scope. Haiku quotes posting requirements and classifies them as evidenced, undersold, lacks or unknown. In the same call it pairs verbatim base evidence phrases with the corresponding terms in each requirement. The host checks both spans and assigns a requirement ID. The writer can propose one change per line per attempt for an evidenced or undersold requirement. Each attempt in `resume.json` includes the requirement ID, exact posting term and cited profile facts. Only the targeted undersold requirement can authorize strengthening. Linked interview stories and skill evidence can supply role-specific support.

On a mapped line each visible piece of evidence must retain its source phrase or its corresponding posting term. The host also checks existing literal qualifications and quantities. The shared reviewer still judges what the proposed line asserts. For every fit tier the final within-role order puts verified must-have evidence first, using posting order to break ties between requirements. Among bullets supporting that requirement it favors an explicit term in the rendered wording. On stretch postings, the number of supported undersold requirements and finder-highlighted evidence break ties between bullets before the writer's ordering. The host ranks the wording that survived review and export checks.

A re-ingest can withdraw observations from the selected document. The base uses its current extraction and preserves warnings for user removals, corrections and disputed role anchors. Requirement quotes can span whitespace differences. The map retains the original posting span and excludes untraceable rows. Verified rows in a partial map can still guide edits.

A shared checker batches changed lines, decomposes them into claims and tags each claim type. Both Haiku review passes use a strict tool with a verdict enum, a short reason and cited fact IDs. A rejection sends the line to revision. Before release, a second reviewer independently checks claims about causation, scope, time, ownership, metrics and people assignments against their own citations. Resume proposals must also match the original source fact and preserve ownership, scope and quantities. The host checks numbers, bounds, units of measure, collective counts, explicit rate denominators and swaps between separately numbered head nouns. It prefers the source quote. A different modifier or an ambiguous counted object goes to the reviewers with a quantity hint. Dates can change position in a sentence. Cover quantities are checked after classification so a proposed meeting duration can be distinguished from past experience.

Missing proposal IDs get one citation-selection turn within the caller’s admissible facts. The independent reviewer verifies factual claims grounded by that repair. A malformed analysis unit gets one isolated retry with its eligible IDs. In the independent pass, a valid veto blocks the line. Valid decisions survive a malformed sibling. Unresolved claims get one repair batch with one unit and citation list per claim. A claim still missing or duplicated gets one final isolated coverage check. A persistent protocol failure withholds the line. Provider errors and budget stops propagate immediately. A rejected line gets one revision opportunity. The final packet stores a reversible diff, the model assessments, the requirement counts and source references. With model writing disabled, the packet uses the structured base in order. Both export formats use the packet’s final order and the existing approval flow pins their hashes.

## Review-packet cover letters (CA-12)

Haiku reads the posting and available letter-field instructions before drafting. The packet records the quoted prompt, letter state and length limits. Prohibited and personally written letters produce no generated attachment. Packet requests can omit an optional letter with `include_cover_letter: false` or select a candidate-authored starting point with `cover_letter_base_id`. With model writing disabled, the packet can still use the grounded base resume and leaves the letter empty.

The cover writer (Haiku by default) writes the letter as paragraphs of individual sentences. It receives the selected resume, requirement map, fit tier, stretch evidence and active qualification facts. Uploaded letters supply tone and rhythm. A preferred sample becomes a target voice, and multiple preferred samples share that role. Without a preference all examples carry equal weight. The upload endpoint accepts `POST /documents?kind=cover_letter&preferred=true`. The versioned `PUT /materials` request also accepts `preferred` and preserves the previous choice when the field is omitted on an edit.

Packet writers and checkers use strict tool schemas and validate the returned values locally. An invalid first resume proposal gets one format retry. A malformed, empty or sub-200-word letter gets at most one fresh draft, subject to employer length limits, under the same provider cap. Letter writers address the posting’s core domain and leading requirements, using cited transferable work when the profile lacks a direct match. Writers, checkers and rubric graders receive the current date.

The host recognizes exact courtesy phrases and batches the remaining sentences for span classification and factual checks. Candidate premises need profile citations, employer premises use automatically attached posting evidence, and a pure expression of interest can cite `none`. The checker separates any factual premise embedded in motivation. An unsupported sentence gets one targeted revision. The packet keeps both attempts and removes wording that still fails. Exports use the surviving sentences in paragraph order, with whole sentences removed if necessary to meet the length ceiling. A missing evidence paragraph or a letter under 180 words requests candidate input. Review shows verdicts, claims and source quotes alongside the text. Present letters have immutable PDF and DOCX artifacts. The approved ATS letter attachment is the reviewed PDF.

These writers run on the packet and live benchmark paths. Standalone structured writing and employer-side parsing have separate paths. The live benchmark uses Haiku writer defaults and measures writing quality with versioned additive rubrics. Live accuracy and model agreement require an operator run. [Rubric evaluation](rubric-evals.md) [Benchmark instructions](live-test.md#claim-checker-benchmark)

## Review-packet feedback (CA-12)

The review card sends owner feedback to `POST /review-packets/{job_id}/feedback`.
The zero-based target indexes the current resume export order or cover sentence list.
The client includes its displayed packet version. The configured writer receives the requested scope,
current wording, requirement map and eligible profile observations. The resume path
preserves each line’s role and allowed additions. The cover adapter keeps the current
sentence and paragraph positions. It uses the stored posting, letter instructions and
preferred voice samples when proposing edits. Each changed sentence receives the same
candidate, employer and motivation checks as the original letter. An over-limit
revision leaves the entire letter at its previous version. A final Haiku check compares explicitly requested factual
claims with the checked rewrites and their evidence, including when the writer silently
softened the request.

A document edit publishes all affected lines together. A refusal keeps the current
version and records the reason and any independently checked alternative. History at
`GET /review-packets/{job_id}/history` includes source and resulting versions,
per-line wording, claims, fact IDs and costs. Shared writer and request-check costs are
split equally among affected lines. `POST /review-packets/{job_id}/revert` takes a
saved version and an optional target to restore just one line in the same base packet.
Restores use the current job and profile input hash. Changed packets get fresh versions,
rendered attachments and a new human approval requirement. Publication and history
share a SQLite transaction that rechecks the head, inputs and submission state.
[Operator evaluation](live-test.md#evaluate-review-packet-feedback)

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
