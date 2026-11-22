# Grading resumes and letters

**Rubric.v3** reports two scores. **FIT** ranks jobs by the share of skill must-haves backed by active profile facts and reports logistics readiness separately. **DOCUMENT** grades a resume or letter on its fixed lines plus only the posting requirements, preferences and terms the profile can back up. Cover letters and resumes exclude eligibility and logistics, even when the candidate has an answer. The checked-in calibration labels are synthetic machine judgments. Agreement with them makes no claim about validity for employers or recruiters.

For a posting that requires SQL, NetSuite and travel, a profile with SQL evidence, no NetSuite evidence and an explicit travel answer has FIT **1/2** with **one logistics answer**. SQL adds four possible document points. With no preferences or key terms the resume can earn **32** points and the letter **26**. A writer who omits the backed SQL requirement earns zero on that line. Compare documents for the same posting, candidate and rubric.

## What earns points

| Resume item | Maximum | What to inspect and why it counts |
| --- | ---: | --- |
| Employer language | 4 | Supportable must-haves are stated in the employer’s terms. Literal searches and criterion-by-criterion reviews can surface these qualifications. |
| First bullet per role | 4 | Code checks whether a bullet matching a required criterion is first in each eligible role. Zero roles leading earns 0, some earns 2, all earns 4. |
| Quantified impact | 2 | Original numbers, units, populations and bounds stay attached to the correct outcome. |
| Verbs and scope | 2 | A rewrite preserves responsibility and duration. Changing “led months of preparation” to “prepared for” loses both. |
| Repeated bullet text | 1 | Code looks for the same bullet after normalizing case, markers, punctuation and whitespace. Repetition consumes space. |
| Repeated story | 1 | After exact duplicates are counted by code, the grader checks differently worded accounts for the same action and result. |
| Grounding | 3 | All candidate qualifications must follow from active profile facts for the correct role. Turning “during the campaign” into “caused by the campaign” loses the item. |
| Concision | 2 | One point each for a longest bullet of at most 35 words and at most two pages in the project’s standard rendering. A document needs an observable bullet to earn either point. |
| Parser-safe text | 2 | Code checks for a recognized qualification heading and signs of tables, columns, markup and decorative or control characters. |
| Official history | 3 | Code compares the ordered title, employer, start and end fields in dated role headers against the original. An unverified history receives zero. |
| Skills wording | 4 | The skills section names supported posting terms and avoids unsupported additions. |

| Cover item | Maximum | What to inspect and why it counts |
| --- | ---: | --- |
| Why this employer and role | 4 | The posting company or an explicitly supplied `company_aliases` entry must appear as a whole name, case-insensitively. The grader checks the actual addressee and whether a posted duty explains the candidate’s interest. Previous employers can appear in work stories. |
| Mapped stories | 4 | One or two supported stories connect an action or result to a leading requirement. Below 150 words, code caps this item at 2 of 4 points. |
| Voice | 4 | Compare register and sentence construction with the preferred samples, or with all samples when there is no preference. With no sample the result is zero and flagged. |
| Length | 4 | Count whitespace-delimited words. Award 4 for 250–400, 2 for 150–249 or 401–450, and 0 outside those bands. An employer’s explicit writing limit still governs the packet. |
| Filler | 2 | Substantive sentences contribute a reason, evidence or a next step. Interchangeable praise loses this item. |
| Close | 1 | The ending invites a discussion or gives another concrete next step. |
| Grounding | 3 | Every factual claim about the candidate has profile support. Employer details come from the posting. |

For `lead`, a match requires the same literal language in a quoted must-have, a document bullet and an experience bullet fact belonging to that role. Code accepts a posted key term, a single-word must-have, or an adjacent pair of content words in the must-have quote. It identifies the role by company and uses the title to resolve repeated employers. Roles without a verifiable match do not enter the fraction. With zero eligible roles the item earns zero. The verdict gives the matching bullet position and criterion ID. Semantic paraphrases and unfamiliar role layouts can be missed. The separate grounding item examines the entire claim.

