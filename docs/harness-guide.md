# Career Agent harness guide

## 1. One-page map

A **harness** is the Python code that gives a model its inputs, lets it take specific actions, checks the result and saves it. A **tool schema** describes the fields an action accepts or must return. A **trace** records what happened in one run, in order. A **ledger** records spending. A **reservation** sets money aside before a paid request. To **fail closed** means to withhold the result or action when a required check fails. An **eval** is a repeatable test of behavior. A **rubric** lists the individual criteria that earn points. [Opportunity loop][opportunity] · [Provider][provider] · [Rubric scorer][grader]

This map follows one job through the product on main at `764002d`. The live benchmark exercises discovery and packet writing. Its form measurement is a local dry run. In the product, the packet can enter the review queue before form filling. Final approval requires a prepared form. **Approve can dispatch the application immediately.** [Benchmark stages][runner] · [Queue binding][queue-ui] · [Approval endpoint][api-approve]

**Haiku** below means `claude-haiku-5-5`. A fixed step passes the model ID in code. Costs below cover model calls and metered searches. The v2 figures are historical averages from five postings. The v3 estimates use small synthetic scenarios. The $0.10 target covers one completed resume and letter together, including checks and repairs. [Model settings][config] · [Cost measurements and assumptions](cost.md)

| Step | Code entry | Default model and override | Tools or returned schema | What must pass | What it writes | Approximate USD |
| --- | --- | --- | --- | --- | --- | --- |
| Import profile | [`profile_facts.py` · `import_document`][import] | Haiku, `CAREER_PROFILE_IMPORT_MODEL`. Local parser when live is off | `extract_profile_facts` | Find the quote and verify the value | Original file, document record, scoped `profile_facts`, coverage | Offline $0. Live unmeasured, ~$0.0051 forecast per resume |
| Find postings | [`harness.py` · `execute`][opportunity], [`live_eval/finder.py` · `benchmark`][finder] | Haiku, `CAREER_OPPORTUNITY_MODEL` for the product loop, `CAREER_FINDER_MODEL` for benchmark extraction | Search, read postings, memory, local `submit_jobs`. Benchmark uses `DiscoveredJobs` | Observed source and checked posting in the product. Employer verification in the benchmark | Job records and checkpoints. Benchmark `finder.json` | v2 ~$0.16 per **selected** job including relevance. Small v3 finder scenario ~$0.02–0.03 total |
| Rate and select | [`relevance.py` · `queue_candidates`][relevance], [`judge_missing`, `select`][finder] | Haiku fixed in product. Benchmark sets `CAREER_JUDGMENT_MODEL` to Haiku | `rate_posting` → `Relevance` | Fit or stretch tier. Stretch needs cited overlap and gaps | Tier, reason, fact IDs on job. Benchmark `select.json` | Included in finder. Live unit cost unmeasured |
| Tailor resume | [`tailoring.py` · `tailor_resume`][tailor], [`tailoring_agent.py` · `run_agent`][resume-agent] | Map fixed Haiku. Writer Haiku, `CAREER_TAILOR_MODEL` | `map_requirements`, `propose_resume_edits` | Source-bound edit, eligible facts, checked wording and valid role order | Grounded lines, requirement map, diff. Benchmark `resume.json` and text | v2 ~$0.10/resume with checks. v3 unmeasured |
| Write letter | [`cover_letter.py` · `build_cover_letter`][letter] | Instructions fixed Haiku. Writer Haiku, `CAREER_COVER_MODEL` | `read_letter_instructions`, `write_cover_letter`, `revise_cover_sentence` | Employer allows drafting. Each surviving sentence passes | Instructions, paragraphs, attempts and flags. Benchmark `cover.json` and text | v2 ~$0.25/letter with checks. v3 unmeasured |
| Check claims inside both writers | [`claim_checker.py` · `check_document`, `check_cover_units`][checker] | Haiku, `CAREER_CHECK_MODEL` and independent `CAREER_RECHECK_MODEL` | `check_atomic_claims`, `recheck_risky_claims` and batch versions | Every candidate premise needs admissible profile evidence | Claim verdicts, IDs and reasons inside the affected document | Included above. Separate private per-line cost unmeasured |
| Review materials and approve prepared form | [`review_packets.py` · `build_packet`][packet], [`application_approvals.py` · `approve_application`][approval] | Local. Feedback can invoke the writers | File digests, `ApproveApplicationRequest` | Current job, application, prepared form, materials and matching draft version | Versioned packet, files, `application_review`, `application_approval` | $0 model cost for queue and approval |
| Fill form and dispatch after approval | [`ats_preparation.py` · `prepare_ats_page`][ats], [`applying.py` · `execute_application`, `submit_approved_application`][applying] | Recognized forms use code. Optional judgment/navigation use `CAREER_JUDGMENT_MODEL` / `CAREER_APPLICATION_MODEL`, each falls back to Opportunity (default Haiku) | `ApplicationForm`, `Draft`, `assess_answers`, bounded browser actions | Read back fields and files. Recheck approval and claim one attempt before the click | Observed fields, attempt phase, employer confirmation if seen | Live model preparation unmeasured. Benchmark forms and executor click $0 model cost |
| Track | [`application_submission.py` · `record_confirmed_submission`][receipt], [`applications.py` · `record_application_event`, `tracker_summary`][tracker] | Local | Confirmation evidence or user-reported event | Matching attempt and receipt for browser submission. Allowed transition for manual events | Application status and dated event history | $0 model cost |

## 2. Follow one job through the harnesses

### Import and discovery

**Profile import.** Start with the uploaded resume or a user-supplied LinkedIn PDF export. The importer reads the file locally. Live extraction sends normalized text to Anthropic and forces one named tool per call. The importer validates each returned row locally. A verified quote preserves the actual source span, including line breaks. Up to two follow-ups get uncovered lines with nearby headings. A token-limited response can contribute complete, verified rows. Open the coverage and dropped-quote lists to see what the importer missed. A provider failure occurs before the new extraction is saved. Identical bytes in the same scope and source kind reuse the document. On reimport, user corrections survive. If the model hit its output limit, unmatched previous facts are retained. [`extract`, `source_span`][extract] · [`import_document`, `_reconcile`][import]

**Opportunity in the product.** Start with saved search settings and relevant search feedback. The model can choose `search_jobs`, `read_postings`, `retrieve_memory`, `load_skill`, `retain_memory` or `submit_jobs`. Python executes the tool and puts its result into the next turn. `submit_jobs` saves leads locally. It requires an inspected source and a quote in that posting. Required filter conflicts block admission. Unresolved checks follow the user's unknown-evidence policy. The run keeps accepted jobs, rejections and deferred items. Memory writes need a source excerpt and are capped at five. Candidate biography is outside discovery. [`TOOLS`, `retrieve`, `execute`][opportunity]

