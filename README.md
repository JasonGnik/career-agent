# Career Agent

A local agent-management workspace for a personal job-search side project.
Opportunity, Company Research, Recruiter Research and Application Writing have local
implementations. Coordinator and Interview Coach remain design-only catalog entries.
The current milestone connects discovery to reviewable application drafts, with
editable reusable materials and optional research. It does not apply or send messages.

See [discovery to reviewable application drafts](docs/next-milestone.md) for actual
behavior, remaining acceptance gates and the authorized $3 additional testing budget.
Offline implementation checks are in progress; fresh live five-job and 20-job
end-to-end acceptance runs are pending.

## Start the workspace

Requires Python 3.12 with `uv`, and Node 20.9+ with npm.

```sh
cd /Users/jasonking/Projects/career-agent/backend
uv sync
cd ../web
npm ci
cd ..
python3 scripts/dev.py
```

Open <http://127.0.0.1:3000>. This starts Next.js, FastAPI on port 8000,
and an independent queue worker, bound locally. Ctrl-C stops the owned processes.

- **Agents:** select a specialist; inspect its interactive harness diagram,
  scoped semantic/procedural/episodic memory, instructions, tools and configuration.
- **Job search:** dedicated LinkedIn browser, public web discovery or configured Greenhouse boards.
  Requires an API key, model/rates, spending limits, explicit execution enablement,
  and saved search settings. No resume is required for discovery. No rehearsal mode or sample-job interface exists.
- **Materials:** upload a text-based PDF or UTF-8 TXT (5 MB / 15 PDF pages maximum),
  edit reusable resume variants and a cover-letter base, and save immutable versions.
- **Preparation:** discover a batch and prepare per-job drafts. Company and recruiter
  research are optional and off by default; cover letters default on. Review base
  versus tailored text, reasons, source quotes and unknowns; edit locally or download TXT.
- **LLM Ops:** per-agent/run tracing, tokens, latency, cost, deterministic checks,
  and human quality reviews. Quality is not inferred from a successful execution.
- **Search settings:** titles, keywords/exclusions, location/radius, workplace,
  seniority, employment type, salary/currency, posting age, employers, industries,
  other constraints, source domains and handling of missing filter evidence.

Earlier local sample records remain on disk without destructive migration. They
are hidden from current run lists and the agent inspector and excluded from live
retrieval. Your uploaded resume and search preferences are preserved.

## Configure Anthropic without running it

Open `/Users/jasonking/Projects/career-agent/.env` in VS Code. If it does not exist,
copy `.env.example` to `.env` in the repository root. Put the key on the line
`ANTHROPIC_API_KEY=your-actual-key` and add `TAVILY_API_KEY=your-tavily-key`.
`CAREER_SEARCH_PROVIDER=tavily` is the default; `anthropic` selects the legacy adapter. Quotes are optional; do not include `export`.
The root file is read by the Python backend only, not exported into the frontend.
Never use a `NEXT_PUBLIC_` variable for a key. `.env` is ignored by Git.

Set an exact model ID and its input/output prices in USD per million tokens, plus
positive per-run and total dollar caps, before enabling execution. Blank fields are
not configured unless the optional setup-script file supplies a value.
Leave `CAREER_ALLOW_LIVE=0` while discussing the run. Once the model, behavior and
spending limits are agreed, changing it to `1` permits UI-triggered runs; it does
not start a search by itself. Total cap covers recorded installation spend, not a
weekly allowance. No default model or spending allowance is assumed.

Optional hidden-key terminal setup remains available:

```sh
cd /Users/jasonking/Projects/career-agent
python3 scripts/configure.py
```

This stores configuration in ignored `.data/provider.json` with mode 0600.
**Precedence:** process environment > nonempty root `.env` values > provider.json.
Use one main configuration location to avoid confusion. If `.env` sets
`CAREER_ALLOW_LIVE=0`, the script's `--enable-after-review` flag cannot override it;
edit that `.env` line when ready. Neither file is an encrypted credential vault.
The key is not included in browser responses or traces. Setup sends no API requests.

API and worker read configuration when needed. After installing this `.env` loading
change, restart the development stack once. Subsequent file edits need no restart
for new requests. Pausing prevents future calls, not a request already in flight.
The v0.8 discovery-to-draft changes have offline regression coverage; live acceptance
validation for this milestone is still pending.

Choose an exact model ID supported by your account and its current token rates.
Haiku 5.5 token accounting includes its documented higher tier above 100k input
tokens. There is no assumed spending allowance. Default search uses Tavily basic
with auto-parameters, generated answers and raw-page content disabled. Each tool
call returns up to ten leads directly to the agent; selected pages are read in batches. No Anthropic server search fee applies to the Tavily route.
The legacy Anthropic search adapter remains available explicitly.