The versioned files give every level, examples and research references. The weights, the length targets and the standard rendering are hypotheses for calibration. The parser test observes text structure. It cannot observe how an employer parsed an attachment. Official titles and dates outside the supported header grammar may need manual inspection. PDF and DOCX originals use extracted text. For a plain-text original, supply `--inputs` to preserve its original layout whitespace. [Rubric definitions](../evals/rubrics/README.md)

## Posting-specific criteria

Haiku extracts quoted must-haves, preferences and literal key terms from the description alone. Python then classifies eligibility gates from each name and quote. FIT records each clause’s original ID and supporting fact IDs in the posting’s `rubric.json`. Its skill fraction is null when the posting has no skill must-haves. A negative form answer counts as answered. Actual eligibility still depends on the answer.

For skills, the evidence check looks for distinctive terms in a usable fact’s value or source quote. Named tools use whole-term matches. Explicit experience minimums require a stated duration. This lexical check can miss synonyms, implicit experience and equivalent credentials. Inspect the cited facts for scope. A missing match leaves the clause out of both document denominators. The original IDs stay stable, so `must.2` can be the first scored posting item.

A backed must-have earns 0 for missing evidence in the document, 2 for implied or paraphrased evidence, and 4 when the bullet or letter sentence describes the work clearly in the employer’s terms. A Skills entry alone cannot establish a required activity. Each backed preference and literal key term is worth one point. If no posting criteria qualify, the maxima are 28 for a resume and 22 for a letter.

The posting cache includes the extraction edition and the SHA-256 of the exact description in its filename. V3 can read explicitly frozen name-and-quote clauses from earlier runs and classify them in Python. A file lock protects concurrent extractions. Set `CAREER_RUBRIC_CACHE` once to share the private cache across writer configurations, output directories and the live pipeline. The CLI also accepts `--cache`. With neither setting, the cache lives under the output directory. A raw comparison shares one extraction cache and reuses baseline judgments for matching posting, text and fact IDs. A mixed comparison can reuse a completed v3 baseline from the supplied grades. Comparing completed grades makes zero calls.

## Operator commands

From the project root, set `WORK` to the operator directory that contains `live-inputs` and `live-test`. Supply the Anthropic key through the environment. The following example authorizes at most $0.25 per fresh evaluation ledger. The CLI also requires both positive, finite environment caps, clamps to their minimum and the benchmark ceiling, and uses only environment configuration.

```sh
cd backend
export WORK=/workspace/career-agent
export CAREER_ALLOW_LIVE=1 CAREER_RUN_CAP_USD=0.25 CAREER_TOTAL_CAP_USD=0.25
export CAREER_RUBRIC_CACHE="$WORK/rubric-results/posting-cache"

uv run python scripts/rubric_eval.py calibrate \
  --out "$WORK/rubric-results/calibration" --cap-usd 0.25

uv run python scripts/rubric_eval.py grade \
  --run "$WORK/live-test/2026-11-20-v2" --inputs "$WORK/live-inputs" \
  --out "$WORK/rubric-results/v2" --cap-usd 0.25

uv run python scripts/rubric_eval.py compare \
  --before "$WORK/rubric-results/v2" --after "$WORK/rubric-results/v3" \
  --out "$WORK/rubric-results/comparison"
```

Run the same grade command with the new run path and a sibling `v3` output for the last command. To compare against an ungraded run directly, pass its run directory as `--after` and include `--inputs`, a fresh `--out`, and `--cap-usd`. The CLI also accepts two raw runs. It places newly graded copies under `before/` and `after/`. Use a private directory outside Git for each run, cache and report.

**Forecast at the Haiku floor.** The planning estimate assumes 8,000 input and 1,800 output tokens per document ($0.00170), and 3,500 input and 900 output tokens per uncached description ($0.00080). The 16-document calibration forecasts **$0.0272** for first attempts. At the same token assumptions one format retry adds $0.00170 for the affected document, or $0.0272 extra if all 16 require a retry. Five cold postings with four nonempty variants plus the original each forecast **$0.0465**. Two such raw runs with identical descriptions forecast **$0.0890** on a cold shared cache. Actual token counts, rates, long-context pricing and existing cache entries change the bill. The script prints its forecast and remaining allowance before generation. The provider separately counts tokens, reserves an upper bound, settles actual usage and traces each request.

