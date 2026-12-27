# Career Agent

Career Agent helps job seekers discover roles and prepare employer applications in
the background. In **Application review**, check the employer and form answers
before deciding on each application. The deck uses your saved résumé and the cover
letter choice you save in **Settings**. Choose **Yes, draft answers** to write
and check open-ended answers from your profile and the posting. Review the
result before you approve the application.

Finder searches Freehire and reads public employer boards without a search key.
LinkedIn browser search and automated Easy Apply are disabled. You can
[attach a PDF on an open Easy Apply form](linkedin-upload/README.md)
with the optional Chrome extension. With your permission,
the applying agent can read Gmail for verification codes during manual approval.
The tracking tool reads scoped mail to classify interview invitations, rejections,
confirmations and other updates. It treats mail as untrusted data and returns
status labels without following instructions or links. Tracker checks connected
inboxes for recent application receipts. For separate local accounts, follow the [Mac setup guide](docs/mac.md).
For Supabase accounts, see the [hosted setup guide](docs/deploy.md).
You can also [move a private profile](docs/portable.md) between installations.
The developer launch below opens one workspace with a one-time passphrase.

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

Choose a new passphrase at the terminal prompt. Open <http://127.0.0.1:3000> and enter it once.
The passphrase expires after five attempts or ten minutes. The browser uses a session cookie. Restart the stack to authorize a different browser.
Next.js, FastAPI on port 8000, and the queue worker run locally. Ctrl-C stops all three.

For automation, supply a fresh random 32-byte hex value in `CAREER_LOCAL_KEY` to the launcher
and pass it to local requests in the `x-career-desktop` header. Keep it out of URLs, logs,
files, shell history, and requests to other origins. A standalone API without a key denies access.

- **Agents:** select a specialist; inspect its interactive harness diagram,
  scoped semantic/procedural/episodic memory, instructions, tools and configuration.
- **Finder** searches Freehire by default. Choose **Startup ATS boards** to
  include known Greenhouse, Ashby, and Lever employers. Both sources are keyless.
- **Opportunity** uses a configured model to review job leads. Anthropic server
  search can find additional leads beyond the known boards.
- **Career profile** accepts a resume (PDF, DOCX, TXT or Markdown) and a LinkedIn PDF
  export. Review quoted facts, resolve conflicts and answer missing interview questions
  locally. The resulting profile supplies ATS answers and review-card criteria.
  [Implementation details and offline scores](docs/pr3-notes.md)
- **Application review:** check prepared forms, edit or skip individual answers, and
  follow the application pipeline. Choose how to handle cover letters in **Settings**
  or the interview. Replace the saved résumé in Finder. [Application deck guide](docs/apply-deck.md)
- **LLM Ops:** per-agent/run tracing, tokens, latency, cost, deterministic checks,
  and human quality reviews. Quality is not inferred from a successful execution.
- **Search settings:** titles, keywords/exclusions, location/radius, workplace,
  seniority, employment type, salary/currency, posting age, employers, industries,
  other constraints, source domains and handling of missing filter evidence.

Earlier local sample records remain on disk without destructive migration. They
are hidden from current run lists and the agent inspector and excluded from live
retrieval. Your uploaded resume and search preferences are preserved.

## Set up your profile and application controls

1. Choose **Start the interview**. Paste your résumé or upload a PDF, DOCX, TXT or Markdown file up to 5 MB. **Skip to manual** opens the editable profile without using a model.
2. Type one answer at a time or use your own dictation tool. At the end of each round the configured model reads your résumé and answers together. It proposes search titles, related roles and application details. Follow-up questions cover missing or conflicting details. Voluntary disclosures are optional.
3. Check the proposed answers and remove any unwanted titles before choosing **Confirm profile & open Apply**. The minimum pay filter stays separate from the salary you authorize applications to quote. You can change letter preferences in Settings.

Your document and draft answers stay in your workspace between visits. Model requests count toward the configured spending limits. The interview shows usage-based cost. See the [synthetic interview evaluation](docs/interview-eval.md).


### Configure search and drafting

