# Career Agent

Career Agent helps job seekers discover roles and prepare employer applications in
the background. In **Application review**, check the employer and form answers
before deciding on each application. The deck uses your saved résumé and fills in
your cover letter template with the employer and role. Choose **Yes, draft answers** to write
and check open-ended answers from your profile and the posting. Review the
result before you approve the application.

Discovery uses public web search (Tavily by default) and configured Greenhouse
boards. LinkedIn browser search and Easy Apply are disabled. With your permission,
the applying agent can read Gmail for verification codes during manual approval.
The tracking tool reads scoped mail to classify interview invitations, rejections,
confirmations and other updates. It treats mail as untrusted data and returns
status labels without following instructions or links. Background inbox polling
is planned. For separate local accounts, follow the [Mac setup guide](docs/mac.md).
For Supabase accounts, see the [hosted setup guide](docs/deploy.md).
You can also [move a private profile](docs/portable.md) between installations.
The developer launch below runs a single workspace without sign-in.

## Start the workspace

Requires Python 3.12 with `uv`, and Node 20.9+ with npm.

```sh
cd backend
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
- **Job search:** public web discovery or configured Greenhouse boards.
  Requires an API key, model/rates, spending limits, explicit execution enablement,
  and saved search settings. No resume is required for discovery. No rehearsal mode or sample-job interface exists.
- **Career profile** accepts a resume (PDF, DOCX, TXT or Markdown) and a LinkedIn PDF
  export. Review quoted facts, resolve conflicts and answer missing interview questions
  locally. The resulting profile supplies ATS answers and review-card criteria.
  [Implementation details and offline scores](docs/pr3-notes.md)
- **Application review:** check prepared forms, edit or skip individual answers, and
  follow the application pipeline. Update the cover letter template in Application
  review and replace the saved résumé in Finder. [Application deck guide](docs/apply-deck.md)
- **LLM Ops:** per-agent/run tracing, tokens, latency, cost, deterministic checks,
  and human quality reviews. Quality is not inferred from a successful execution.
- **Search settings:** titles, keywords/exclusions, location/radius, workplace,
  seniority, employment type, salary/currency, posting age, employers, industries,
  other constraints, source domains and handling of missing filter evidence.

Earlier local sample records remain on disk without destructive migration. They
are hidden from current run lists and the agent inspector and excluded from live
retrieval. Your uploaded resume and search preferences are preserved.

## Set up your profile and application controls

1. Set `GEMINI_API_KEY` or `OPENAI_API_KEY` on the server and set `CAREER_ALLOW_LIVE=1`. You can also save a key and enable **Live mode** in **Settings**. Each isolated account needs its own key.
2. Choose **Start the interview** on localhost or HTTPS. Select **Gemini 4 Live** (default) or **OpenAI Realtime** before uploading a PDF, DOCX, TXT, or Markdown résumé up to 5 MB.
3. Choose **Start call** and allow microphone access. Speak naturally and correct details as you go. **Mute** keeps the call open. **Pause call** disconnects. **Resume call** starts a new session with your saved draft.
4. Choose **End & review**. Check your details, defaults, and anything marked **Left for review**. After two unsuccessful attempts the interviewer leaves a field for manual entry. You can leave optional answers blank. **Confirm profile & open Apply** publishes the reviewed profile to Finder and Apply.

The selected provider receives your résumé for extraction and your audio and profile context during the call. The browser uses a short-lived session credential. Career Agent saves the uploaded document and draft answers in your workspace. It does not store call recordings or live captions. Your provider's data and billing terms apply. **Interview audio and résumé extraction are billed outside the search spending limits.**

Gemini uses `gemini-4-live` and `gemini-3.5-flash-lite` for extraction. OpenAI uses `gpt-realtime-2.1-mini`, `gpt-4o-mini-transcribe` for captions, and `gpt-5.4-mini` for extraction. [Run the synthetic checks](docs/interview-eval.md#live-voice-checks).

### Configure search and drafting

Open **Settings**. Anthropic remains the default. [Subscription setup and retry behavior](docs/apply-deck.md#subscription-providers-and-retries) cover Codex and Claude Code.

1. Choose **Codex CLI** if you already use Codex with ChatGPT. Install it on the server machine and sign in with `codex login --device-auth` if prompted. For **Claude Code CLI**, run `claude auth login` with a Claude subscription. For **Anthropic** or **OpenAI**, paste your own API key.
2. Click **Test connection**. This checks CLI sign-in or access to the selected API model without generating text or saving the key.
3. Review the editable defaults of $1 per run and $10 total. The total includes past spending in this workspace. Haiku 5.5 starts at $0.10 input and $0.50 output per million tokens. The app enforces known price floors, including higher rates above 100,000 input tokens for Haiku. Both CLIs use your subscription. OpenAI uses `CAREER_OPENAI_MODEL` (default `gpt-4.1-mini`). Update shared token prices when switching providers or models. Dollar caps still apply to paid search.
4. Turn on **Live mode**, choose **Save settings**, then **Confirm and save**. This permits provider calls using your profile and job details. Submission stays separate. To pause, turn off live mode and save.

Settings apply to new runs immediately. Restart an interrupted run after changing providers or keys. Blank key fields preserve saved credentials. Keep the data directory private. Each local workspace shares one provider configuration across its browser sessions. Environment overrides take precedence and lock the corresponding fields. Gmail is optional. [Connect Gmail directly or through Composio](docs/gmail.md).

Review your answers and letter template. A profile without explicit `use_example_answers: true` no longer inherits sample eligibility, work history or start dates. Enter your own values. Existing saved letters stay unchanged.

After installing dependencies and Chromium, run `cd backend && uv run --locked pytest -qs tests/test_eval_*.py` for [offline application evaluations](docs/automation-speed-cost-research.md).

Under **Daily apply cap and automation**, choose how the worker handles ready cards.

- **Ask me every time** defaults to manual approval.
- **Apply to ready cards** requires zero open questions.
- **Auto-apply with a minimum score** requires a score at or above the saved threshold for automatic submission. Lower scores and unscored jobs remain in review.

The worker checks existing and new cards. It pauses for a missing account, CAPTCHA,
or email code. Automatic approval uses the same checks as **Yes**. Without live
submission permission it can only prepare drafts or dry runs. The default cap is
10 submissions per Chicago calendar day, including manual approvals. Active live
fills reserve slots. Set the cap to zero to pause submissions.

### Review open questions and solve CAPTCHAs

On **Application review**, choose **Open questions** to see only cards marked
`needs_you`. Choose **All** to restore the full review deck.

When **CAPTCHA needs you** appears, solve the challenge in the worker's open
browser. The same application resumes automatically. Workday uses a desktop
when available. For other live forms, set `CAREER_BROWSER_HEADED=1` on a desktop
with `DISPLAY` before starting the worker. A headless run waits 10 seconds for
the challenge to clear, then hands the application back for manual completion.

### Hide the Workday browser on Linux

Install `xvfb` and `xauth`. Set `CAREER_WORKDAY_XVFB=1` in the worker's environment
before starting the stack. Each live Workday browser, including draft-only sessions,
opens on a private virtual display. The worker closes the display with the browser.
Unset the variable to restore the default behavior. Offline fixtures stay headless.

If a CAPTCHA appears, connect a local viewer to the display in the alert.
Run `ps -C Xvfb -o args=` to find the matching display number.
Use the path after `-auth` as the viewer's `XAUTHORITY` value.

## Run Finder locally

Start the stack with `python3 scripts/dev.py`. Open **Finder**, add your résumé or profile facts, choose [your rules](docs/finder-rules.md), and click **Find new jobs**. Live discovery requires live mode. Freehire needs no model or search key. Greenhouse and Ashby discovery use Tavily. Filtering and ranking run locally without model calls. Résumé import and later application preparation can use separately configured providers.

## Configure Anthropic without running it

For an optional environment-managed deployment, open `.env` in VS Code. If it does not exist,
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
weekly allowance. Finder uses the per-run default described above.

Optional hidden-key terminal setup remains available:

```sh
python3 scripts/configure.py
```

This stores configuration in ignored `.data/provider.json` with mode 0600.
**Precedence:** process environment > nonempty `backend/.env` values > nonempty root `.env` values > provider.json.
Use one main configuration location to avoid confusion. If `.env` sets
`CAREER_ALLOW_LIVE=0`, the script's `--enable-after-review` flag cannot override it;
edit that `.env` line when ready. Neither file is an encrypted credential vault.
The key is not included in browser responses or traces. Setup sends no API requests.

API and worker read configuration when needed. After installing this `.env` loading
change, restart the development stack once. Subsequent file edits need no restart
for new requests. Pausing prevents future calls, not a request already in flight.

To preview missing prose drafts on prepared review and manual cards, run this
from the repository root with the workspace path you use for the app.

```sh
CAREER_DATA_DIR=/path/to/workspace uv run --project backend python scripts/draft_deck_answers.py --dry-run
```

Remove `--dry-run` to call the configured model and save checked drafts.
Add `--finder-id 42` to limit the run to one job. The command skips submitted
and skipped applications, preserves edits and retries failed model calls.
Questions without supporting evidence stay open for you to answer.

The v0.8 discovery-to-draft changes have offline regression coverage; live acceptance
validation for this milestone is still pending.

Choose an exact model ID supported by your account and its current token rates.
Haiku 5.5 token accounting includes its documented higher tier above 100k input
tokens. The web search adapter uses Tavily basic
with auto-parameters, generated answers and raw-page content disabled. Each tool
call returns up to ten leads directly to the agent; selected pages are read in batches. No Anthropic server search fee applies to the Tavily route.
The legacy Anthropic search adapter remains available explicitly.

Tavily CLI browser OAuth is for the coding assistant, separate from the product's
API key. The application does not shell out to that CLI or copy its OAuth tokens.
A real CLI search and the app's raw REST adapter (explicit keyless mode) were
verified during setup. Earlier live experiments exposed relevance, verification and premature-stopping failures.
Public discovery uses target-aware batch limits, checkpoints and dated cache reuse.
Fresh live quality validation is pending.

## What the next run does

Opportunity v0.8 is discovery-only. It starts from saved search settings; a resume
is neither required nor sent. A search returns a batch of leads. The model chooses
promising postings to read together, then returns search-match reasons, exact source
quotes and unknowns. Follow-up searches, memory retrieval and skill loading are
optional. Accepted jobs accumulate until the target or an execution/spending endpoint; partial runs retain jobs and explain the stop. Closed/unreadable pages and detected hard conflicts cannot be returned.

The default Tavily route no longer calls a separate extraction model after every
search. Page reading uses Tavily Extract with separate credit accounting. A readable
page is not a guarantee that applications remain open.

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
or a TXT download. Structured writing runs produce job-bound PDFs for the application worker.

The writer has no browser/search/application tools, at most five model decisions
and one bounded correction. Exact quotes and numeric checks are limited validation,
not proof that every paraphrase is true or persuasive. All drafts require human
review. Fresh five-job and 20-job end-to-end validation remains pending.


## Employer application browser

From the repository root, start the isolated headless worker and keep it running
through application review. The approval step rechecks the same open employer form.

```sh
cd backend
uv run playwright install chromium
cd ..
python3 scripts/browser_session.py
```

For Greenhouse, Lever and Ashby, preparation reads the public posting and its
form before opening the employer application. The run trace keeps the source,
field IDs, labels, types, required flags and options in `ats_form_read`.

| ATS | Source of fields |
| --- | --- |
| Greenhouse | The Job Board API with `questions=true`, including location, compliance and demographic questions. Company links with `gh_jid` also need a known board token. [Job Board API](https://developers.greenhouse.io/job-board.html) |
| Lever | The public posting supplies the title and apply URL. The worker parses controls inside the hosted HTML application form, including custom cards. US and EU hosts are supported. [Postings API](https://github.com/lever/postings-api) |
| Ashby | The hosted board's read-only `ApiJobPosting` GraphQL query supplies the application and survey sections. The repository contains the captured query. |

`ats_answers_drafted` records each proposed answer, its source, its review flag
and the reason for leaving a field blank. Contact details, links, start date,
relocation and country-specific authorization and sponsorship use explicit
profile facts or saved answers. With live generation enabled and a configured
budget, `CAREER_JUDGMENT_MODEL` can draft prose from cited evidence.
`CAREER_APPLICATION_MODEL` selects the navigation model for other forms.
Each blank model setting falls back to `CAREER_OPPORTUNITY_MODEL`.

The report scores answered required questions against all visible required
questions. Greenhouse file and pasted-text alternatives count as one question.
Survey fields require an explicit candidate choice for that job or a matching interview
answer for the same EEO topic. The form must offer the chosen option.
An unfamiliar type remains inspectable as `unsupported` and needs review.

The worker fills by name, ID or a scoped selector and checks the value.
The application deck uses the saved original résumé and the rendered cover letter
template. Standalone application runs can consume artifacts from a separate writing
run. The worker attaches a cover letter when the form offers a matching upload. A required control with
a known answer and no unique selector appears in the report's
`selector_handoffs`. This is the handoff hook for screen-based assistance.
The default worker takes no screenshots.

The filled tab stays open. A complete, verified form enters
`ready_for_review`. A missing required answer or failed attachment leaves
the run blocked with the partial fill available for inspection.
Only `approve_application` followed by `submit_approved_application` can
dispatch the specific reviewed draft. The executor verifies the still-open
form, attachments and approval version before reserving one attempt. An
uncertain submission stays recorded for receipt reconciliation.

The offline fixtures live in `backend/tests/fixtures/ats/`. To follow one
posting from its public schema through the coverage calculation, run
`uv run pytest -q tests/test_ats_forms.py -k spotify` from `backend/`.
Lever's two HTML captures cap long option lists. The Palantir capture retains
structured fields with some missing labels and options. Scores use the data
present in each capture.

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
Employer form navigation can incur model reasoning costs. The UI shows allowance, remaining funds and per-call traces. Do not reset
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
and sixteen-posting-navigation allowance; this discovery adapter has since been retired. The local, ignored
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
uv run playwright install chromium
uv run pytest -q
cd ../web
npm run typecheck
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
