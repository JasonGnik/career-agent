# Opportunity discovery harness — historical v0.6 walkthrough

For the current multi-agent implementation and a complete reading map, start with
[the November 9 harness review](harness-review-2026-11-09.md) and
[the milestone results](next-milestone.md). This older walkthrough describes the
web-search baseline. Current discovery also supports the dedicated LinkedIn browser,
target-scaled limits, and an optional discovery-to-draft campaign. Its eight-turn
limit below is a base ceiling, not the current limit for every target size.

Open `/Users/jasonking/Projects/career-agent` in VS Code. The interactive map lives
under Agents → Opportunity → Harness. This document describes the implementation,
not a proposed multi-agent workflow. Previous v0.4 runs retain their own trace and
resume-assessment results; new runs use discovery-only results.

## Follow one run

1. The frontend posts settings-based work to `/runs`. No resume is required.
2. `Store.enqueue` saves an immutable snapshot of search settings, not biography.
3. The local worker calls `harness.execute`. Initial model context is the goal,
   settings, date and target count plus short system instructions and tool schemas.
4. The model can request a search yielding a batch of up to ten leads. It does not
   need one search per job or one per alternative title. Follow-up queries are optional.
5. Default `search_jobs` calls Tavily once and returns observed source excerpts and IDs.
   There is no nested extraction-model call in this route.
6. The model chooses promising source IDs and calls `read_postings` in a batch.
   Tavily Extract fetches the pages. Main-posting content excludes LinkedIn's
   Similar jobs and People also viewed sections. Failed reads remain unreadable;
   explicit closure signals mark pages closed. Repeated reads reuse run-local data.
7. `submit_jobs` supplies source-linked jobs, short search-match reasons, exact
   supporting quotes and unknowns. Code rejects unreadable/closed sources,
   unobserved URLs, duplicates, missing quotes and detected constraint conflicts.
8. Accepted jobs accumulate across submissions and are checkpointed immediately.
   A short or empty submission continues while capacity remains. The model sees
   accepted IDs, remaining target, and remaining search/read/decision capacity.
9. Reaching the target completes the run. A search, page-read, decision or spending
   endpoint returns `partial`, with `stop_reason` and the accepted jobs preserved.
   An execution error is `failed`, also preserving accepted jobs. A short code-generated
   summary explains the outcome; optional model prose cannot trigger length-repair turns.
10. Source checks, outcome and dated episode are persisted. No company
   research, recruiters, applications, writing or outreach are triggered.

One search can yield the whole requested batch. A common path is search → read →
submit (three model decisions); that is not a mandatory itinerary. Memory and skill
calls add turns only if chosen. Search results and reads remain model-visible data,
never permission-changing instructions.

## File map

| Path from project root | Responsibility |
| --- | --- |
| `backend/src/career_agent/harness.py` | Context, tools, optional retrieval, dispatch, validation, stopping |
| `agents/opportunity/system.md` | Short goal and boundaries; read on each run |
| `agents/opportunity/skills/discovery/SKILL.md` | Optional procedural skill loaded by `load_skill` |
| `agents/opportunity/skills/discovery/web-search.md` | Optional indexed-search reference |
| `backend/src/career_agent/tavily_search.py` | Search leads, batch page reading, separate credit accounting |
| `backend/src/career_agent/postings.py` | Main-posting isolation, read/closure checks, seniority evidence |
| `backend/src/career_agent/filters.py` | Structured filter checks and unknowns |
| `backend/src/career_agent/providers.py` | Anthropic calls, tokens, rate-based cost and spend gates |
| `backend/src/career_agent/models.py` | Discovery submission and settings schemas |
| `backend/src/career_agent/store.py` | Settings snapshot, queue, records, scoped memories and ledger |
| `backend/src/career_agent/api.py` | Local HTTP routes and trace export |
| `backend/src/career_agent/worker.py` | Single local queue consumer |
| `backend/src/career_agent/registry.py` | Implemented/planned agents and inspector contracts |
| `web/app/page.tsx` | Search, discovery results, historical assessments and memory inspector |
| `web/app/diagrams.tsx` | Harness/LLM Ops diagrams and current trace-stage highlighting |
| `web/app/ops.tsx` | Cost breakdown and expandable trace timeline |
| `backend/tests/test_discovery.py` | Live-failure regressions with fake providers/pages |

## Memory and skills

Initial retrieval is skipped. `retrieve_memory` uses keyword overlap to retrieve
relevant preferences, Opportunity knowledge, learned procedures and episode summaries.
Candidate experience and resume text are excluded from discovery. There are no
embeddings, vector database or graph retrieval operations yet.

Only a short skill description is advertised initially. `load_skill` selects the
versioned discovery skill or its web-search reference. `search-skill.md` is now a
legacy pointer, not prompt content. Model-selected procedural lessons stay in scoped
records; they do not autonomously overwrite the versioned skill files.

