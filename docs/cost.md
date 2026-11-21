# CA-12 application cost

The target is **at most $0.10 for a completed resume and letter, including their writers, mapping, grounding, repairs, independent checks and resume gate**. Search, profile import, feedback and external grading have separate ledgers or stage totals. A cheap empty letter or a reverted resume deserves inspection before comparing quality per dollar.

## Baseline and offline measurements

Jason’s five-posting v2 measurement was approximately $0.10 per resume, $0.25 per letter and $0.16 of finder spend allocated per selected posting. The rounded stages sum to $0.51, compared with the reported total of about $0.52. The comparable writing baseline is $0.35. Cover input averaged 256,000 tokens per posting (1.28M / 5). The finder used 1.72M input tokens across the run. Its verified-job denominator and the original cache, model and output-token splits were unavailable here.

The offline test counts words and punctuation in serialized requests, including checker schemas and prompts. These counts are reproducible proxies, independent of Anthropic’s tokenizer. The fake SDK reports counts to the real reservation and settlement code.

| Synthetic measurement | Before | After |
| --- | ---: | ---: |
| Six changed lines, primary checker input | 7,116 token proxies across six requests | 1,511 in one request (79% fewer) |
| Boilerplate-heavy Tavily excerpt, content field | 1,050 token proxies with the former 4,000-character slice | 8 after selecting the requirement (99% fewer on this fixture) |
| Board-verified identity returned by Tavily | One model extraction | Zero extraction calls, one shared relevance judgment |
| Short, repeated letter draft | A separate check for each repeated sentence | Exact text and citation decisions reused across drafts |
| Cached 6,000-token prefix, one creation and one read | 12,000 input-token equivalents | 8,100 equivalents, saving $0.00039 at the Haiku floor |

The matrix integration test uses one short posting, one changed metric-bearing bullet, one independent recheck, an unused supplemental role and a preferred voice sample. The fake writer returns the same short letter on redraft. These numbers test routing and accounting. A real multi-paragraph letter can require substantially more output.

| Configuration | Synthetic ledger USD/app | Scenario forecast USD/app |
| --- | ---: | ---: |
| haiku-all | 0.00259 | 0.0130 |
| haiku-write+sonnet-check | 0.02252 | 0.1466 |
| sonnet-write+haiku-check | 0.02252 | 0.0984 |

No live provider usage, private-posting rubric gain or live fabrication-rejection rate was measured for this change. The all-Haiku default is provisional. The claim benchmark still requires **100% rejection** and at least **75% truthful acceptance** across the complete set. Its bundled fixtures contain 102 fabricated cases and 83 truthful cases. Incomplete reviews withhold the text and are counted separately. Inspect that count alongside the rejection rate.

## What incurs a charge

| Stage | Live work and evidence |
| --- | --- |
| Finder | Tavily basic-search credits, model extraction for new identities and a relevance judgment per verified identity. The relevance input preserves the original job identity and workplace, plus a bounded description. The raw listing remains available. Extraction strips HTML and boilerplate and sends at most 2,200 characters per new result. Relevance and requirement mapping use excerpts up to 6,500 characters. The benchmark preserves cross-arm observations while reusing verified identities within a finder pass. |
| Requirement map | The mapper sees the base and eligible profile observations once so it can identify undersold evidence. The host checks quotes against the source posting. |
| Resume | The writer receives the mapped quotes, editable lines and eligible source IDs. Each edit carries the original index and source fact ID. Other visible bullets in that role cannot become the evidence for a replacement bullet. A mismatch, dropped original quantity or lost ownership cue withholds the rewrite. The checker assesses other changes to meaning. Grounded source lines and pure reorders incur zero checks. |
| `resume_gate` | Haiku extracts criteria on a posting-cache miss and grades the rendered base and final proposal. A locked base-score cache serves repeated builds for the same posting, base and grading context in the private rubric cache. Extraction, grading and citation repairs share the application’s run ID, spending limits and stage. On a shared cache, the first config pays for a cold extraction and base grade. Later configs benefit from those hits. |
| Letter | Instruction extraction sees the full posting, including personal-writing prohibitions. The writer sees selected posting text, mapped and cited facts, resume and voice. The checker sees the unique evidence for the batch, never the voice samples. Employer evidence is attached automatically. Pure courtesy or opinion needs no factual citation. Mixed sentences require checks for their factual premises. |
| Review and repair | The host enforces the citation boundary of each unit even when evidence text is shared. A consistent veto bypasses the independent pass. Causation, scope, timing, ownership, metrics and people assignments receive independent review before release. A malformed review gets one format retry per unit. A blocked edit gets at most one wording revision. For a letter, repair the flagged phrase, check the repaired sentence and omit it if it still fails. A short letter gets one whole redraft with feedback when the employer ceiling permits it. |
| Evaluation only | Feedback uses a saved synthetic letter fixture. Its costs start with the requested edit. Rubric grading reads saved outputs and awards weighted points for versioned document and posting criteria. The evaluator takes a fresh grade of the shipped resume, including a base fallback. Gate scores stay in the writing artifacts. Only frozen posting criteria carry over to evaluation. |

