# Career Agent harness diagram

A map of how one job moves from a resume upload to a drafted packet, verified against `origin/main` (`afe0e67`). Planned or unused paths are marked. `backend/src/career_agent/harness.py` is the Opportunity (finder) loop, not a generic loop shared by every step. What every paid model call *does* share is `providers.py`, `store.py`, and `tracing.py`.

## A. The loop

`harness.execute()` runs the finder. Default caps: `MAX_TURNS = 8`, `MAX_SEARCHES = 3`, `MAX_READS = 3` (plus a bounded bump when `max_results` is large, and up to two resume attempts). The system prompt is `agents/opportunity/system.md`.

```mermaid
flowchart TD
  start["harness.execute: load system.md and TOOLS"] --> turn
  turn["Turn: AnthropicProvider.respond sends system, messages, and tools"] --> ready{"config.readiness: CAREER_ALLOW_LIVE is 1, and both caps are finite and positive?"}
  ready -->|no| stop["BudgetStop: live paused or config incomplete"]
  ready -->|yes| count["count_tokens, then store.reserve"]
  count --> cap{"Would reserved cost exceed CAREER_RUN_CAP_USD or CAREER_TOTAL_CAP_USD?"}
  cap -->|yes| blocked["request_blocked; no generation sent"]
  cap -->|no| generate["messages.create; events written; store.settle actual cost"]
  generate --> pick{"model returned tool_use blocks?"}
  pick -->|search_jobs, read_postings, retrieve_memory, load_skill, retain_memory| runTool["Python runs the tool, appends the result, next turn"]
  runTool --> turn
  pick -->|submit_jobs, or turn / stall / budget stop| done["finish the run"]
```

**Budget caps.** `CAREER_ALLOW_LIVE`, `CAREER_RUN_CAP_USD`, and `CAREER_TOTAL_CAP_USD` are read in `config.settings()` and `config.readiness()`. Live calls are refused unless `CAREER_ALLOW_LIVE` is exactly `'1'`. Caps must be finite and greater than zero, and the run cap must not exceed the total. `AnthropicProvider.generate()` re-checks readiness, then calls `store.reserve(...)`. `Store.reserve` rejects the call if `total + amount > total_cap` or `run + amount > run_cap`, and also if a shared `experiment_budget` row is paused or exhausted. `.env.example` ships `CAREER_ALLOW_LIVE=0` and empty caps.

**Tracing.** `tracing.py` only redacts secrets and hidden thinking. `store.event()` writes the redacted payload into the `events` table in `{CAREER_DATA_DIR or .data}/application.db`. Typical kinds from `generate()`: `model_request`, `token_count`, `request_started`, `model_response`, `usage`. The finder also writes `tool_started`, `model_turn`, `goal_progress`, `harness_configuration`, and `run_finished`. There is no separate trace-file writer.

**Memory.** The same directory holds `application.db` (records, `profile_facts`, runs, events, charges) and `episodic.db` (episodes). Finder tools: `retrieve_memory` reads preference `fact`s, opportunity `agent_fact`s, procedures, and episodes; `retain_memory` writes a `fact` (preference), `agent_fact`, or proposed `procedure` (max 5 writes; biography/`experience` is rejected). Jobs are stored as `records` rows with `kind='job'`.

## B. The steps

Solid boxes are true model-in-a-loop agents: the model picks tools across turns. Dashed boxes are fixed pipelines: Python picks the order, and each step is one structured model call. Dotted boxes are plain code or a human.

```mermaid
flowchart TB
  subgraph shared["Shared paid-call layer: providers.generate, store, and tracing.redact"]
    loop["TRUE LOOP at center: harness.execute — Opportunity / Finder"]
  end

  profile["FIXED: Profile import"]
  interview["PLAIN: Career interview"]
  tier["FIXED: Matcher / fit_tier"]
  tailor["FIXED: Tailoring pipeline"]
  review["PLAIN: Review packet queue"]
  ats["PLAIN: Known ATS fill"]
  fallback["TRUE LOOP: Applying agent fallback"]

  profile --> interview
  interview --> loop
  loop --> tier
  tier --> tailor
  tailor --> review
  review --> ats
  review --> fallback

  style profile stroke-dasharray: 5 5
  style interview stroke-dasharray: 1 3
  style tier stroke-dasharray: 5 5
  style tailor stroke-dasharray: 5 5
  style review stroke-dasharray: 1 3
  style ats stroke-dasharray: 1 3
```