Tavily CLI browser OAuth is for the coding assistant, separate from the product's
API key. The application does not shell out to that CLI or copy its OAuth tokens.
A real CLI search and the app's raw REST adapter (explicit keyless mode) were
verified during setup. Earlier live experiments exposed relevance, verification and premature-stopping failures.
The current discovery path adds target-aware batch limits, checkpoints, panel/cursor
browsing and dated cache reuse. Fresh live quality validation is pending.

## What the next run does

Opportunity v0.8 is discovery-only. It starts from saved search settings; a resume
is neither required nor sent. A search returns a batch of leads. The model chooses
promising postings to read together, then returns search-match reasons, exact source
quotes and unknowns. Follow-up searches, memory retrieval and skill loading are
optional. Accepted jobs accumulate until the target or an execution/spending endpoint; partial runs retain jobs and explain the stop. Closed/unreadable pages and detected hard conflicts cannot be returned.

The default Tavily route no longer calls a separate extraction model after every
search. Page reading uses Tavily Extract with separate credit accounting. A readable
page is not a guarantee that applications remain open. The dedicated browser route reads visible job cards and posting descriptions through Playwright.

See [the current code tour](docs/harness-walkthrough.md) for files, tools, memory,
limits and evaluation details. Historical assessment runs remain inspectable.

### Discovery to drafts

**Preparation** creates a saved campaign for 5, 10 or 20 jobs. It freezes search
preferences and the current material versions, runs discovery, then schedules
selected research and Application Writing per accepted job. An honest partial
search can still prepare the jobs it found. The controller is deterministic queue
code; there is no extra coordinator-model call for routing.

Company/recruiter research are off by default. If company research is selected,
writing waits for its evidence. Recruiter research is optional supporting context
for later outreach; it does not send anything. Each stage has its own trace, saved
status and usage cost. Resume preserves completed work and blocks uncertain charges.

Application Writing uses the selected job evidence, resume and optional cover-letter
base. It may make small edits or preserve an already suitable resume; it never
updates a base in place. The UI displays the source version, edits, exact supporting
quotes, unknowns and text differences. Local edits can become a new reusable material
or a TXT download. PDF/DOCX export and form filling are not implemented.

The writer has no browser/search/application tools, at most five model decisions
and one bounded correction. Exact quotes and numeric checks are limited validation,
not proof that every paraphrase is true or persuasive. All drafts require human
review. Fresh five-job and 20-job end-to-end validation remains pending.


## Dedicated LinkedIn browser

```sh
cd /Users/jasonking/Projects/career-agent/backend
uv run playwright install chromium
cd ..
python3 scripts/browser_session.py --login  # one-time visible sign-in
# After login, stop the launcher (Ctrl-C), then run without a window:
python3 scripts/browser_session.py
```

Playwright currently supplies **Google Chrome for Testing** for its Chromium package.
This is a separate application from everyday Chrome, with a project-only profile at
`.data/browser/profile`. Sign into LinkedIn yourself in that window; no password or
cookies are copied from normal Chrome. The default launcher is headless and has no desktop window; use --login only when interactive sign-in is needed. Keep the background launcher running.
The local worker connects only to `127.0.0.1:9223` after checking the profile and PID.
Choose **LinkedIn · dedicated browser** in Job search.

One global browser lock controls all agent access. Browser limits are recorded in
a persistent allowance ledger, with at least five seconds between actions. The
previous milestone used four search navigations and sixteen posting reads; current
limits are shown in the app and changed only through audited operator authorization.
Panel selections and next-page loads count as actions. Attempts and caches persist
across restarts. Login prompts,
challenges, access warnings and ambiguous browser errors stop further navigation;
the worker does not bypass challenges or reset its allowance. These controls do
not guarantee a site will permit automation or that an account cannot be flagged.

## Company and recruiter research

Select a returned job and choose **Research company and recruiters**. The queue
runs company research first, then gives its cited report to recruiter research as
untrusted context. Recruiter research re-reads supporting evidence through shared
source caches. A recruiter-only request can reuse a matching company report.
Repeated clicks reuse matching active work or a matching completed report within
its seven-day reuse window. Viewing a saved report is free; the explicit developer
rerun can use API credit and can still reuse source caches. Reports expose their
observation times. Research is optional in a discovery-to-draft campaign.

Each specialist has separate system instructions, baseline skill, scoped memory,
trace and evaluation. Each permits at most six model decisions, two public source
searches and two page-read batches. Tools cannot apply, message or guess emails.
Contacts require inspected source quotes for identity, role and affiliation;
public evidence does not prove they own this vacancy. No supported contact is an
honest outcome, not an invented recruiter. Exact quotes establish provenance,
not full semantic truth; human quality review is still needed.

Research tools return bounded evidence excerpts with stable IDs. The model selects
those IDs and the harness inserts the original source wording into citations;
it does not need to retype or reconstruct a quote. Invalid items cannot erase
valid findings or contacts, and only one correction attempt is allowed.