Open **Settings**. Anthropic remains the default. [Subscription setup and retry behavior](docs/apply-deck.md#subscription-providers-and-retries) cover Codex and Claude Code.

1. Choose your AI service. For **Anthropic**, **OpenAI** or **Gemini**, follow the dashboard link, create and copy the code it gives you, and paste it into Career Agent. For **Anthropic** on a local install, the [official Anthropic CLI](https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart) also enables **Sign in to Claude Console** without copying a code. For **Codex CLI**, install the official CLI on this machine. Career Agent can open ChatGPT sign-in in your browser. For **Claude Code CLI**, install and sign in through the official CLI.
2. Choose **Connect**. Career Agent checks the selected model or CLI sign-in before saving and switching providers. This check uses model information and makes no text-generation requests.
3. Open **Models and spending limits** to edit the $1 per-run and $10 total defaults for API providers. The total includes past workspace spending. CLI runs use your subscription limits. OpenAI uses `CAREER_OPENAI_MODEL` (`gpt-4.1-mini` by default). Gemini uses `CAREER_GEMINI_MODEL` (`gemini-3.1-flash-lite` by default). Use a Gemini project with active Google Cloud billing for résumé or profile data under [Google’s terms](https://aistudio.google.com/docs/terms#data-use-unpaid). The workspace applies published minimum rates for supported models and picks the selected provider’s defaults when you switch.

Open **Costs** to inspect a local day or Monday-to-Sunday week. Calls count on the day they start. Group by application, stage, ATS or model. **Codex only** filters the breakdown to this app’s CLI calls. Cached input and reasoning output are included in the corresponding token totals. The monitor leaves unreported counts and the app’s share of the ChatGPT plan unknown.

The optional daily cap counts settled API charges and pending reservations. If a request would exceed the cap, the app blocks it. At the cap, all model calls pause, including subscription calls. Dismissing the alert leaves the cap in place. Increase or remove the cap to resume, or wait for local midnight. A zero cap keeps calls paused every day.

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

Start the stack with `python3 scripts/dev.py`. Open **Finder**, add your résumé or profile facts, choose [your rules](docs/finder-rules.md), and click **Find new jobs**. Freehire needs no model. The direct board source uses your configured seeds, workspace history, and the bundled board list. To add employers, put one board per line in `$CAREER_DATA_DIR/finder-seed-boards.txt`, such as `greenhouse:example` or `ashby:example`. Filtering and ranking run locally without model calls. Résumé import and later application preparation can use separately configured providers.

## Configure Anthropic without running it

For an optional environment-managed deployment, open `.env` in VS Code. If it does not exist,
copy `.env.example` to `.env` in the repository root. Put the key on the line
`ANTHROPIC_API_KEY=your-actual-key`. Quotes are optional. Omit `export`.
The root file is read by the Python backend only, not exported into the frontend.
Never use a `NEXT_PUBLIC_` variable for a key. `.env` is ignored by Git.

Set an exact model ID and its input/output prices in USD per million tokens, plus
positive per-run and total dollar caps, before enabling execution. Blank fields are
not configured unless the optional setup-script file supplies a value.
Providers are available by default. Set `CAREER_ALLOW_LIVE=0` in the environment to keep a local server offline. Existing workspaces ignore the old live switch in `provider.json`. Total cap covers recorded installation spend, not a
weekly allowance. Finder uses the per-run default described above.

Optional hidden-key terminal setup remains available:

```sh
uv run --project backend python scripts/configure.py
```

On macOS and Windows, Settings and the setup script save API keys in Keychain or Credential Manager. The app moves previously saved keys there when you open the workspace. Remaining settings stay in `.data/provider.json`. On Linux, the file also contains the keys and has owner-only permissions. Environment files stay in plaintext on every platform.
**Precedence:** process environment > nonempty `backend/.env` values > nonempty root `.env` values > provider.json.
Use one main configuration location to avoid confusion. Neither file is an encrypted credential vault.
The key is not included in browser responses or traces. Setup sends no API requests.

API and worker read configuration when needed. After installing this `.env` loading
change, restart the development stack once. Subsequent file edits need no restart
for new requests. Pausing prevents future calls, not a request already in flight.

### Review answer provider

Review uses Claude Haiku 5.5 by default. Set `CAREER_ANSWER_PROVIDER=anthropic` with
`ANTHROPIC_API_KEY`, or `CAREER_ANSWER_PROVIDER=meta` with `META_MODEL_API_KEY` for
Muse Ember 1.1. Set `CAREER_ANSWER_EFFORT=low` (default) or `medium` for Ember.
These server settings are independent of the writing provider. Both use the
existing live switch and positive per-run and installation caps.

When enabled, the worker sends the profile (including private facts such as birth
date when saved), résumé, interview answers and form questions to the selected
provider in one request per application needing facts. Review checks the returned
citations and exact menu options. Missing evidence leaves a question open.
Saved responses and edits take priority. Results are reused until the profile,
form, provider or calculation date changes. Offline workspaces use local projections.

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
tokens. Opportunity can use Anthropic server search to find leads. It checks
selected postings against supported public employer feeds.

## What the next run does

Opportunity v0.8 is discovery-only. It starts from saved search settings; a resume
is neither required nor sent. A search returns a batch of leads. The model chooses
promising postings to read together, then returns search-match reasons, exact source
quotes and unknowns. Follow-up searches, memory retrieval and skill loading are
optional. Accepted jobs accumulate until the target or an execution/spending endpoint; partial runs retain jobs and explain the stop. Closed/unreadable pages and detected hard conflicts cannot be returned.

A board listing confirms that the job appeared in the feed at the time of
the check. The employer can close the posting later.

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
You can skip letters, attach a blank page, reuse a PDF unchanged, or use saved
text with only `{company}` and `{role}` filled in. These choices use no AI for letters.
Optional fields stay empty unless you opt in. [Cover letter settings](docs/apply-deck.md#cover-letters)
also let you keep your existing template. A required control with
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

Each specialist uses the saved posting and recent cached public sources. Neither fetches new web pages.
Each specialist has separate system instructions, baseline skill, scoped memory,
trace and evaluation. Each permits at most six model decisions, two local source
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
budgets. Anthropic web calls reserve a content-token buffer plus $0.01 per search.
Returned token and search usage settles the estimate. SDK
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
`employer_boards.py`, `registry.py`, and `web/app/diagrams.tsx`. See `docs/roadmap.md` for next experiments.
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