The reproducible wrong-bullet failure was an index-only edit whose citation could come from an undersold sibling in the same role. The numeric slot passed validation even though the proposed wording described another bullet. Binding the edit to a source fact before applying any permutation closes that path. The private SS&C incident remains unverified. The old 9 reworded / 16 blocked / 11 reverted counts alone cannot establish which reasons dominated. The matrix retains old and new line-level reasons and ranks their frequency for the selected postings in `summary.json`.

## Prices, cache and caps

For standard five-minute writes, USD is
`((uncached + 1.25 × cache_creation + 0.1 × cache_read) × input_rate + output × output_rate) / 1,000,000`.
Use all three input categories to select the context tier. Haiku floors are $0.10/$0.50 input/output per million through 100,000 input tokens and $0.50/$2.50 above it. Sonnet floors are $3/$15. Higher configured rates take precedence.

The provider counts the complete request before generation. It reserves the output ceiling, an input margin and, for cache-enabled requests, the full possible creation premium. A failed generation with uncertain billing retains its reservation. A settled `usage` event includes separate uncached, creation, read and output counts, prices, cache savings, tool, application stage and charge ID. Sum the signed `cache_savings_usd` to measure the benefit of hits after write premiums.

The cache admission rule looks for an identical tool/system prefix, optionally followed by profile or cited facts, voice samples and posting, seen within five minutes for the same store, scope and model. On a repeated prefix of at least 4,096 serialized bytes it counts the prefix with the SDK. It marks a single ephemeral breakpoint only at a measured 4,096 tokens or more (with a small allowance for a system-only counting placeholder). `stable_prefix_bytes` records the candidate size and `cache_prefix` records measured token counts. This is a conservative local threshold. Actual provider minimums, TTL and reuse on private workloads need measurement. A creation and one read cost 1.35 ordinary inputs for two uses. A cache write followed by zero reads loses its premium. Small prompts and one-off inputs usually get no breakpoint.

| Setting | Behavior |
| --- | --- |
| `CAREER_TAILOR_MODEL`, `CAREER_COVER_MODEL` | Resume and cover writer overrides, including their revision writers. |
| `CAREER_CHECK_MODEL`, `CAREER_RECHECK_MODEL` | Primary factual checker and independent high-risk checker. Each defaults to Haiku. They can be changed independently outside the matrix. |
| `CAREER_FINDER_MODEL` | Finder extraction, independent of the opportunity reasoning model. Defaults to Haiku. |
| `CAREER_RESUME_GATE`, `CAREER_RESUME_GATE_MARGIN` | Defaults are enabled and 2 additive points, rounding up the reported calibration MAE of about 1.4 points/document. A tailored resume must meet or exceed the margin. Use a nonnegative integer margin or set `CAREER_RESUME_GATE=0` to disable selection grading. |
| `CAREER_PROMPT_CACHE=0` | Disable cache admission for an operator comparison. |
| `CAREER_INPUT_USD_PER_MTOK`, `CAREER_OUTPUT_USD_PER_MTOK` | Operator rate floors. |
| `CAREER_ALLOW_LIVE`, `CAREER_RUN_CAP_USD`, `CAREER_TOTAL_CAP_USD`, `--cap-usd` | Explicit opt-in, per-run and shared ledger caps. The matrix uses one provider run per config/posting and one shared ledger for the invocation. |
| `CAREER_MODEL_PROVIDER` | Defaults to `anthropic`. The reserved `muse-ember` value raises before SDK initialization. Implementation, credentials, prices and benchmarking are pending. |