The current milestone has **$3 additional testing credit** across all agents and
retries, not per run. Operator authorization preserves the historical ledger and
does not add the prior unused $1 allowance. Atomic reservations guard the total;
uncertain charges remain held and unexpected accounting pauses further calls.
Reported spend is usage-based, not an invoice.
Browser navigation has no search-provider fee; the model reasoning still costs
money. The UI shows allowance, remaining funds and per-call traces. Do not reset
the ledger or change data directories to bypass the allowance.

### Previous $1 milestone validation · 2026-11-09

These historical results predate the discovery-to-draft changes; they are not a
live acceptance result for the current milestone.

253 backend tests and the frontend production build passed. The final discovery
check used two model calls and only cached posting evidence, returning two of
three requested jobs with an explicit browser-limit outcome. Ten leads remained
pending: two inspected judgments and eight uninspected postings. Company research
produced five supported findings; recruiter research produced a source-supported
contact and identified a named job poster. Independent review notes are in LLM Ops.

Total live-testing usage was **$0.1634152 of $1**, with no unsettled charges.
The final discovery check cost $0.0036963. These are usage-based estimates, not
invoices. No applications or messages were sent. The milestone used its four-search
and sixteen-posting-navigation allowance; subsequent runs can reuse cached evidence,
but do not receive a fresh navigation allowance automatically. The local, ignored
`.data/milestone-review.json` preserves run IDs, results, costs and limitations.

## Cost and LLM Ops

Before generation, token counting and an atomic reservation check run/installation
budgets. Tavily calls reserve one basic credit at a $0.008 PAYG equivalent, even when
free credits apply; `search_usage` records credits separately from model tokens.
Legacy Anthropic web calls reserve a content-token buffer plus $0.01/search. Returned token/search usage settles the estimate. SDK
retries are disabled. Uncertain calls retain reservations. An over-reservation
actual charge stops subsequent calls. This is an estimate-based guard, not an
invoice guarantee: server search adds tokens unknown before execution.

Per-call events include stage, model, tokens, search count, estimated cost and
latency. Runs preserve inputs, returned jobs, outcomes and deterministic validation
reports. Human relevance/grounding ratings use a versioned rubric and appear in the
trace. LLM-as-judge, automatic diagnosis, regression datasets and release automation
are planned, not silently simulated.

## Memory and recovery

`.data/application.db` holds application state, material revisions, campaigns,
queue, traces, cost ledger and semantic/procedural records. `.data/episodic.db` is a separate database for events.
Candidate knowledge is shared; specialist facts/procedures and episodes carry an
agent scope. Models select useful memory with source excerpts, without manual fact
entry or confirmation. Baseline skills remain versioned code. Learned memory is
advisory and cannot grant tool permissions. Contradiction resolution/pruning remain
future work. Historical input snapshots retain old data after corrections.

The single worker holds a process lock. API/browser closure does not stop it;
worker restart marks in-flight work interrupted and does not replay uncertain paid
actions. The HTTP identity is fixed to one local candidate. This is **not suitable
for public hosting**; authentication, retention and deletion workflows remain open.

## Verify

```sh
cd backend
uv run pytest -q
cd ../web
npm run build
```

Tests use explicit fake providers and fixture sources under `backend/tests/`; there
is no fake runtime provider. Offline checks do not establish live model quality.
Start reading `backend/src/career_agent/harness.py`, `discovery.py`, `providers.py`,
`tavily_search.py`, `registry.py`, and `web/app/diagrams.tsx`. See `docs/roadmap.md` for next experiments.
No license has been selected, no remote created, and nothing has been published.

## Learn the harness

Read [the guided code tour](docs/harness-walkthrough.md) for the file map, request-to-result flow, memory behavior, cost limits, LLM Ops and search/browser tradeoffs. In the app, click any box in **Agents → Opportunity → Harness** to inspect its implementation and copy a VS Code file path.

### Interface theme

The main Next app uses Astryx 0.7.11 with **Butter in light mode**. Theme setup is
in `web/app/providers.tsx`, typography and imports in `web/app/layout.tsx`, and
visual overrides in `web/app/butter.css`. `globals.css` retains the layout in a
lower CSS layer so it does not override Astryx component styling. Outfit, Sarina
(brand detail only), and JetBrains Mono are bundled locally through Fontsource.
Buttons, status badges, agent view toggles, search text fields, filter checkboxes
and harness contract cards use Astryx. Native form validation and disabled run
conditions are preserved. The separate `design-preview/` app is an earlier visual
study; use port 3000 for the working app.

LLM Ops records correlated model/tool calls, visible responses, search evidence,
errors, token usage and per-call cost estimates. Select a run to filter its trace
or export JSON. Reserved/uncertain charges remain separate from recorded costs.
See `docs/harness-walkthrough.md` → “Inspecting a run” for the files and limitations.