The standalone CLI applies the run cap to the combined document and extraction charges for one invocation. The standalone ledger is `--out/data/application.db`. Its charges and events include run IDs for individual documents. An explicit repeated invocation grades the documents again on the original ledger and retains the lower saved cap. A new output directory has a separate allowance. Partial results retain completed item tables. Review held charges before retrying.

### Inspect resume writer changes

Use the five-posting Haiku replay below with fresh output names such as `matrix-writer` and `grade-writer` and the same private posting cache. Compare the weighted `terms`, `skills`, `lead` and individual `must.N` rows against the previous writer on each posting. Moving a must-have from implied to clear earns two more weighted points. Check the signed delta against the rendered base and the points per writing dollar in the matrix grade report. Trace one gained or lost criterion from the rendered resume to the corresponding attempt, requirement and source fact in `resume.json`. The separate claim-checker benchmark measures the 100% fabrication-rejection target. [Benchmark commands](live-test.md#claim-checker-benchmark)

## Grade a cost matrix

Pass the output root from `cost_matrix.py` to `grade`. Supply the same private inputs used to generate it. The matrix retains the profile facts and document identity, while the original resume comes from the inputs. With `OUT` set to the parent of the matrix directory, run this from `backend`.

```sh
CAREER_ALLOW_LIVE=1 CAREER_RUN_CAP_USD=.25 CAREER_TOTAL_CAP_USD=.25 \
  uv run python scripts/rubric_eval.py grade --run "$OUT/matrix" --inputs "$INPUTS" \
  --out "$OUT/matrix-grades" --cap-usd .25
```

Open `matrix-grades/rubric-report.md` for the config comparison. `rubric-matrix.json` contains the same numbers for analysis. Each config has its own subdirectory with the per-document grades, evidence and flags. Configs share a baseline grade when the posting and baseline text match. An identical shipment reuses the evaluation baseline’s model decisions and reruns the code checks. A changed shipment gets its own model grade. The per-posting table names the baseline and shows the signed resume point difference. For three configs and five postings with changed resumes and all letters present, the cold-cache forecast at the Haiku floor is **$0.0635** for 35 document grades and five posting extractions. This estimate uses ordinary input prices. Actual cache creation, cache hits, context length and response lengths affect settled spend.

The application score adds the shipped resume and cover letter points. Baseline grades appear separately. An omitted or missing output contributes zero earned points and keeps its possible points in the combined score. Its status appears beside the score so the operator can inspect deliberate omissions. Each config shows mean earned points, mean possible points and the arithmetic mean of individual posting percentages. **Points per writing dollar** divides mean earned application points by `summary.json`’s `mean_usd` for that config, including gate charges and any outstanding reservations. A zero-dollar cost gives an undefined ratio. A grading failure on either final document leaves that application and the config means and efficiency unscored. Grading spend is reported separately. Compare configs on the same postings. A config whose writing run stopped before producing its summary is listed as unfinished.

### Five-posting Haiku tailoring replay

The reported fair regrade on five private postings found resume deltas of −9, −6, −1, 0 and +8. With those exact scores the default two-point margin would keep four rendered bases. The margin rounds up the reported calibration mean absolute error of about 1.4 points per document. It is a decision rule. A repeat grade can differ, even for identical text.

For model-written packets, the grade follows the deterministic export guard and claim checks. Both grades use the same rendered, grounded base as their reference, the same posting criteria and the same qualification facts. The gate caches a completed base document grade with its item decisions under `resume-gate-bases/` inside the private posting cache. Share `CAREER_RUBRIC_CACHE` across replays to reuse this score. The default cache for packet builds lives beside the writing database. Its key covers candidate scope, posting identity and context, rendered base, evidence, model and weighted rubric. Simultaneous builds lock the entry. The entry retains the first completed base judgment while those inputs match. Identical proposal text reuses those model decisions and reruns the code checks. A provider failure, invalid margin, incomplete grade or unresolved item validation flag selects the base.

Each matrix posting records the selection, margin and available scores in `gate.json`. Review, cover drafting, `resume.txt` and attachments use the selected text. An owner-requested edit creates its own packet version. The build’s scores apply to the build version.

The evaluator takes frozen posting criteria from the gate and grades the base independently on the evaluation ledger. For an identical shipped resume it reuses that evaluation judgment and records `rubric_identical_skip`. The comparison ignores trailing line feeds and preserves internal whitespace and wording. The grader sorts facts by ID and serializes context with stable key order. For a test-retest measurement, pass `--force-regrade` to `rubric_eval.py grade` to budget and run each document call. The Python gate accepts `force_regrade=True` for the same measurement.

Run from the repository root. Set `WORK` to the private parent of `live-inputs` and `live-test`, provide the Anthropic key in the environment and choose fresh matrix and grade directories. Point the posting cache at the earlier fair regrade’s cache to share v3 extractions across runs.

```sh
cd backend
WORK=/workspace/career-agent
RUN="$WORK/live-test/2026-11-20-v2"
V3="$WORK/live-test/2026-11-21-v3"
export CAREER_ALLOW_LIVE=1 CAREER_RESUME_GATE=1 CAREER_RESUME_GATE_MARGIN=2
export CAREER_RUBRIC_CACHE="$V3/rubric-posting-cache"

CAREER_RUN_CAP_USD=.10 CAREER_TOTAL_CAP_USD=.50 uv run python scripts/cost_matrix.py \
  --run "$RUN" --inputs "$WORK/live-inputs" --out "$V3/matrix-gate" \
  --configs haiku-all --max-postings 5 --cap-usd .50

CAREER_RUN_CAP_USD=.10 CAREER_TOTAL_CAP_USD=.10 uv run python scripts/rubric_eval.py grade \
  --run "$V3/matrix-gate" --inputs "$WORK/live-inputs" --out "$V3/grade-gate" --cap-usd .10
```

**Forecast at Haiku floors.** Five cold gates add $0.0210 to writing for five description extractions and ten document grades. Five repetitions of the short synthetic application forecast about $0.065 for all writing including the gates. Run the matrix command with `--forecast-only` and a different fresh `--out` to obtain the forecast for the private inputs without generation. With frozen criteria, five changed resumes, five present letters and first-attempt responses, the independent evaluation forecasts $0.0255 for fifteen document grades. A missing denominator adds $0.0008 per extraction. Cache hits, response lengths, context tiers, format retries and citation repairs change actual spend. The matrix and evaluator each have their own capped ledger.

## Reading reports and comparisons

Open `rubric-report.md` for document totals and grading USD, then find the item that changed. Each row gives the raw level, weight, earned/possible, verdict, exact document quote, fact IDs, validation flags and, for posting-specific items, the employer quote. The posting extraction cost appears once per posting on a cold cache. Whole-ledger spend includes earlier attempts. `posting-NNN/rubric.json` contains the expanded criteria and machine-readable results.

For example, a positive must-have verdict with a quote absent from the document is reduced to **0/4** and flagged `invalid_document_quote`. A malformed or truncated tool response, missing/duplicate/unexpected item ID or out-of-scale level triggers one metered format retry on the same document trace. Two invalid replies mark that document incomplete. Reports show its spend and the run continues with the next document. Budget stops and uncertain provider charges still stop the run. An entirely empty letter is marked omitted and incurs no document call. A missing file is absent from the variant list. The `base-resume` baseline uses `base-resume.txt` or the grounded `base_lines` in an older `resume.json`, rendered with the same headings as the tailored export. If neither exists, `original-resume` uses the supplied input or stored original. The selected baseline supplies the comparison text for every resume item. Verdict prose longer than 450 characters is clipped and traced locally. Citation, scale, item coverage and token-stop validation still apply.

The live benchmark keeps its `compare` stage name. It grades the frozen selection with the same scorer and saves the item report alongside `report.md`. An older checkpoint can be regraded without rerunning the writers using `live_test.py --continue --stages compare` with the original input, output and cap arguments. Historical quality ratings have no conversion to points. The separate human run review now records one point for addressing the requested target and one for supporting every material claim, under `run-review.v1`.

The standalone comparison pairs posting identity and variant name, shows signed weighted-point differences and item-level changes, and identifies omissions and unpaired documents. The report shows each scoring edition and withholds point deltas across different editions. A changed description, scoring definition or original/evidence context prevents a numeric delta. Writing costs belong to the source run’s `costs.json`. Grading costs belong to the evaluation ledger. To assess a more expensive writer, compare its point change on the same postings with the change in writing spend.

## Calibration and uncertainty

The checked-in set has eight synthetic resumes and eight synthetic letters against two postings. It includes an untouched resume, a repeated bullet, a launch edit applied to the wrong employer’s field-guide bullet, lost leadership, inflated causality, a changed title, a 65-word letter, generic praise, a voice mismatch and good controls. Fixed posting criteria keep extraction variability out of the agreement measurement. The model never sees the expected levels, rationales or case names.

For existing private labels, retain labels only for backed non-logistics clauses, recheck the must-have levels, and set the top-level `version` to `rubric.v3`. For a private set, copy the structure of `evals/rubrics/calibration/set.json` outside Git. Each posting defines its description and quoted `must`, `nice` and `term` arrays. A profile contains the original text, relevant active qualification observations with `id`, `key`, `value`, `quote`, and `voice_samples`. Each case references a posting and profile, supplies a `resume` or `cover` document, and gives `expected[item_id] = [raw level, one-line rationale]` for every item. Dynamic IDs follow frozen array order beginning with `must.1`, `nice.1`, and `term.1`. Label the private originals and drafts before looking at predictions.

```sh
uv run python scripts/rubric_eval.py calibrate \
  --fixtures "$WORK/private-labels/set.json" \
  --out "$WORK/rubric-results/private-calibration" --cap-usd 0.25
```

The console prints the metrics. `calibration.json` retains labels, judgments, quotes, flags and spend. Exact agreement is the share of item levels matching the label. Within-one agreement allows an absolute difference of one raw level, so every binary decision qualifies. Binary Cohen’s kappa pools binary items and corrects observed agreement for chance. A degenerate marginal distribution gives `null`. Document MAE averages the absolute difference between predicted and labeled **weighted point totals**. The extra `model_exact_pct` excludes code items to expose model disagreement. The built-in set has 192 labeled decisions, including 48 code-scored decisions. `by_item` gives the graded and disagreement counts for each ID. `documents` counts completed grades. `incomplete_documents` reports exclusions. A metric with no eligible observations is null. The model-item metric includes the employer and length guards on model rows.

### Calibration evidence

The operator’s v1 Haiku run cost $0.015 for 16 documents and 192 items. Exact agreement was 83.3%, within-one agreement 94.8%, binary kappa 0.76, document MAE 3.56 points and model-item exact agreement 78.9%.

| Item | V1 disagreements | V2 check |
| --- | ---: | --- |
| Lead | 7 of 8 | The new position check matches all eight original point labels offline. Only one role per fixture has a literal must-have match. The rationales now identify that role. |
| Why | 4 | The wrong-employer letter earns zero even if the grader awards full credit. For the other three, a named posted duty and a concrete reason for interest suffice. |
| Grounding | 4 | Check past claims and self-endorsements against the correct role’s facts. A wrong addressee or missing invitation affects its own item. An unsupported transfer of ownership or claim of excellence fails grounding. |
| Must-have | 3 | Search the whole document against the quoted requirement. Equivalent audit and rollout work can qualify, and Skills can prove a named skill. A bare skill cannot establish an activity. |
| Examples | 3 | Credit the supported portions of mapped stories independently of an incorrect addressee or an added causal claim. The 65-word letter has one mapped story and now earns at most level 1. |
| Voice | 3 | Compare register and sentence construction to the preferred sample. One out-of-register sentence in otherwise consistent prose earns partial credit. |

The 65-word letter scored 21/25 in the live v1 run. Its **v2 synthetic label total is 20/28 (71.4%)**. A new Haiku run is needed to measure its v2 prediction. The eight synthetic resumes each render to one page with a longest bullet of 10–13 words. Boundary tests cover 35 and 36 words and a multipage export. These checks gave no reason to move the resume thresholds. V2 live agreement, transfer to private documents, employer aliases and paraphrases outside the fixtures, retry frequency, actual spend and hiring outcomes remain unverified. The under-150 cap and weights are editorial choices, including for postings requesting shorter answers.

**Provider slot for Muse Ember.** A future provider would need the same strict extraction and document-decision contracts, price-aware reservations and trace accounting. Its adapter, pricing and credentials are pending. Anthropic Haiku is the only configured rubric grader.
