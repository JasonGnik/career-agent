# Current decisions

## Local accounts and portable profiles

Run on the user's computer. One login server routes each signed-in account to its own API and worker over private Unix sockets. The account owns both SQLite stores, documents, browser profile and provider configuration. The existing candidate scope alone cannot separate filesystem data or process-wide settings. A second person can register locally or run another installation on their Mac.

The incremental hosting bill is $0 per month. Each active workspace costs local RAM and CPU. The Mac must be awake for background work. Model and search usage cost extra in either design. One offline archive moves an account without moving its login or live sessions.

[Vercel Hobby](https://vercel.com/pricing) and [Supabase Free](https://supabase.com/pricing) start at $0, but free Supabase projects pause after a week of inactivity. [Render compute](https://render.com/articles/set-up-self-hosted-github-actions-runners-on-render) starts at $7 per month for 512 MB. Budget $25 for a 2 GB worker before storage or traffic. That is a sizing estimate, not a capacity test. With Vercel Pro at $20 and Supabase Pro at $25, that example totals $70 per month before overages.

Remote access would also require tenant authorization on every row and file, a durable task queue, isolated browser storage, secret management and an interactive handoff for logins and challenges. A remote browser starts without the person's local sessions and can face a different network challenge. Revisit hosting when shared remote access or unattended runs justify those costs. This release has no hosted component.

## Earlier workspace decisions

Current policy uses public web discovery and Greenhouse boards. The browser is reserved for employer forms. Historical LinkedIn browser experiments below are retired.

- Personal project under `/Users/jasonking/Projects/career-agent`.
- Agent management is the primary workspace: per-agent harness, tools, memory, model and ops.
- Opportunity, Company Research and Recruiter Research are implemented; live validation is in progress.
- Remove rehearsal/sample workflows from the app; use test doubles only in automated tests.
- Anthropic API key required for runtime execution. Setup is local and execution stays paused
  until the run contract, model/rates and spending limits have been reviewed.
- Public web search defaults to Tavily with a separate API key; Anthropic server search is
  an explicit legacy alternative. Greenhouse remains optional.
  A dedicated Chromium-based browser is implemented with a single controlled worker.
- Rich search filters guide discovery and produce visible per-filter checks; missing facts
  remain unknown. No invented metadata to make filters appear supported.
- Model-selected memory, separate episodic SQLite database, specialist namespaces.
- No manual fact-confirmation UX, saved-job workflow, consumer pricing or deployment yet.
- The user has uploaded a resume. Preserve it and never put private runtime data in Git.
- The first shared $1 experiment used $0.1634152. User subsequently authorized $3 additional
  testing credit for the next milestone; no applications or outreach. See next-milestone.md.
- Every eventual pursued application should get company/recruiter research before writing/applying.

Open decisions: model comparisons, quality datasets,
application support matrix, managed hosting/auth/storage, license and eventual pricing.

## 2026-11-09 — Next milestone planned

User approved $3 additional API testing credit. The implementation goal is reliable
batch discovery and reusable company/recruiter research, with separate specialist and
whole-flow evaluation. Target five jobs first, then exercise twenty; no application
writer, form filling or interview coach yet. A controller handles known queue/state
transitions in code. A future conversational coordinator may reason about goals and
exceptions. Keep Haiku for now.

The audit found a target 10 ceiling, missing LinkedIn panel selection/pagination,
stale caches, misleading cache timestamps, output errors becoming rejections, paid
Refresh behavior, limited report reuse and missing batch resume. The detailed plan
and acceptance gates are in [next-milestone.md](next-milestone.md).
Planning did not spend API credit, reset allowances or perform LinkedIn browsing.

## Earlier browser access and comparison plan (superseded by controlled milestone below)

- No claim that a real browser or low request volume prevents automated-access flags.
  LinkedIn explicitly prohibits automated website activity; exclude logged-in LinkedIn
  from the first experiment and use employer sources/public search evidence instead.
- Before enabling a browser source, review its access rules. Prefer documented APIs.
  Add per-domain request budgets, bounded concurrency, cache/deduplication, and a stop
  on access-denied responses, rate limits, CAPTCHA, or account warnings. Do not retry
  through a challenge or use another session to continue a blocked run.
- First compare a fixed set of three queries for AI implementation roles in Chicago
  with remote preference. Hold the model, criteria, result limit, and time window fixed.
  Measure unique relevant postings, live availability, duplicates, missing fields,
  total model-plus-search cost, latency, and blocks/manual interventions. Manually check
  the resulting links. A small smoke test cannot establish broad coverage or safety.
- Tavily can be tested now after runtime configuration. An automated browser comparison
  requires a browser adapter first; a manual Chrome baseline is possible immediately.
- Astryx Butter light is now the selected theme in the main app. The existing
  navigation and layout remain; Outfit, a small Sarina brand detail, semantic theme
  tokens and Astryx controls provide the visual treatment. Fonts are served locally.
  The earlier three-direction preview is retained separately as a design study.

Sources: [LinkedIn automated activity](https://www.linkedin.com/help/linkedin/answer/a1340567),
[Astryx](https://github.com/meta/astryx), and
[Aside engineering article](https://aside.com/blog/how-we-built-the-sota-browser-agent-that-outperforms-fable).

## Agreed testing sequence

First validate Opportunity on a small real search (initial target: three assessed
jobs), then manually review relevance, evidence, availability and cost. Repeat a
few focused tests as needed. Design and test Company Research and Recruiter
Research individually before connecting them. Define each specialist's inputs,
outputs, memory, permitted tools, stopping conditions and retries; then implement
the graph handoffs and bounded loops and test the combined workflow. No specialist
or workflow engine was added as part of the Butter UI change.

## 2026-11-09 — Discovery-only v0.5

One search returns a batch; do not schedule one query per requested result or
require a pass through every alternative title. Initial context excludes resumes
and biography. Skills and relevant memory load on demand. Tavily leads no longer
require a nested extraction-model call. Read selected postings in a batch before
submission, validate exact quotes and source seniority, and explicitly distinguish
readable pages from certified availability. Keep existing run history unchanged.

The browser adapter remains future work. This update improves the shared evidence
contract without claiming that indexed web search is the best discovery source.
User-facing typography keeps display accents for branding/search/resume, with
ordinary headings for agents and operational screens. No live run is started by
this implementation change.

## 2026-11-09 — Target-driven discovery (v0.6)

The v0.5 live run returned zero before using its remaining search/read capacity;
two additional model turns only repaired an overlong summary. Treat `max_results`
as the desired count as well as the output ceiling. Checkpoint accepted jobs,
continue short/empty submissions while capacity remains, and expose target progress
and explicit stop reasons. Existing ceilings (8 decisions, 3 searches, 3 read batches,
configured spending limits) remain unchanged. Completed means target reached;
partial means a limit stopped the run, including zero results. Provider execution
failures remain failed and preserve accepted results. Optional prose is clipped
rather than retried. Missing evidence follows the configured unknown policy;
entry/associate is not a zero-experience rule. No paid v0.6 run was initiated here.

## 2026-11-09 — Controlled discovery and research milestone

User authorized autonomous implementation and small live tests with a shared $1
allowance, one LinkedIn browser worker, and no applications/messages. The browser
uses Playwright’s installed Chrome for Testing and its own project profile; the
user signs in manually. Four search / sixteen read attempts persist across this
milestone, including failed attempts. No challenge bypass or stealth guarantee.

Company and recruiter specialists use their own harnesses and source-linked memory.
An explicit job selection queues company → recruiter; independent recruiter runs
may reuse matching company evidence. Cache and budget are shared; traces and
reports remain agent-specific. User-visible reports distinguish evidence of
affiliation from confirmed ownership of a vacancy.

The user signed into the dedicated browser and controlled live tests followed.
LinkedIn’s current result cards use observed component IDs rather than posting
links; the adapter now supports that layout and records URL provenance. A loaded
search was reparsed without another navigation. Posting metadata is captured from
one stable snapshot. Unknowns and deferred work remain separate from exclusions.
Company/recruiter research uses source-bound excerpt IDs, per-item checkpoints and
one correction attempt. Independent engineering reviews remain visible alongside
traces; passing schemas or exact-quote checks alone does not establish quality.
