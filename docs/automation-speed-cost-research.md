# Application automation, latency and cost

The biggest recorded API expense was scoring jobs. The longest recorded drafting step was reviewing answers through the CLI. The fixes here cut repeated work while preserving independent claim checks and required-field handoffs.

## Reproduce the offline gates

After `uv sync --locked` and `uv run playwright install chromium` in `backend`, run this from the repository root.

```sh
cd backend && uv run --locked pytest -qs tests/test_eval_*.py
```

CI runs these tests before the rest of the Python suite. The tests replace provider I/O and employer pages, exercise production logic and reject extra calls, excess prompt size, additional counted browser operations, incorrect readbacks and unsupported claims. Timings are diagnostic. Machine load makes a hard millisecond limit unreliable. No provider credentials or candidate data are needed. The regular pytest command also discovers the gates.

## What runs where

At base `36473e6`, Next.js pages in `web/app` talk through the API proxy to FastAPI in `backend/src/career_agent/api.py`. The API and `worker.tick` share candidate-scoped SQLite records, runs, events and charges. The daemon holds a lease for one queue turn. Workday can retain an approved tab on a separate thread. Finder already runs up to 12 concurrent source branches in `finder/graph.py`. Counting the sum of their latencies as elapsed search time would overstate the wait.

* `agents/` contains specialist instructions. `harness.execute`, `research.execute_research` and `writing.execute_writing` run opportunity, company/recruiter and document tool loops. `applying.execute_application` handles navigation proposals and `application_judgment.assess_questions` checks application questions. These are separate from review-card preparation.
* `finder/model.structured` serves title rewriting and per-posting judgment after deterministic filters and duplicate checks. `discovery.anthropic_web_jobs` uses server search. `tavily_search.web_jobs` extracts postings unless the caller requests raw leads. `relevance.rate_queue_job` grades queue candidates. `profile_model_import._request` extracts facts. `consolidation.distill_pending` can request memory synthesis.
* `apply_deck.prep` reads employer fields and calls `deck_answers.draft_answers` for profile, saved-answer and choice rules. `draft_card_answers` sends remaining eligible questions to `deck_writing.write_materials`. `claim_checker.metered_calls` runs structured drafting, batch claim decomposition, risk checks and review. It also supplies tailoring and cover-letter writers. `writing_structured.structured_result` enforces tool completion for these calls, structured document writing and model judgments.
* `deck_browser.fill_approved` checks the form and attachments, fills through `ats_filler`, reads back values and records a screenshot. `deck_workday.fill_workday` handles authentication, wizard steps, uploads and review. `workday_fields.fill_step` can return unknown controls to the candidate. Keep the final action separate from retries. Tracker reads persisted outcomes.
* Root `scripts/` starts the stack and exposes operator tools. `backend/scripts/` runs import, tailoring, cost, rubric and live benchmarks. `evals/rubrics` holds grading criteria. The local `sol/architecture-evals` tip was `999a690`. The remote did not advertise this branch. Its uncommitted worktree suggested separating judgments and atomic file output. This change moves the current implementations, shares unique temporary files with deck intake and keeps scoring out of the discovery module. A fresh import of `rubrics.grader` loaded 48 then 41 career-agent submodules. It no longer loads live Finder, boards or materials. One import per version establishes dependency reach only.