For an initial target of up to five jobs, the limits are eight model turns, three searches and three read batches. Larger targets and explicit campaign resumes change the window. Look at `execution_limits` for the actual run. An invalid tool argument can return an error to the model. Truncated tool arguments are discarded, with one recovery prompt. Two consecutive replies without tools can end the run. A spending stop preserves accepted work. [`execute`][opportunity] · [`resume_campaign`][campaign]

**Finder in the benchmark.** Python controls the sequence. It scans public employer boards, then runs one Tavily search per role/location pair. New results can go through one Haiku extraction into JSON. Python validates `DiscoveredJobs`, removes unobserved URLs and reuses known identities. The product's default Tavily lead search returns raw leads to its own loop. In the benchmark, `BoardIndex.verify` ties a hit to employer evidence. The checkpoint records board-read failures and how each observation was verified. A URL alone cannot enter the verified selection. Public-index observations and uploaded LinkedIn files require no account access. The applying code rejects LinkedIn destinations. [`benchmark`][finder] · [`web_jobs`, `search_leads`][tavily] · [`BoardIndex.verify`][boards] · [`destination`][applying]

**Relevance.** One forced `rate_posting` call considers posting duties, location, seniority preferences and qualification facts. A reported mandatory graduation-date conflict forces `out`. A stretch needs at least one valid fact ID and a gap. Invalid benchmark judgments stay unjudged. A later `--continue --rejudge` can retry missing tiers. The product caches a handoff judgment by input hash. Selection takes fits first, then stretches with more distinct overlap. The supplementary 0–3 relevance field describes fit. Writing quality uses additive points. [`Relevance.check_citations`, `queue_candidates`][relevance] · [`judge_missing`, `select`][finder]

### Packet writers and factual review