Five cold Haiku gates forecast **$0.0210** at 8,000 input and 1,800 output tokens per document and 3,500 input and 900 output per posting extraction. A five-posting repeat of the short all-Haiku fixture forecasts about **$0.065** for the matrix including writing. Private profile size and posting length affect the writing estimate. For five nonempty resume/letter pairs and their rendered bases, a separate evaluation forecasts **$0.0255** with frozen criteria. Selection scores do not enter the reported points per dollar. [Five-posting gate replay commands](rubric-evals.md#five-posting-haiku-tailoring-replay)

## Operator commands

From the repository root, set the three private paths to the operator’s actual directories. Use fresh output directories. The forecast-only matrix needs the saved data and inputs and runs without provider credentials. For the paid commands, supply the Anthropic key through the environment. The finder also requires the Tavily key. The dollar limits below are example authorizations for the operator to choose.

```sh
cd backend
RUN="$HOME/live-test/2026-11-20-v2"
INPUTS="$HOME/live-inputs"
OUT="$HOME/career-eval/ca12-cheap"
CONFIGS="haiku-all,haiku-write+sonnet-check,sonnet-write+haiku-check"

uv run python scripts/cost_matrix.py --run "$RUN" --inputs "$INPUTS" \
  --out "$OUT/forecast" --configs "$CONFIGS" --max-postings 5 --forecast-only

CAREER_ALLOW_LIVE=1 CAREER_RUN_CAP_USD=.50 CAREER_TOTAL_CAP_USD=3 \
  uv run python scripts/cost_matrix.py --run "$RUN" --inputs "$INPUTS" \
  --out "$OUT/matrix" --configs "$CONFIGS" --max-postings 5 --cap-usd 3

CAREER_ALLOW_LIVE=1 CAREER_RUN_CAP_USD=.25 CAREER_TOTAL_CAP_USD=.25 \
  uv run python scripts/rubric_eval.py grade --run "$OUT/matrix" --inputs "$INPUTS" \
  --out "$OUT/matrix-grades" --cap-usd .25

CAREER_ALLOW_LIVE=1 CAREER_RUN_CAP_USD=.50 CAREER_TOTAL_CAP_USD=.50 \
  uv run python scripts/eval_tailoring.py --batch-size 8 --cap-usd .50 --out "$OUT/claims"

CAREER_ALLOW_LIVE=1 CAREER_RUN_CAP_USD=.03 CAREER_TOTAL_CAP_USD=.06 \
  uv run python scripts/eval_feedback.py --cap-usd .06 --out "$OUT/feedback"

CAREER_ALLOW_LIVE=1 CAREER_RUN_CAP_USD=1 CAREER_TOTAL_CAP_USD=1 \
  uv run python scripts/live_test.py --stages finder --cap-usd 1 \
  --inputs "$INPUTS" --out "$OUT/finder"
```

Five repetitions of the synthetic profile’s forecast give about **$1.29 across all three configs**. The real matrix prints each projection before generation and refuses a forecast exceeding either cap. Forecasts use the saved posting length, serialized profile and voice lengths divided by three, half the editable lines changed, one resume revision, a cover draft, two sentence repairs and bounded review passes. Forecasts use ordinary input prices. A second full letter, format retries, tokenization differences and cache writes can change actual cost. The synthetic feedback preflight is **$0.0371** for three paid cases plus a local revert at Haiku floors. For the claim eval, 185 ordinary checks at 2,000 input / 350 output tokens and 90 independent checks at 1,200 / 200 would cost **$0.089** before batching or deterministic vetoes. For one finder query, one board and ten verified jobs, the live forecast is roughly **$0.02–0.03** with a small profile. Real query and board counts come from `targets.json`. A fresh finder run also forecasts import if a resume is supplied.

The matrix matches the input resume digest to the original scoped SQLite document. It reads the prior database through a read-only attachment and copies scoped facts, including their IDs and statuses, into a fresh ledger. It preserves posting slot numbers, instructions from saved forms when present and sample preferences. Each config directory contains `ingest.json` and `posting-NNN/{posting.json,requirements.json,resume.json,resume.txt,cover.json,cover.txt,diff.md,base-resume.txt,gate.json}`. Supply the matrix root to the rubric runner to compare all completed configs. It shares the independent rendered baseline across configs and grades their shipped resumes and letters. The matrix saves settled and held USD by application and tool even when interrupted during generation.

The grading output’s `rubric-report.md` joins each config’s mean and per-posting grades with its measured writing USD per application. Each source config’s `costs.json` breaks out settled and held amounts by stage. The matrix summary includes outstanding reservations in committed writing USD and reports their sum as `held_usd`. A failed gate call with uncertain billing can therefore appear in a completed application’s cost. Check empty or short letters, unmet limits, withheld claims and revert reasons before interpreting points per dollar. For the finder, read `costs.json.finder_usd_per_verified_job`. The denominator is unique verified identities in the checkpoint. For a fresh finder benchmark its numerator is the finder stage spend. Repeated finder or rejudge invocations on that ledger add spend, so use a fresh run for a single-pass comparison.

The remaining decisions require operator data. Does Haiku reject all fabrications on the bundled cases and private holdout? Does each private packet meet $0.10 with acceptable points, and does either Sonnet arm buy enough additional points? Do shortened excerpts preserve verified-job yield and all important requirements? Check one changed bullet against its original source ID, then compare the top baseline revert reasons with the new reasons.

## Chromium tests in the sandbox

The full offline suite reported 1,214 passed, 24 failed, seven setup errors and one operator-only live test deselected by the repository default. The sandbox run used a writable offline uv cache and a temporary selector-polling shim for FastAPI’s local TestClient. Chromium exited at launch with `sandbox_host_linux.cc:41 … Operation not permitted`. The full suite attempted these 31 parameterized cases.

**tests/test_applying_dom.py**

- `test_radio_verification_survives_replacement_and_shadow_dom`
- `test_follow_uncheck_is_idempotent`
- `test_upload_completion_polling_does_not_need_animation_frames`
- `test_hidden_country_dialog_does_not_hide_employer_form`
- `test_identical_city_options_select_and_verify_same_city`
- `test_attach_buttons_are_scoped_to_resume_or_cover_letter`
- `test_country_compact_display_requires_matching_flag_and_code`
- `test_observed_indices_survive_new_controls_inserted_before_field`
- `test_screening_options_are_read_without_selecting`
- `test_final_readback_preserves_duplicates_and_select_labels`
- `test_gem_visual_labels_are_read_without_guessing_from_position`
- `test_job_alert_signup_is_not_an_application_form`
- `test_apply_button_inside_open_shadow_root_is_observable`
- `test_ashby_yes_no_buttons_preserve_question_and_checked_answer`
- `test_native_radio_group_uses_question_and_exact_options`
- `test_visible_filename_with_upload_failure_is_not_success`
- `test_accessible_names_and_file_field_headings_are_preserved`
- `test_autocomplete_popup_does_not_hide_application_fields`
- `test_submit_button_is_not_relabelled_as_nearby_file_upload`

**tests/test_ats_filler.py**

- `test_selector_fill_and_verified_readback[airbnb]`
- `test_selector_fill_and_verified_readback[spotify]`
- `test_selector_fill_and_verified_readback[openai]`
- `test_workflow_binds_tailored_file_and_live_values_to_approval`

**tests/test_overhaul_qa.py**

- `test_signup_registration_requires_a_user_handoff`

**tests/test_application_tools.py**

- `test_paycom_apply_click_is_not_reported_as_progress`
- `test_adp_cookie_close_and_delayed_form_are_observable`
- `test_rippling_sms_group_is_required_and_post_validation_is_visible`
- `test_ashby_upload_filename_is_not_completion_while_pending`
- `test_brainverse_challenge_and_upload_failure_are_handoffs`
- `test_profile_fill_and_select_verify_actual_persisted_value`
- `test_signup_account_form_is_not_hidden_as_newsletter`