All model paths share the provider reply contract. Paid transports share counting, budget reservation, usage settlement and tracing. Subscription adapters share the isolated CLI envelope. The new OpenAI transport uses the [Responses count endpoint](https://developers.openai.com/api/reference/resources/responses/subresources/input_tokens/methods/count) and disables response storage on generation. The [default model rates](https://developers.openai.com/api/docs/models/gpt-4.1-mini) are floors for GPT-4.1 mini. Review configured prices when switching. Claude Code uses [print mode and structured output](https://code.claude.com/docs/en/cli-reference) with built-in tools disabled. Paid benchmark entry points still require Anthropic. The tests simulate authenticated responses and check the ledger and secret handling. Real accounts and live quality remain untested.

## Recorded workload

Read-only aggregate of the supplied scratch database across its whole history. Group completed `events.kind='usage'` by stage and model. Join cards by `answer_draft_run_id` or `prep_run_id` to measure work per application. These are historical observations across versions on one workspace. No raw answers or employer text are included. The 704 usage rows comprise 495 metered generations and 209 subscription generations. Settled estimates total $2.55968. CLI entries record zero marginal API charge and no tokens. Subscription fees are unknown.

| Stage | Calls | Measured work |
| --- | ---: | --- |
| Finder judgments | 384 | $1.90204, 1,236,470 ordinary input tokens, 3,693,963 cache reads in tokens and 241,220 output tokens. The two recorded tool versions had median generation times of 2,004 and 3,364 ms. |
| Finder title rewrites and profile imports | 7 and 3 | $0.00593 and $0.00415 |
| API card and answer drafts | 14 and 12 | $0.14670 and $0.08661, median 4,552 and 2,291 ms |
| API card checks and rechecks | 26 and 16 | $0.20731 and $0.09558, median 2,935 and 1,002.5 ms |
| Letter proof selection | 33 | $0.11135, median 1,604 ms |
| CLI writing and review | 46 and 163 | Median 6,304 and 8,065 ms. The 45 linked answer runs had a median of 4 calls and 37,899 ms summed provider time per card. |

Nine linked API preparation runs had a median of 2,618 ms summed provider time and cost $0.110083 in total. The other cards do not establish zero-cost preparation. Provider timers exclude queue waits and browser work. Of 122 cards, 76 needed input, including 45 Ashby, 29 Greenhouse and 2 Lever. Their 284 missing fields included 93 single choices, 56 booleans, 44 unsupported types and 23 text areas. Lowercasing and collapsing whitespace left 274 distinct labels. Only 19 fields shared a label with another missing field. Identical wording alone establishes neither an approved answer nor equivalent meaning.

## Measured changes against the base

| Offline case | Before | After |
| --- | ---: | ---: |
| Five answers, supported retained and unsupported withheld | 1 and 4 | 1 and 4 |
| Generations, estimated input and output tokens | 4, 6,810, 457 | 4, 6,418, 457 |
| Estimated dollars per replay | $0.009095 | $0.008703 |
| Posting explicitly forbids AI-generated answers | 4 calls, 1 proposal, $0.009126 | 0 calls, 0 proposals, $0 |
| Ten generations sharing a large prefix, count requests | 19 | 11 |

The answer replay rounds each serialized prompt and result up at four characters per token and assumes illustrative input/output rates of $1/$5 per million. It includes tools and system text. The checker rejects invented Rust experience, inflated ownership, an unsupported number and an unknown citation. Recorded verdicts test enforcement, not a model's ability to detect every invention. For short postings the full text already fits the 4,000-character claim context. Removing duplicate excerpts saves 392 estimated input tokens across three prompts. Longer postings retain excerpts. A bounded schema cache reduces top-level schema transformations from 24 to 4 over six replays. Five warm runs after a cold run took a median 4.35 ms before (4.28 to 4.50) and 1.36 ms after (1.27 to 1.42). These are local processing times with fake responses.

`AnthropicProvider.prepare_cache` previously measured the shared prefix on every repeat. It now retains a measured count for up to five minutes per store, scope, model, request settings and prefix digest. The ten-call test runs with both eligible and ineligible prefixes. It still counts each complete request for budget enforcement. The history contains 373 successful Finder prefix checks and 385 full counts with about 32.45 seconds of aggregate full-count latency. Prefix timings were absent, so the saved live latency is unknown. The change saves count requests, with no assumed generation discount. [Anthropic cache accounting](https://platform.claude.com/docs/en/build-with-claude/prompt-caching) charges 1.25 times base input for five-minute writes and 0.1 times for reads. Count reuse does not prove a provider cache hit.

| Replica | Correct decisions | Required filled | Browser operations before and after | Median ms before and after |
| --- | ---: | ---: | ---: | ---: |
| Greenhouse | 7/7 | 6/6 | 101 to 87 | 355.3 to 289.6 |
| Lever | 5/5 | 5/5 | 64 to 54 | 222.7 to 224.0 |
| Ashby | 5/5 | 5/5 | 92 to 82 | 246.6 to 223.2 |
| Workday My Information | 4/4 | 3/4 | 38 to 33 | 143.8 to 125.4 |

Five interleaved pairs measured selected public Playwright operations during fill and readback on open pages. The Workday fixture deliberately leaves an unknown certification blank. Duplicate and mixed controls also stay blank. `ats_filler._kind` gets cardinality and types in one snapshot. Workday combines popup lookups and avoids scanning unrelated steps twice. Counts were stable at 295 and 256. The aggregate median was 998.8 ms (879.3 to 1,081.5) and 918.1 ms (830.3 to 1,067.7). The ranges overlap. Wall-clock improvement is inconclusive. These tests exclude browser launch, employer network, authentication and final submission.

## Next experiments in priority order

1. **Rank with less repeated output.** Finder accounts for 74% of recorded dollars. Replay labeled postings with shorter evidence explanations and compare checklist coverage and ranking against the current judge. A 10% reduction in judgment cost would save about $0.19 on this history. Test a cheaper first pass only for clear matches, with uncertain or disputed cases routed to the existing judge. Risk is missed jobs. Gate on held-out recall and false rejections.
2. **Reuse confirmed choices conservatively.** Extend `deck_answers.memory_key` with reviewed aliases for low-risk setup questions. Require matching options, current evidence, country and time scope. Leave consent, identity, legal questions and conflicts with the candidate. Resolving one in ten of the 149 missing single choices and booleans would remove about 15 prompts. Count cards that become ready separately. No model savings are assumed for deterministic fields.
3. **Reduce repeat review work.** Cache verified answers by candidate, evidence revision, question, employer context and policy version. Expire on edits or changed instructions. Averted review on ten CLI cards at the observed median would save roughly 81 seconds of provider work. Require the same independent veto and citation checks on changed content. Risk is stale claims or cross-employer leakage.
4. **Overlap read-only preparation.** Benchmark two bounded schema fetches ahead of the queue and reuse a browser process with fresh contexts for dry runs. Two equal independent fetches can halve their fetch phase at best. Measure queue delay and cold launches before changing the worker lease. Retry a transient read once with backoff. Never replay an uncertain final action. Risk is account or session mixing.
5. **Expand supported controls before adding another ATS.** Classify the 44 unsupported controls with redacted fixtures. Mapping a quarter would cover 11 fields at most. Start new platforms with extraction and readback only. Require unique selectors and explicit handoffs on drift. Record field accuracy and intervention rate by employer as well as by ATS.