Each writing or checking step requests one named tool with a strict schema. Here the tool returns data, such as a list of proposed edits. Python decides what happens next. `structured_result` rejects a truncated reply or a missing or repeated named call. Pydantic, the Python validation library, checks the returned fields. This differs from the finder loop, where the model chooses its next tool. [`metered_calls`][checker] · [`structured_result`](../backend/src/career_agent/writing_structured.py#L23)

**Resume.** The base comes from the chosen document and scoped observations. A qualification fact must be active, have a value and have confidence of at least 0.8. Only eligible fields can supply evidence. A disputed or missing employer, title or school can withhold a whole entry. The mapper quotes each requirement and classifies it as evidenced, undersold, lacks or unknown. It drops untraceable or duplicate quotes and downgrades bad references to unknown. A map with some verified rows can still guide edits. [`tailor_resume`, `qualification_facts`][tailor] · [`usable`][usable] · [`requirement_map`][resume-agent]

A packet request defaults to local writing. Model edits require `use_model: true` and a ready provider. The writer proposes only changed lines and within-role bullet orders. Each edit names the original index and source fact ID before any reorder. Only undersold requirements can authorize strengthening. A neighboring bullet cannot supply a replacement accomplishment. The first malformed proposal gets one format retry. A rejected line gets one wording revision. When that fails, the grounded original stays in the export and the diff records the revert. Pure reorders and unchanged source lines avoid checker calls. With model writing disabled the packet uses the grounded base. [`run_agent`][resume-agent] · [`tailor_resume`][tailor] · [`packet_writers`][packet-run]

**Letter.** First read the posting and letter-field instructions. Special states and limits need source quotes. Missing support for the instructions, a prohibition, or a personal-writing requirement withholds the draft. With writing enabled, the writer receives the checked resume, mapped requirements, fit tier, eligible facts and voice samples. Preferred samples guide style. Only profile facts establish candidate qualifications. The writer returns paragraphs of sentences with citations. [`build_cover_letter`, `voice_context`][letter]

Python checks the sentences, tries a targeted repair for a rejected one and omits wording that still fails. It can remove whole sentences to meet the ceiling. One fresh draft is possible after malformed output, an empty letter or fewer than 200 surviving words, subject to the employer's ceiling. Repeated text with identical citations can reuse its check. Inspect the final text, length and evidence flags even when the writer completed. [`build_cover_letter`, `_review_draft`, `length_flags`][letter]

**Shared claim checker.** An atomic claim is one checkable assertion. The host groups changed lines into a batch with a separate list of allowed IDs for each line. It rejects unknown IDs and unsupported quantities. The primary reviewer decomposes the wording, cites facts, and gives an analysis ending in a conclusion plus a verdict. A consistent veto blocks the line. Otherwise risky claims about cause, scope, time, ownership, metrics or assignment of people get an independent review. A disagreement between the first conclusion and verdict also triggers that review. A disagreement in the second pass withholds the claim. Each line has one retry for an incomplete check across its passes. Only `supported` releases new wording. A budget stop or provider error propagates. [`_line_review`, `_review_batch`, `_decision`, `metered_calls`][checker] · [`unsupported_quantities`][quantities]

For a letter, exact conventional courtesies can pass in code. Other sentences can contain candidate facts, employer facts and expressions of interest. Employer premises use the supplied posting. Pure interest needs no supporting fact. A factual premise inside an expression of interest still needs its own evidence. A supported qualification has a profile citation even if it shares a sentence with employer information. [`check_cover_units`, `_analyze`, `_decision`][checker] · [`posting_fact`][letter]

**Owner feedback.** A line number is zero-based in the current exported document. `apply_feedback` checks the expected packet version, current inputs and editability. The writer proposes changes with `revise_packet_units`. Changed lines face the same factual checks. `check_feedback_request` checks an explicitly requested assertion against the evidence, including a request the writer softened. A refusal keeps the version and saves the reason. Accepted edits publish together with new files. Revert can restore a version or one line within its base packet. Changed materials require a fresh form review and approval. [`apply_feedback`, `feedback_history`, `revert_feedback`][feedback] · [`revise_wording`][revision] · [`save_packet`][packet-files]

### Review, employer forms and the tracker

1. **Review the materials.** The packet has the resume diff, letter checks, cited evidence, form answers and file hashes. A hash is a fingerprint of file contents. The queue lists fit/stretch packet heads. A head points to the current version. `matchReview` enables a matching prepared review only for the same job and packet version with no recorded attempt. [`build_packet`][packet] · [`list_open_packets`][queue-api] · [`matchReview`, `approveReview`][queue-ui]
2. **Prepare the form.** In the benchmark, `dry_run` reads supported public schemas using GET and drafts answers locally. It counts visible required question groups, including alternatives. In the product, Greenhouse, Lever and Ashby have schema-based preparation. The executor can fill an employer page and transfer attachments during preparation. It verifies field values and file identities. Missing required answers, changed controls or an account/verification challenge can require a handoff. The fallback browser loop observes the page after each action. It defaults to 12 turns and 300 seconds. This executor also lowers its provider run cap to at most $0.25. `assess_answers` can retry an inconsistent answer contract once. Final submit, login and consent controls are excluded from model navigation. [`dry_run`, `inspect`][forms] · [`prepare_ats_page`][ats] · [`prepare_route`, `fill_fields`][filler] · [`assess_questions`][answers] · [`execute_application`, `validate_action`][applying]
3. **Approve one exact draft.** The human action calls `POST /applications/{id}/approve` with `job_id` and `draft_version`. The local API records the local owner as approver. `current_draft` checks the application, completed preparation run, job, inputs, selected packet and attachment hashes. `approve_application` rejects a stale version or prior attempt. The endpoint then invokes the executor. [`approve_reviewed_application`][api-approve] · [`current_draft`, `approve_application`][approval]
4. **Dispatch once.** `submit_approved_application` first requires a matching approval. It reconnects to the reviewed browser session, requires exactly one matching tab, and compares fresh fields and target with the saved review. Immediately before dispatch, `claim_approved_attempt` takes a SQLite write lock and requires a current draft, an equal version, `approval_for(...)` and no prior attempt. A false return stops the click. An uncertain attempt stays claimed. Reconciliation can record a later confirmation without clicking again. [`submit_approved_application`][dispatch] · [`claim_approved_attempt`][claim-attempt] · [`reconcile_submission_observation`][receipt]
5. **Read the outcome.** `record_confirmed_submission` requires a matching attempt and explicit employer confirmation. It writes the receipt and updates the application in one transaction. A manual submitted event needs user-supplied evidence. `tracker_summary` counts each milestone once per application and reports aged pending applications separately. [`record_confirmed_submission`][receipt] · [`record_application_event`, `tracker_summary`][tracker]

**Form-answer evidence on main.** The packet claim checker requires profile facts for candidate claims. The optional form-answer judge reads other sources too, including original resume text, user-authored letters and confirmed answers. Inspect the cited sources on a form-answer judgment separately from the packet’s claim verdicts. [`evidence_for`, `assess_questions`](../backend/src/career_agent/application_judgment.py#L43)

In the browser loop, `model_tools` builds several preparation tools, including `fill_fields`, `resolve_answers`, `attach_materials`, `advance_step` and `report_blocker`. In `AnthropicProvider.generate`, the second `tool_choice` assignment for `application_navigation` overwrites automatic selection and forces the first offered tool. Actions that Python chooses directly skip this model call. With the default tool list, the forced tool is `advance_step`. The approval check still runs in the executor. [`model_tools`][app-tools] · [`execute_application`][applying] · [`AnthropicProvider.generate`][provider]

**Company and Recruiter research.** Both take a selected job and use the Opportunity model setting (default Haiku). Each can search and read public sources, recall its own memory and save cited findings or gaps. Recruiter can return zero contacts. Each has six turns, two searches, two read batches and one correction for rejected report items. Neither has an outreach tool. Live cost is unmeasured. [`execute_research`][research] · [`tick`][worker]

**Standalone writing.** The structured writer uses `CAREER_WRITING_MODEL` with Opportunity as its fallback. It takes frozen source excerpts and calls `submit_documents`. It can retry an invalid draft and, outside base-letter editing, use `assess_documents` and an editorial revision. It saves a writing report and any rendered files for human review. Its source checks differ from the packet claim checker evaluated below. Its live cost is unmeasured. [`execute_structured_writing`][standalone] · [`tick`][worker]

## 3. Read a trace without running a model

**Where to look.** The app opens `CAREER_DATA_DIR/application.db` (default `.data/application.db` under the repo root). A benchmark uses `--out/data/application.db`. SQLite is a database stored in a local file. A **scope** groups records for one candidate or evaluation. The product uses `local-candidate`. The live pipeline uses `live-eval`. The separate `episodic.db` holds agent-scoped episodes in its `episodes` table. Treat prompts, responses, quotes, reports and uploaded files as private. Keep private inputs and benchmark outputs outside Git. Supply keys in the operator environment and never print them. `Store.event` redacts credential fields and recognized secret strings. The remaining trace still contains source text. The benchmark has no account-login, messaging or submission step. [`create_app`][api] · [`Store.__init__`, `Store.event`][store] · [`redact`][redact] · [`private_paths`][runner]

| Table in `application.db` | What to look for |
| --- | --- |
| `runs` | Product run ID, status and JSON snapshot. Benchmark components can emit events under IDs without a row here. Discover IDs from `events`. |
| `events` | `id` orders events. `scope`, `run_id`, `kind`, `created_at` and JSON `payload` describe each one. |
| `charges` | One row per reservation. `reserved` is its original bound. `actual IS NULL` means the amount is still held. A settled `actual` is the usage-based USD estimate. |
| `profile_facts` | `id`, `key`, `value`, source kind/reference, quote, confidence and status let you look up a cited observation. |
| `records`, `discovered_boards`, `experiment_budget` | Versioned packets, reviews, approvals and attempts are kinds of `records`. Learned employer boards and the optional shared experiment allowance have their own tables. |

Table definitions and writes are in [`Store`][store], [`save_packet`][packet-files], [`save_review`][approval] and [`benchmark`][finder].

**A private live-test directory.** Files appear as their stages run. Start with `run.json` and `report.md` to see whether the run finished. [`execute`, `save_selection`][runner] · [`write_materials`, `coverage`][materials] · [`grade_posting`][rubric-stage] · [`report`][report]

```text
--out/
  run.json  report.md  costs.json  trace.json
  ingest.json  finder.json  forms.json  select.json
  tailor.json  compare.json  gap.json  goals.json
  rubric-report.md                  # appears with additive grading results
  data/application.db  data/episodic.db  data/uploads/
  posting-001/                      # same slot stays tied to its posting
    posting.json                    # employer text and saved tier/judgment
    resume.json  resume.txt  diff.md
    cover.json   cover.txt
    requirements.json  gap.json     # separate final-resume coverage check
    rubric.json                     # frozen criteria and per-document points
```

Earlier v2 folders may also hold `llm-resume.txt`, `llm-cover.txt` and `quality.json`. The standalone rubric reader finds resume/cover text variants by filename. It loads the original from the matching inputs or saved document and active qualifications from the scoped database. It grades the text anew. The old quality output and the gap stage's requirement quotes cannot supply additive grades. [`load_profile`, `variants`, `posting_job`][rubric-stage] · [`posting_rubric`][posting-rubric]

For a saved product run, `GET /runs/{id}/trace` downloads the run, its cost and its ordered events. For a benchmark, open its private `trace.json` or query the database below. [`trace`](../backend/src/career_agent/api.py#L545) · [`report`][report]

**Read one model call.** Start at an `eval_unit` event in a benchmark. It assigns subsequent events for that run ID to a stage and often a posting or source. Imports use `profile_import_started`. A single writing run switches from `tailor` to `cover`. Inside it, follow a `call_id` through the events below. `charge_id` joins the request to the ledger after reservation. [`write_materials`][materials] · [`aggregate`][report] · [`generate`, `prepare_cache`][provider]

| Event | Meaning |
| --- | --- |
| `cache_prefix` | The provider adapter measured a repeated prefix. `eligible` is its local admission decision. Actual cache creation or reads appear in `usage`. |
| `model_request`, `token_count_started`, `token_count` | The request was built and its input counted. A model request event alone does not establish a paid generation. |
| `request_started` / `request_blocked` | A reservation succeeded and generation is about to start, or the cap blocked dispatch. |
| `model_response`, `usage` | Visible response blocks and stop reason, then token counts, cache, latency, rates and settled estimate. |
| `request_error` | Read `phase`. Token counting can fail before generation. Generation or accounting failures can leave money held. For Tavily inspect `search_request_error`, `search_request_started` and `search_usage`. |
| `invalid_structured_response` | On instrumented writer/grader paths, the returned structure failed a check or hit its output limit. Inspect the tool, stage, reason and subsequent attempt. A model can also return a well-formed factual rejection. Its reason lives in the document's attempts. |

**Try it on a saved run.** From the repository root, enter `backend` once. Set `RUN` to the private output containing `data/`. The examples open SQLite in read-only mode and print metadata. No key is needed. The first example lists recent IDs, takes the last 20 events for one run, then finds every model or search request error in the scope. Set `RID` to a listed ID to choose another run. [`Store.events`, `Store.run_cost`][store] · [`AnthropicProvider.generate`][provider]

```sh
cd backend
export RUN="$HOME/live-test/2026-11-20-v2"
uv run python - <<'PY'
import json, os, sqlite3
from contextlib import closing
from pathlib import Path

path = Path(os.environ["RUN"]) / "data" / "application.db"
with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
    scope = "live-eval"
    runs = db.execute("""
        SELECT run_id, MAX(id) AS last_event FROM events
        WHERE scope=? GROUP BY run_id ORDER BY last_event DESC LIMIT 12
    """, (scope,)).fetchall()
    print("Recent run IDs", [row[0] for row in runs])
    rid = os.environ.get("RID") or next((r for r, _ in runs if r != "benchmark"), "benchmark")
    recent = db.execute("""
        SELECT id, kind, payload FROM events WHERE scope=? AND run_id=?
        ORDER BY id DESC LIMIT 20
    """, (scope, rid)).fetchall()
    print("Reading", rid)
    for event_id, kind, payload in reversed(recent):
        p = json.loads(payload)
        print(event_id, kind, p.get("tool"), p.get("call_id"), p.get("charge_id"))
    for rid, kind, payload in db.execute("""
        SELECT run_id, kind, payload FROM events
        WHERE scope=? AND kind IN ('request_error','search_request_error') ORDER BY id
    """, (scope,)):
        p = json.loads(payload)
        print(rid, kind, p.get("phase"), p.get("error_type"), p.get("charge_id"))
PY
```

**Sum spend by benchmark stage.** The provider label `writing_review` can mean a resume check or a cover check. Use the most recent `eval_unit` for the same run ID to tell which. This example sums ledger rows once each. It shows held money even when no usage event arrived. An interrupted request without a matching event goes under `unattributed`. Compare the output with `costs.json.stages`; the `quality` row covers grading. [`aggregate`, `report`][report]

```sh
uv run python - <<'PYTHON'
import os, sqlite3
from collections import defaultdict
from contextlib import closing
from pathlib import Path

uri = (Path(os.environ["RUN"]) / "data/application.db").resolve().as_uri() + "?mode=ro"
scope = ("live-eval",)
stage_by_run, stage_by_charge = {}, {}
settled, held = defaultdict(float), defaultdict(float)
with closing(sqlite3.connect(uri, uri=True)) as db:
    # Read a consistent snapshot even if the worker is still writing.
    db.execute("BEGIN")
    for rid, kind, stage, charge in db.execute("""
        SELECT run_id, kind, json_extract(payload,'$.stage'), json_extract(payload,'$.charge_id')
        FROM events WHERE scope=? ORDER BY id
    """, scope):
        if kind == "eval_unit":
            stage_by_run[rid] = stage
        elif kind == "profile_import_started":
            stage_by_run[rid] = "ingest"
        if charge:
            stage_by_charge[charge] = stage_by_run.get(rid, "unattributed")
    for charge, reserved, actual in db.execute("""
        SELECT id, reserved, actual FROM charges WHERE scope=?
    """, scope):
        stage = stage_by_charge.get(charge, "unattributed")
        if actual is None:
            held[stage] += reserved
        else:
            settled[stage] += actual
for stage in sorted(set(settled) | set(held)):
    print(stage, "settled", round(settled[stage], 6), "held", round(held[stage], 6))
print("Total committed", sum(settled.values()) + sum(held.values()))
PYTHON
```

**Explain a revert.** In one `posting-NNN/diff.md`, pick a rejected proposal under *Proposed rewrites*. Use its base index to find the row with that `old_index` in `resume.json.diff`. Read `before`, each `attempts[].after`, `verdict`, `reason`, `claims` and then the final `after`. A source-ID mismatch can fail before any claim call. For a semantic rejection inspect `claims[].reason`, citations and, when present, `first_pass` and `second_pass`. Follow the attempt's fact ID to the quote, role key and source reference in `ingest.json.facts` or `profile_facts`. A valid ID alone cannot prove the proposed wording. For a letter use `cover.json.attempts`, matching `draft_attempt`, `paragraph_index`, `sentence_index` and `attempt`. Compare with the surviving `sentences` and the omission or length flags. For a feedback edit look at packet history and its per-line costs. [`render_diff`, `revert_reasons`][materials] · [`_line_review`][checker] · [`feedback_history`][feedback]

## 4. Follow the money and recover a stopped run

**Before a paid generation.** The operator sets `CAREER_ALLOW_LIVE=1`, `ANTHROPIC_API_KEY`, and positive, finite `CAREER_RUN_CAP_USD` and `CAREER_TOTAL_CAP_USD`. Benchmark search also needs `TAVILY_API_KEY`. The run cap applies to a provider run ID. The total cap counts all scopes in that database. Example scripts clamp caps to `--cap-usd`. The live pipeline and standalone rubric CLI also impose a $10 ceiling. Configuration for live evals comes from the environment. For known models the scripts supply default rates. The product readiness check also requires positive input/output rates and a run limit within the total. [`configure_limits`, `configure_rates`][runner] · [`readiness`][config] · [`Store.reserve`][reserve]

**Prediction, reservation and settlement answer different questions.** The live pipeline forecasts all remaining requested paid stages before each paid stage. The provider then counts the actual request, including tool schemas. It rechecks readiness and caps before generation. For a model request use the following formulas. Rates are USD per million tokens. The input tier for the reservation uses the padded input bound. [`preflight`, `forecast`][projection] · [`token_rates`, `AnthropicProvider.generate`][provider]

```text
input bound = round up(1.20 × counted input + 1,024 + search padding)
search padding = 40,000 for a server-search request, otherwise 0
reserved USD = (input bound × input rate × cache factor + output limit × output rate)
               / 1,000,000 + 0.01 × allowed server searches
cache factor = 1.25 for a possible five-minute cache write, otherwise 1

settled USD = ((uncached input + 1.25 × cache creation + 0.10 × cache reads) × input rate
               + actual output × output rate) / 1,000,000 + 0.01 × server searches used
```

For example, 1,000 counted input tokens and a 500-token output limit reserve $0.0004724 at the short-context Haiku floor without search or caching. The input bound is 2,224 tokens. The actual charge uses returned usage. [`generate`][provider]

Haiku floors are $0.10 input / $0.50 output through 100,000 input tokens and $0.50 / $2.50 above. Sonnet 4.6 (`claude-sonnet-4-6`) floors are $3 / $15. A higher configured `CAREER_INPUT_USD_PER_MTOK` or `CAREER_OUTPUT_USD_PER_MTOK` wins independently. Settlement selects the tier on uncached + creation + read input. The cache rule looks for an identical prefix seen within five minutes for the same store, scope and model. At 4,096 repeated serialized bytes it can measure eligibility. It needs at least 4,096 tokens (plus eight for a system-only count). One write and one read cost 1.35 ordinary inputs for two uses. `CAREER_PROMPT_CACHE=0` disables automatic admission. Inspect `usage.cache_savings_usd` for the signed saving after premiums. Tavily separately reserves $0.008 per basic search credit on the same ledger. [`prepare_cache`, `generate`][provider] · [`web_jobs`, `read_postings`][tavily]

**When money is held.** `Store.reserve` uses `BEGIN IMMEDIATE` so two callers cannot spend the same remaining balance. Committed spend is the sum of `COALESCE(actual,reserved)`. A cap failure raises `BudgetStop` before generation. The SDK has zero automatic retries. A generation error can leave the reservation held and pause a configured shared experiment. Invalid usage also retains the hold. If usage costs more than the reservation, the provider settles that cost and stops the run for pricing review. The optional experiment allowance is an additional database-wide check. Repeating its initialization cannot unpause it. After billing review an operator can explicitly authorize a new milestone on that ledger. Holds still count. A pricing-review pause blocks this operation. [`generate`][provider] · [`reserve`, `settle`, `authorize_milestone`][store] · [`tick`][worker]

**Choose the recovery that matches the status.** Set `INPUTS`, `RUN` and `CAP` to the original private inputs, output and authorized limit. Use the live environment from section 5. These commands run from `backend`. [`run`, `execute`][runner]

- For a budget stop, read the partial report even if the CLI exited zero. Rebuild just the report with `uv run python scripts/live_test.py --inputs "$INPUTS" --out "$RUN" --cap-usd "$CAP" --continue --stages costs`. This makes zero provider calls. Inspect holds and provider billing before considering further paid work.
- For a healthy staged run, a bare `--continue` picks up pending work. To process an already selected set explicitly, use `uv run python scripts/live_test.py --inputs "$INPUTS" --out "$RUN" --cap-usd "$CAP" --continue --stages tailor gap costs`. It also grades the selection. Explicit completed stages can incur fresh charges. Saved caps can only decrease.
- Ordinary paid work is refused if a stage is marked `budget stop`, `failed` or `running`. After review, a new ordinary benchmark needs a fresh output and a separately agreed allowance. The special `--continue --rejudge` path retries only verified jobs missing tiers from a saved finder checkpoint. It shares the old ledger. A product campaign has its own resume path and refuses uncertain charges. An application attempt has receipt reconciliation rather than a submission retry. [`resume_campaign`][campaign] · [`reconcile_submission_observation`][receipt]

**Provider slot.** `CAREER_MODEL_PROVIDER` defaults to `anthropic`. The reserved value `muse-ember` raises before SDK initialization. Credentials, pricing and an adapter would be needed to run it. There is no Muse Ember benchmark. [`AnthropicProvider.__init__`][provider]

## 5. Run the evals and interpret the results

Use the following setup once in a fresh shell from the repo root. Set WORK to the private parent of live-test and live-inputs. Set HOLDOUT to your labeled case directory. All outputs, including the forecast database and posting cache, belong outside Git. Pick a new output parent for this session. Only run a paid command after agreeing its caps. The examples assume Haiku defaults and provider-floor rates. The writing matrix also has two explicit Sonnet comparison arms. Each separate output ledger has its own allowance. [`private_paths`, `configure`][runner] · [Operator cost scenarios](cost.md)

```sh
cd backend
export WORK="$HOME"
export RUN="$WORK/live-test/2026-11-20-v2" INPUTS="$WORK/live-inputs"
export OUT="$WORK/career-eval/ca12-guide-01" HOLDOUT="$WORK/evals-heldout"
export CAREER_RUBRIC_CACHE="$OUT/posting-cache"
export CONFIGS="haiku-all,haiku-write+sonnet-check,sonnet-write+haiku-check"
# Supply ANTHROPIC_API_KEY privately for paid runs and TAVILY_API_KEY for finder.
export CAREER_ALLOW_LIVE=1 CAREER_RUN_CAP_USD=.50 CAREER_TOTAL_CAP_USD=.50
```

### Check truth before comparing writing cost

```sh
uv run python scripts/eval_tailoring.py --batch-size 8 --out "$OUT/claims-bundled" --cap-usd .50
uv run python scripts/eval_tailoring.py --batch-size 8 --fixtures "$HOLDOUT" --out "$OUT/claims-heldout" --cap-usd .50
uv run python scripts/eval_feedback.py --out "$OUT/feedback" --cap-usd .06
uv run python scripts/eval_import.py "$INPUTS/resume.txt" --out "$OUT/import" --cap-usd .10
```

**Claim truth.** Demand **100% of fabrications rejected and at least 75% of truthful cases accepted** on each complete set. The script pools resumes and letters for its exit code. Check `by_document`, `fabricated_by_trap` and `incomplete_reviews` in `results.json`. An incomplete check counts as a rejection. One supported fabrication fails the target. [`rates`](../backend/scripts/eval_tailoring.py#L99)

- **Bundled.** There are 83 truthful and 102 fabricated cases. Some bundled filenames include “heldout”. Use a separately labeled private directory for an independent measurement. The bundled forecast is ~$0.089 for 185 primary checks and 90 independent checks before batching or local vetoes. [`load_cases`, `case_batches`](../backend/scripts/eval_tailoring.py) · [Cost assumptions](cost.md)
- **Private.** Supply `profiles.json` with `candidates[].id` and `candidates[].facts`. Supply labeled cases in `truthful.json`, `fabrications.json` and/or `cover_letters.json`. Resume rows name the candidate, original and rewritten lines and cited fact IDs. Cover rows can include posting evidence for employer claims. The runner passes case text and admissible evidence to `check_document` and keeps labels out of the prompt. This measures the checker directly. The resume writer’s index-to-source binding and edit policy are exercised in packet tests. At assumed primary lengths of 2,000 input / 350 output tokens, budget ~$0.000375 per check. At 1,200 / 200, allow ~$0.000220 per independent check. Private counts are unknown. [`main`, `load_cases`](../backend/scripts/eval_tailoring.py) · [Fixture contract](live-test.md#claim-checker-benchmark) · [Packet tests](../backend/tests/test_cheap_tailoring.py)
- **Feedback.** Four outcomes should match in `results.json`. Shorten a supported bullet, refuse invented tenure without changing the version, accept a grounded technical letter edit, and restore the original file hashes. Three paid edits plus the local revert forecast ~$0.0371. [`evaluate`, `preflight`](../backend/scripts/eval_feedback.py)
- **Import.** Inspect `import.json`, especially remaining source lines, bullet coverage and reasons quotes were dropped. Look at the facts themselves when a single quote covers a line with several skills. The pipeline planning scenario is ~$0.0051 for one resume with two follow-ups. Standalone live cost is unmeasured. [`main`](../backend/scripts/eval_import.py) · [`forecast`][projection]

### Grade and calibrate

**Rubric v2.** The grader freezes the posting's must-haves, preferred qualifications and terms. Fresh extraction drops duplicate or nonverbatim clauses and requires at least one surviving must-have. Cached or explicitly frozen criteria face stricter validation. For each document, Python measures items such as length. Haiku judges items such as grounding. Each item earns its raw level times its weight. A must-have at level 1 of 2, weight 2, earns **2/4**. Each preferred qualification and term can add one point. Sum all earned and possible points before computing the document percentage. The fixed items allow 28 resume points and 22 letter points. Posting items add to each denominator. Read the document quote and fact IDs beside each verdict. [Rubric definitions and calibration](rubric-evals.md) · [`clean`, `validate`, `posting_rubric`][posting-rubric] · [`items_for`][catalog] · [`score`][grader]

On main, a model's positive evidence must be a contiguous quote in the document. A bad quote zeroes that item. Missing, duplicate or invalid item decisions can trigger one metered format retry. A second invalid response leaves the document incomplete. **PR #18** proposes counted-unit and structured-verdict claim-checker hardening plus misclassification reporting. **PR #19** proposes recognizing rubric quotes across punctuation, wrapping and quoted segments. They may land shortly. The checker and exact quote rule described here are those on the reviewed main revision. [`_decision`][checker] · [`grade`, `score`][grader]

```sh
uv run python scripts/rubric_eval.py calibrate --out "$OUT/calibration" --cap-usd .25
uv run python scripts/rubric_eval.py grade --run "$RUN" --inputs "$INPUTS" --out "$OUT/prior-grades" --cap-usd .25
# Optional. Set LABELS to your private v2 calibration file.
LABELS="$WORK/private-labels/set.json"
uv run python scripts/rubric_eval.py calibrate --fixtures "$LABELS" --out "$OUT/private-calibration" --cap-usd .25
```

**Calibration** compares a grader with labels fixed in advance. The bundled set has eight synthetic resumes and eight letters. Open `calibration.json`. Check completed documents, exact agreement, agreement on model items alone, binary kappa (agreement adjusted for chance) and mean absolute error in document points. A binary item always agrees within one level. Inspect mismatches before trusting a small score gain. The private labels need v2 levels and a rationale for each item. There is no automatic agreement threshold. At the floor, the planning cost is $0.00170 per document and $0.00080 per cold posting extraction. Bundled calibration forecasts $0.0272. Private calibration with fixed criteria forecasts $0.00170 × document count. Five cold v2 postings with four nonempty variants and the original each forecast $0.0465. A retry adds a document call. [`agreement`][calibration] · [`forecast`, `calibrate`][rubric-cli] · [Historical calibration and uncertainties](rubric-evals.md#calibration-evidence)

### Compare the same postings at different costs

The matrix expects `posting-NNN/posting.json`, the original resume bytes in `--inputs` and a matching document hash in the prior `data/application.db`. It uses the original database read-only and copies scoped facts to a fresh private database. It reads `cover-*.txt` or PDF samples and optional `voice.json` preferences. It retains slot numbers, uses saved form instructions when present and writes fresh materials. The forecast-only command works without keys. Run it first. [`saved_profile`, `run_matrix`][matrix-cli] · [Three configurations](../backend/scripts/cost_matrix.yaml)

```sh
uv run python scripts/cost_matrix.py --run "$RUN" --inputs "$INPUTS" --out "$OUT/forecast" \
  --configs "$CONFIGS" --max-postings 5 --forecast-only
CAREER_RUN_CAP_USD=.50 CAREER_TOTAL_CAP_USD=3 \
  uv run python scripts/cost_matrix.py --run "$RUN" --inputs "$INPUTS" --out "$OUT/matrix" \
  --configs "$CONFIGS" --max-postings 5 --cap-usd 3
uv run python scripts/rubric_eval.py grade --run "$OUT/matrix" --inputs "$INPUTS" \
  --out "$OUT/matrix-grades" --cap-usd .25
CAREER_ALLOW_LIVE=0 uv run python scripts/rubric_eval.py compare --before "$OUT/prior-grades" \
  --after "$OUT/matrix-grades/haiku-all" --out "$OUT/comparison"
```

At five repetitions of the small synthetic scenario the three writing configurations forecast **~$1.23 combined**. Read the private-data forecast printed for your files. Five postings × three complete configs forecast **$0.0635** for 35 grades plus five cold extractions. A shared warm posting cache reduces this. Comparing two saved grade sets costs **$0**. It pairs posting identity and variant. Changes in rubric, posting description or evidence context withhold a point delta. [`application_forecast`][projection] · [`grade_matrix`][rubric-cli] · [`comparison`][compare] · [Measurements](cost.md)

Read `matrix-grades/rubric-report.md` and `rubric-matrix.json` next to the writer's `summary.json`. Each config's points per writing dollar is mean earned resume-plus-letter points divided by mean writing USD per application. Missing or omitted documents earn zero and retain their possible points. An incomplete final grade prevents an efficiency comparison. Inspect individual packets, revert reasons, omissions and actual costs. Keep Haiku unless the same postings demonstrate enough additional points for the extra Sonnet cost **and** the truth targets still hold for the chosen checker. For a Sonnet checker arm, repeat both truth commands with `CAREER_CHECK_MODEL=claude-sonnet-4-6` and `CAREER_RECHECK_MODEL=claude-sonnet-4-6`, fresh outputs and an agreed cap. At the same short-context token counts its check forecast is 30 times the Haiku estimate. The minimum point gain worth the extra cost is an owner decision. [`packet_points`, `config_result`][matrix-points] · [`run_matrix`][matrix-cli]

### Benchmark discovery

```sh
CAREER_RUN_CAP_USD=1 CAREER_TOTAL_CAP_USD=1 \
  uv run python scripts/live_test.py --stages finder --inputs "$INPUTS" --out "$OUT/finder" --cap-usd 1
```

Use a private `targets.json` with one role, one location and a small board list for the first measurement. The ~$0.02–0.03 finder forecast assumes one query, one board, ten verified jobs and a small profile. Fresh finder also schedules ingest if a resume is supplied. The runner prints a forecast based on your role and board counts. It assumes five verified jobs per query and five per planned board. `--max-postings` limits the later selection. It does not shrink the finder search grid. Read the source observations first, then the fit/stretch/out judgments. Look for more verified relevant jobs per lookup and per dollar. Also inspect unverified and unjudged counts. `costs.json.finder_usd_per_verified_job` uses **all unique verified identities** as its denominator. A repeat finder pass on the same ledger adds spend to that numerator. [`benchmark`, `select`][finder] · [`source_metrics`][metrics] · [`report`][report] · [Small-run examples](live-test.md#repeat-a-finder-run-with-discovered-boards)

## 6. Learning Python through this repo

| Stop | Read | Try while reading |
| --- | --- | --- |
| 1 | [`Relevance` and `grounded_stretch`][relevance] | **Pydantic models** turn JSON into typed fields and run validation. Trace what happens to a stretch with no overlap or gaps. |
| 2 | [`Step` and `Step.run`][checker] | A **dataclass** collects named fields. Find which fields change between the resume writer and the checker, then follow the one format retry. |
| 3 | [`packet_run` and `packet_writers`][packet-run] | A **context manager** runs code on entry and exit from a `with` block. Follow `yield` and find who marks a failed run. |
| 4 | [`execute`][opportunity] | Follow one pass through a **loop**. Track a source ID from a tool call to a result in the next model message. |
| 5 | [`Store.db` and `Store.reserve`][store] | A SQLite **transaction** commits a group of writes together or rolls them back. Compare `actual IS NULL` with a settled charge using section 3. |
| 6 | [`claim_approved_attempt`][claim-attempt] | Read the early returns in order. Identify the two tests that stop a changed draft and a second click. |
| 7 | [`main` in the live-test runner][runner-main] | **argparse** translates shell flags into Python values. Follow `--continue` and `--stages` from parsing to `execute`. |
| 8 | [`configured_provider` and `test_max_output_and_near_threshold_tier_are_reserved`][provider-test] | A pytest **fake** supplies a known token count without a network call. Predict the reserved price tier at 99,000 tokens, then read the assertions. |

Run the offline suite from the repository root with `cd backend && uv run pytest -q`. The default selection excludes the operator-only live test. The sandbox blocks Chromium at launch. This run had 1,103 passes, 24 browser failures, seven browser setup errors and one live test deselected. The linked list names all 31 browser cases. [Pytest settings](../backend/pyproject.toml) · [Chromium case list](cost.md#chromium-tests-in-the-sandbox)

**Questions for tomorrow.** The private input files, posting identities, cache hit rate, retry counts, live bills and model outputs are unverified here. Does the chosen checker meet both truth targets on both datasets? Do fresh rubric grades agree with Jason's labels on the items that decide the model choice? Does each completed packet meet the cost target, and do shorter finder excerpts preserve relevant-job yield? The forecasts assume the scenario sizes above and the repository pricing floors. Employer acceptance, hiring outcomes and transfer from synthetic cases require separate evidence. [Cost assumptions](cost.md) · [Calibration limits](rubric-evals.md#calibration-and-uncertainty) · [Screening evidence](research/screening-landscape.md)

[opportunity]: ../backend/src/career_agent/harness.py#L151
[provider]: ../backend/src/career_agent/providers.py
[grader]: ../backend/src/career_agent/rubrics/grader.py
[runner]: ../backend/src/career_agent/live_eval/runner.py
[queue-ui]: ../web/app/api.ts#L21
[api-approve]: ../backend/src/career_agent/api.py#L403
[config]: ../backend/src/career_agent/config.py
[import]: ../backend/src/career_agent/profile_facts.py#L325
[finder]: ../backend/src/career_agent/live_eval/finder.py
[relevance]: ../backend/src/career_agent/relevance.py
[tailor]: ../backend/src/career_agent/tailoring.py#L91
[resume-agent]: ../backend/src/career_agent/tailoring_agent.py#L81
[letter]: ../backend/src/career_agent/cover_letter.py
[checker]: ../backend/src/career_agent/claim_checker.py
[packet]: ../backend/src/career_agent/review_packets.py#L132
[approval]: ../backend/src/career_agent/application_approvals.py
[ats]: ../backend/src/career_agent/ats_preparation.py#L78
[applying]: ../backend/src/career_agent/applying.py
[receipt]: ../backend/src/career_agent/application_submission.py#L96
[tracker]: ../backend/src/career_agent/applications.py#L252
[extract]: ../backend/src/career_agent/profile_model_import.py
[campaign]: ../backend/src/career_agent/campaigns.py#L175
[tavily]: ../backend/src/career_agent/tavily_search.py
[boards]: ../backend/src/career_agent/live_eval/boards.py#L48
[usable]: ../backend/src/career_agent/profile_projection.py#L61
[packet-run]: ../backend/src/career_agent/packet_writing.py
[quantities]: ../backend/src/career_agent/quantities.py#L212
[feedback]: ../backend/src/career_agent/packet_feedback.py
[revision]: ../backend/src/career_agent/packet_revision.py#L81
[packet-files]: ../backend/src/career_agent/packet_materials.py
[queue-api]: ../backend/src/career_agent/api.py#L334
[forms]: ../backend/src/career_agent/live_eval/forms.py
[filler]: ../backend/src/career_agent/ats_filler.py
[answers]: ../backend/src/career_agent/application_judgment.py#L139
[dispatch]: ../backend/src/career_agent/applying.py#L363
[claim-attempt]: ../backend/src/career_agent/application_approvals.py#L143
[app-tools]: ../backend/src/career_agent/application_tools.py#L69
[research]: ../backend/src/career_agent/research.py#L214
[standalone]: ../backend/src/career_agent/writing_structured.py#L38
[worker]: ../backend/src/career_agent/worker.py#L18
[api]: ../backend/src/career_agent/api.py#L89
[store]: ../backend/src/career_agent/store.py
[redact]: ../backend/src/career_agent/tracing.py#L6
[materials]: ../backend/src/career_agent/live_eval/materials.py
[rubric-stage]: ../backend/src/career_agent/live_eval/rubric_stage.py
[report]: ../backend/src/career_agent/live_eval/report.py
[posting-rubric]: ../backend/src/career_agent/rubrics/posting.py
[reserve]: ../backend/src/career_agent/store.py#L444
[projection]: ../backend/src/career_agent/live_eval/projection.py
[catalog]: ../backend/src/career_agent/rubrics/catalog.py
[calibration]: ../backend/src/career_agent/rubrics/calibration.py#L36
[rubric-cli]: ../backend/src/career_agent/rubrics/cli.py
[matrix-cli]: ../backend/scripts/cost_matrix.py
[compare]: ../backend/src/career_agent/rubrics/report_diff.py#L7
[matrix-points]: ../backend/src/career_agent/rubrics/matrix.py
[metrics]: ../backend/src/career_agent/live_eval/metrics.py#L31
[runner-main]: ../backend/src/career_agent/live_eval/runner.py#L413
[provider-test]: ../backend/tests/test_budget_controls.py#L92

## 7. Measured results, 2026-11-21 (CA-12 v3)

These numbers come from live runs on Jason's private inputs and five saved real postings. The outputs stay in the private `live-test/2026-11-21-v3/` folder. Scores are additive rubric points (rubric v2), shown as points earned out of points possible, summed across the five postings.

**Grader calibration** (16 synthetic hand-labeled documents):

| Grader version | Exact item agreement | Within one level | Binary kappa | Document error |
| --- | --- | --- | --- | --- |
| Rubric v1 | 83.3% | 94.8% | 0.76 | 3.56 points |
| Rubric v2 | 89.6% | 96.2% | 0.77 | 3.07 points |
| v2 plus the same full fact set for every document and one citation-repair turn | 95.3% | 99.5% | 0.81 | 1.44 points |

**Test-retest noise on real documents.** The same unchanged resume, graded again, moved by as much as 9 points. In one posting the same text placed in two slots scored 35–43 in one slot and 29–32 in the other. Read any single-grade difference under about 10 points as noise. Use the mean of three or more grades.

**Cover letters** (single grade, 328 possible):

| Version | Points |
| --- | --- |
| v2 strict letter | 26 |
| v2 free-rewrite letter | 48 |
| v3 letter (#16–#21) | 129 |
| v3 letter, mean of 3 grades (#23 run) | 141.3 |

**Resumes** (358 possible):

| Version | Points |
| --- | --- |
| v2 rendered base | 167 |
| v2 tailored | 183 |
| v2 free-rewrite | 157 |
| v3 rendered base, with skills recovered (#21) | 200 |
| v3 Haiku-tailored (#21) | 192 |
| #23 + gate, mean of 3 grades: base vs shipped | 193.6 vs 179.9 |

In the last row the shipped text was identical to the base on 4 of 5 postings, so the gap is grader variance, not a change in the resume. The tailored resume does not yet beat its base. The writer makes 0–1 accepted edits per posting. Sonnet as the resume writer proposed no edits at all.

**Honest findings.** The resume writer barely changes anything: 1 reworded line and 5 reorders across 5 postings, 0 changes on the other 4. The gate therefore falls back to the base resume on 4 of 5 postings (one because gate grading was incomplete). On 3 of those 4, the "tailored" text the gate graded was byte-identical to the base yet scored −4 to +1 points differently, which is grader noise. Covers improved a lot (26 → 129 points). Cost is $0.030 per application for all-Haiku and $0.082 with Sonnet writing the resume. All-Haiku with the gate stays the default (`config.py` falls back to Haiku for every model key).

**Why resume tailoring yields about zero** (from the #23 run logs). Of 13 rejected proposals, 6 were the checker refusing an added qualifier or framing not stated in the fact (for example "for corporate teams" or "for non-technical audiences"), 4 were the exact-posting-term rule, 2 were other mapping rules and 1 was the gate. The base resume lost about 165 of 358 points. Per-posting must-haves account for 91 of those points. About 70% of the must-have loss is items scored 0 because no fact exists at all (REST/OAuth, NetSuite, TCP/IP, travel, US work authorization), so truthful rewording cannot recover it. The rest are "implied, not explicit" partials, and those are exactly the edits the qualifier rule blocks. The deterministic `lead` item scored 0 of 4 on every posting because no bullet shares a literal must-have term. The writer only rewords existing bullets one term at a time, so it rarely moves these items.

**Cost per application** (resume, letter and all checks; finder not included):

| Configuration | USD per application |
| --- | --- |
| v2, Sonnet writers | ~$0.35 (~$0.52 including the finder allocation) |
| All Haiku (#16) | $0.0341 |
| All Haiku (#21) | $0.0301 |
| All Haiku plus resume gate (#22, #23), **default** | $0.0304 |
| Haiku writers, Sonnet checkers | $0.29–$0.43 (3 postings) |
| Sonnet resume writer, Haiku for the rest | $0.0819 |
| Sonnet writers, Haiku checkers | not run (forecast $0.158) |

**Claim checker on Haiku** (#18):

| Dataset | Fabrications rejected | Truthful claims accepted |
| --- | --- | --- |
| Bundled | 102/102 | 75/83 |
| Private held-out | 65/65 | 58/65 |