`retain_memory` may distill useful information from retrieved episodes or inspected
postings. Exact source excerpts are required; provenance does not prove the model's
interpretation. Discovery cannot write biography. No dreaming, periodic consolidation
or separate memory model runs. Episodic memory remains physically separate:
`.data/episodic.db`; semantic/procedural records and traces are in `.data/application.db`.

## Limits and failure handling

Eight model turns, three searches, three page-read batches and five memory writes
are ceilings, never required steps. Identical queries and reads are cached in the
run. Default discovery responses allow up to 4,000 output tokens. A truncated
response does not execute any tools; one concise-output recovery is permitted.
Budget/accounting stops are terminal. Provider requests are not automatically retried.
The count still uses the `max_results` API field for compatibility, but is now a target
as well as an output ceiling. A search/read ceiling prevents further calls of that type;
the agent can still inspect cached leads or submit results within the decision budget.
A below-target submission or plain-text completion at a reached ceiling ends as partial.
Only reaching the target is a successful completion. Validation errors consume the
remaining decision budget without accepting invalid jobs.

Unknown evidence follows the saved `unknown_policy`: `include_flagged` permits
missing salary/dates with visible uncertainty. Entry/associate does not impose a
zero-years rule, and no time-zone restriction is inferred from the candidate's city.
Existing explicit salary, seniority and workplace requirements are not relaxed.

The live caps still come from the ignored project `.env`. Search and extraction
credits are reserved before calls and settled afterward. Unknown-charge failures
keep their reservation. The UI highlights the usage-based run cost, duration,
token use and source/model requests; uncertain charges are explained when present.

## Evaluation and honest limitations

Automatic checks cover source IDs, readable pages, exact quotes, duplicates,
result limits and detected constraints. Senior source titles/labels cannot be
laundered into an unknown structured field. Human relevance review remains necessary.
An exact quote validates provenance, not all generated claims or match quality.

`page_checked` means content was fetched and no explicit closure was detected. It
**does not certify that applications remain open**. Missing salary, hiring geography,
posting date and other evidence remain unknown. Source metadata may be incomplete
or wrong. The page reader can fail on LinkedIn login/access challenges.

The UI now offers the dedicated LinkedIn browser alongside Tavily discovery plus
Tavily Extract. `browser_source.py` implements the same search/page evidence
contract with a single lock, four-search/sixteen-read milestone limits, persistent
caches and terminal stops on challenges. `scripts/browser_session.py` launches
Playwright’s Chromium-based Chrome for Testing with an isolated profile, headlessly by default. Use `--login` only for a visible manual sign-in session, then restart without that flag for background work. Connection readiness does not certify authentication.
Greenhouse is available for configured employers; the explicit legacy Anthropic
search adapter still exists and web page inspection requires a Tavily key.

The next comparison should measure relevant, usable jobs per run, exclusions,
unknowns, latency and cost per useful job using the same criteria. Offline regressions
verify implementation, not real-world search quality. The first v0.5 live run exposed
premature empty completion, overly strict model interpretation, and summary-length
repair turns. The controlled browser milestone subsequently exposed a new LinkedIn card layout
and unsupported model exclusions. v0.7 recognizes observed card IDs, preserves
partial results, and validates hard-filter exclusions against inspected evidence
and saved preferences. Unsupported or uninspected decisions remain deferred.
Cached readable pages remain available when the navigation allowance is exhausted.

## New specialist workflow and files

- `backend/src/career_agent/research.py`: the separate company/recruiter loops,
  citation validation, scoped retrieval and source-backed memory writes.
- `research_models.py`: report, contact, citation and tool argument schemas.
- `research_sources.py`: metered public search and extraction, shared caches.
- `workflow_models.py` and `api.py`: explicit selected-job research requests.
- `store.py`: immutable queue snapshots, company → recruiter dependency, shared
  experiment allowance; `worker.py` executes one queued task at a time.
- `agents/company/system.md`, `agents/company/skills/SKILL.md` and corresponding
  `agents/recruiter/` files: specialist instructions and procedural guidance.
- `web/app/research.tsx`: reports, citations, uncertainty, queue controls and allowance.

Discovery never silently queues research for every lead. Selecting a discovered
job queues company research followed by recruiter research. The recruiter receives
company findings as untrusted context and must inspect cited evidence itself.
All three agents share the current $1 experiment ledger; historical charges before
its saved baseline do not consume the new allowance. No application or messaging
tool is exposed. Controlled live tests have now exercised both specialists.
Company findings and recruiter affiliation evidence were independently reviewed;
these engineering reviews are saved in the trace and shown separately from runtime
validation in LLM Ops. Evidence IDs let the model select exact source excerpts
without reconstructing quoted text. The full source remains in the local trace.