Inside tailoring, when `use_model` is on and readiness (without search) is ready, Python always runs this order: `requirement_map` → `propose_resume_edits` → `check_document` (retry once) → `select_resume` gate → `build_cover_letter` (instructions, draft, check, optional redraft).

**Legend.** *Loop agent:* the model chooses tools until a submit tool or a cap. *Fixed pipeline:* code calls the model once per named step, in a fixed order. *Plain code:* no model, or a human approval.

### Finder / Opportunity — loop agent

| | |
|---|---|
| Files | `backend/src/career_agent/harness.py` (`execute`), `discovery.py`, `tavily_search.py`, `employer_boards.py`, `worker.py` |
| Prompt | `agents/opportunity/system.md` |
| Skills | `agents/opportunity/skills/discovery/SKILL.md` and `web-search.md`, loaded only if the model calls `load_skill` |
| Tools | `search_jobs`, `read_postings`, `retrieve_memory`, `load_skill`, `retain_memory`, `submit_jobs` (defined in `harness.py`; also listed in `registry.py`) |
| Memory | reads prefs and feedback snapshot; may write opportunity facts or procedures; `submit_jobs` writes `kind='job'` rows |
| Eval | `backend/scripts/live_test.py` (finder stage). No finder count in `live-test/2026-11-21-v3/STATUS.md` |
| Budget / trace | `AnthropicProvider` with `CAREER_OPPORTUNITY_MODEL` or `CAREER_FINDER_MODEL`; events and charges on the discovery run |

`search_jobs` may first pull known employer boards via `discovered_leads`, then Tavily (`CAREER_SEARCH_PROVIDER` default) or Anthropic web search, or configured Greenhouse boards.

### Profile import — fixed pipeline

| | |
|---|---|
| Files | `profile_facts.import_document`, `profile_model_import.extract`, plus `career_interview.next_questions` (plain code, no model) |
| Prompt | inline `SYSTEM` in `profile_model_import.py`. Interview prompts are the `PROMPTS` dict in `career_interview.py` |
| Skills | none |
| Tools | one structured tool, `extract_profile_facts` (`profile_import_schema.py`); up to 3 attempts (`MAX_FOLLOWUPS = 2`) |
| Memory | writes `profile_facts` and the source `document` row |
| Eval | `backend/scripts/eval_import.py`. No number in that STATUS.md |
| Budget / trace | `CAREER_PROFILE_IMPORT_MODEL`. Live extract only when `CAREER_ALLOW_LIVE=1`; otherwise the offline extractor |

### Tailoring — fixed pipeline

| | |
|---|---|
| Files | `review_packets.build_packet` → `tailoring.tailor_resume` → `tailoring_agent.run_agent` → `claim_checker.check_document` → `rubrics/resume_gate.select_resume` → `cover_letter.build_cover_letter` |
| Prompt | inline `Step` prompts in `tailoring_agent.py` (`map_requirements`, `propose_resume_edits`) and `cover_letter.py` (`read_letter_instructions`, `write_cover_letter`); checker prompts in `claim_checker.py` |
| Skills | none on this path |
| Tools | structured tools named for each step, forced via `tool_choice` in `providers.generate` |
| Memory | reads `profile_facts`. The packet run is stored as `agent='writing'`, `result_type='review_packet'`. `save_packet` writes `review_packet` and `review_packet_head` |
| Eval | From STATUS.md (21 Nov 2026, America/Chicago). `eval_tailoring.py` / claim checker after PR #18: bundled 102/102 fabrications caught, 75/83 truthful (90%); held-out 65/65 fabrications, 58/65 truthful (89%). Rubric calibration-g2 via `rubric_eval.py`: exact 95.3%, within-1 99.5%, kappa 0.81, MAE 1.44 pts. `cost_matrix.py` haiku-all (matrix-writer): **$0.0304/app**. Gate (`CAREER_RESUME_GATE` default on, margin 2) kept the base on 4 of 5 jobs; 3x cover average 141.3/328. Resume wording change was about zero. |
| Budget / trace | `packet_writers` / `metered_calls` on one run ledger; models `CAREER_TAILOR_MODEL`, `CAREER_COVER_MODEL`, `CAREER_CHECK_MODEL`; gate event `resume_gate` |

### Review / approval — plain code plus a human

| | |
|---|---|
| Files | `api.py` (`/jobs/{id}/review-packet`, `/review-packets`, `/applications/{id}/approve`), `application_approvals.py` |
| Prompt / skills / tools | none |
| Memory | an approval row; a human must approve a current draft before submit |
| Eval | none in STATUS.md |
| Budget / trace | none beyond the packet run already recorded |

### Submitter — plain code for known ATS, loop agent fallback

| | |
|---|---|
| Files | `applications.prepare_application`, `ats_drafting.draft_form`, `ats_filler.fill_fields`, `ats_preparation.prepare_ats_page`; fallback `applying.execute_application` |
| Prompt | fallback only: `agents/applying/system.md` (the skill file is concatenated into `SYSTEM` in `applying.py`) |
| Skills | `agents/applying/skills/SKILL.md` (loaded into the system string, not via `load_skill`) |
| Tools | fallback: `inspect_application`, `fill_fields`, `resolve_answers`, `attach_materials`, `advance_step`, `set_follow_preference`, `report_blocker` (`application_tools.model_tools`) |
| Memory | `application`, `application_review`, `submission_attempt` |
| Eval | none in STATUS.md (`live_test.py` has a forms stage, but that STATUS file records no form counts) |
| Budget / trace | fallback uses `CAREER_APPLICATION_MODEL` / `CAREER_JUDGMENT_MODEL`. `execute_application` also caps that provider's `run_cap` at `$0.25`. Submit after approval is `submit_approved_application` (clicks the reviewed submit control; no model). |

If `parse_posting` recognizes the page (Greenhouse, Lever, Ashby, and a few other hostnames listed in `execute_application`), Python runs `prepare_ats_page` and does not enter the agent loop. The loop runs only when the form is not a known posting schema.

## Trace one job

1. Upload a resume: `api.upload_profile_document` → `profile_facts.import_document` → `profile_model_import.extract`. Facts land in the `profile_facts` table, each with a source quote.
2. Optional gap questions: `career_interview.next_questions` and the answer handlers. Plain code; no model.
3. Start discovery: `campaigns.create_campaign` queues an opportunity run; `worker.tick` calls `harness.execute`.
4. Finder turn: `search_jobs` in `harness.py` may call `employer_boards.discovered_leads`, then Tavily or a board API, and returns up to ten leads.
5. Finder turn: `read_postings` inspects pages and stores page text on the run checkpoint.
6. Finder turn: `submit_jobs` validates quotes and filters, then `store.put(scope, 'job', job['id'], job)` writes the posting row.
7. After the run finishes, `campaigns.advance_campaigns` calls `relevance.queue_candidates` → `rate_queue_job` (one `rate_posting` tool call per job). Tiers are `fit` or `stretch` (`QUEUE_TIERS`); `out` jobs are dropped. `build_packet` will also tier a job if `fit_tier` is missing and `use_model` is on.
8. `review_packets.build_packet` → `tailoring.tailor_resume` → `tailoring_agent.requirement_map` (`map_requirements` tool).
9. `tailoring_agent.run_agent` calls `propose_resume_edits`, then `claim_checker.check_document`. Rejected lines get one repair attempt.
10. `rubrics.resume_gate.select_resume` grades base vs tailored and ships tailored only if it beats the base by `CAREER_RESUME_GATE_MARGIN` (default 2). Incomplete grades keep the base.
11. `cover_letter.build_cover_letter` drafts and fact-checks the letter.
12. `packet_materials.save_packet` writes `review_packet` and `review_packet_head`. The packet appears on `GET /review-packets` if the job tier is `fit` or `stretch`. Form fill and submit happen later, only after `prepare_application` / `execute_application` and human approval.

## Nearby paths, not used on the walkthrough above

- **Company and recruiter research** (`research.execute_research`, prompts in `agents/company/system.md` and `agents/recruiter/system.md`) are implemented loop agents. Campaigns can enqueue them, but `CampaignRequest.company_research` and `recruiter_research` default to `False`.
- **The older writing agent** (`writing.execute_writing`, `agents/writing/system.md`) is still dispatched by `worker.py`, campaigns, and journeys. The review-packet path above does not call it.
- **Planned only** in `registry.py` (`implemented: False`): Coordinator, Application Tracking, and Interview Coach.
- **Journeys** (`journeys.py`) are a separate end-to-end runner that still chains `execute_writing` then `execute_application`.
