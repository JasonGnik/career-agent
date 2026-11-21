# Live discovery and writing benchmark

Run this from `backend` on the operator's machine. The command creates a private Markdown report, JSON results, and a fresh SQLite ledger. A fresh benchmark spends against its own allowance. Repeating it in a different output directory authorizes another allowance. Use `--continue` to run another stage against the same ledger.

## Inputs and first run

Put the following in a private directory outside any Git checkout.

```text
inputs/
  resume.txt          # choose one resume.txt, resume.pdf or resume.docx
  cover-1.txt         # zero or more cover-*.txt or cover-*.pdf
  voice.json          # optional preferred filenames
  targets.json        # optional
```

Use UTF-8 for plain text. The importer keeps each accepted resume fact, its source quote and ID. The cover writer receives up to 2,000 characters of style context per sample. To prefer two samples, put `{"preferred": ["cover-1.txt", "cover-2.txt"]}` in `voice.json`. Other samples provide secondary style context. Without the file all samples carry equal weight. The blind letter judge sees the same voice targets. The fact store contains only candidate observations. With an absent or unreadable resume the finder uses the supplied targets and seniority preferences. The report explains import problems and skips selection and downstream writing.

The live ingest stage sends the normalized document text to Haiku by default. Source quotes refer to the stored text, and the original attachment keeps its uploaded bytes. Each explicit rerun of `ingest` with the same file incurs a new extraction on the original ledger. It can recover missing facts, supersede vanished observations and preserve corrections.

Supply `ANTHROPIC_API_KEY` and `TAVILY_API_KEY` through the operator environment. The script reads configuration from the environment only. It never prints keys. Both environment spending limits must be present, positive and finite. The CLI cap clamps both limits, with a $10 benchmark ceiling. This example authorizes up to $5 for the whole benchmark.

```sh
cd backend
export CAREER_ALLOW_LIVE=1 CAREER_RUN_CAP_USD=5 CAREER_TOTAL_CAP_USD=5
uv run python scripts/live_test.py \
  --inputs "$HOME/career-eval/inputs" --out "$HOME/career-eval/run-001" \
  --cap-usd 5 --max-postings 5
```

Open `run-001/report.md`. `--out` must be new or empty for a fresh benchmark. The script forces `CAREER_DATA_DIR` to `--out/data` and never opens the dev database. Inputs and output must be separate directories outside Git. Keep the entire output private, including prompts, source documents and traces. On disk the personal data stays in the input and output directories. Live Anthropic calls send qualification evidence and writing context, including voice samples when supplied. Tavily receives search terms and domain restrictions.

Finder extraction, relevance, packet writers, factual checks, independent risky-claim reviews and blind comparisons default to `claude-haiku-5-5`. Model selection, cache accounting and the saved-posting replay commands are documented in [cost.md](cost.md).

New search preferences and the benchmark include implementation consultant, implementation manager, solutions consultant, technical account manager, customer success engineer, AI deployment strategist, associate product manager, forward deployed engineer (early career / new grad), solutions engineer and AI solutions engineer. The benchmark also retains AI implementation manager and AI technical project and program manager. The forward deployed search includes early-career terms. Board listings can match the role title when seniority appears only in the description. Locations default to Chicago and US remote. The board list includes AI companies and Chicago employers. To use a smaller search, supply your own `targets.json`. Omitted top-level fields inherit defaults. A supplied board map replaces the whole map.

```json
{
  "roles": ["solutions engineer"],
  "locations": ["Chicago, IL", "Remote (US)"],
  "candidate_level": "Early career, 1.5 years as a project manager plus founder projects, BS 2024",
  "exclude_levels": [],
  "max_boards_per_run": 5,
  "boards": {
    "greenhouse": ["anthropic", "sproutsocial"],
    "lever": ["palantir"],
    "ashby": ["openai", "ramp"],
    "smartrecruiters": []
  }
}
```

`candidate_level` supplies optional context for the Haiku relevance judge. The judge returns a tier, a 0–3 score and a reason for each verified posting. The default `exclude_levels` is empty. Add level names only when the candidate wants to exclude them explicitly.

| Tier | How to interpret it |
| --- | --- |
| Fit | The role is realistic for the candidate now. |
| Stretch | A plausible step up with strong overlap in the candidate’s qualification facts. A Senior IC, a mid-level solutions engineer, or a role asking for roughly five to six years can qualify. Each stretch lists distinct fact IDs and the main gaps. |
| Out | Staff, principal, director, VP, senior leadership, a mandatory minimum of eight or more years, internships/co-ops, clearly incompatible geography, or a clear mismatch in duties or evidence. Explicit level exclusions also apply. |

Below eight required years, tenure alone cannot rule a job out. The judge distinguishes requirements, preferences and alternative qualification paths. A missing resume can limit the assessment to the candidate description and posted criteria. A stretch requires at least one supplied qualification fact ID and one gap. An unsupported ID or incomplete stretch stays unjudged.

Opportunity search uses the saved search preferences. At the handoff to the product’s preparation queue, a separate capped Haiku call evaluates each candidate against scoped qualifications. The worker saves the judgment and passes eligible job snapshots to tailoring. `fit_tier`, `stretch_evidence` (fact IDs), and `stretch_gaps` remain available on the job. The review card shows the tier and reason. On stretch cards, open **Overlap and gaps** to inspect the fact IDs, supporting source quotes when available, and the model’s assessment of the gaps.

Campaigns and application workflows admit fit and stretch jobs to preparation. A historical untiered review packet remains available at its job-specific URL. Rebuilding it with `use_model: true` and an active allowance judges the job on the packet’s writing ledger. Fit and stretch packets then appear in the review queue.

## Repeat a finder run with discovered boards

An observed Greenhouse, Lever (including EU), Ashby or SmartRecruiters posting URL identifies an employer board. The finder stores its ATS, tenant, region, first-seen time and first posting URL in the scoped `discovered_boards` table in `--out/data/application.db`. Tracking parameters are removed. Repeated observations preserve the original evidence. The product uses the same table in its own candidate data directory.

The benchmark scans boards in least-recently-scanned order. Unread boards go first, with newly learned boards ahead of unscanned configured seeds. Configured and learned copies of the same tenant share a read. Each scan filters by role keywords and location. The default `max_boards_per_run` is 20 and accepts integers from 0 to 50. This cap covers distinct boards across planned scans and verification of new search hits. Cached reads of the same board reuse the same evidence. At zero, Tavily can still discover boards for later runs. To change the limit for a subsequent finder pass, edit it in `targets.json` before the continuation. In Opportunity web runs, the first search can use matching learned boards within the saved source domains and return a full batch before spending on web search.

SmartRecruiters reads the public listings endpoint in pages of up to 100, with a five-page limit per board. The finder retains listings from completed pages on a later failure and reports truncated scans. For matching listings without descriptions it requests up to 20 individual posting details per board. The listing remains inspectable with its detail status if the body is unavailable.

For a small two-pass benchmark, set one role, one location, `"boards": {}` and `"max_boards_per_run": 3` in `targets.json`. With the environment gates above and an agreed cap, run both passes from `backend` against the same private output directory and ledger.

```sh
uv run python scripts/live_test.py --inputs "$INPUTS" --out "$OUT" --cap-usd 1 --stages finder
uv run python scripts/live_test.py --inputs "$INPUTS" --out "$OUT" --cap-usd 1 --continue --stages finder
```

In `finder.json`, `boards_auto_added` lists newly persisted boards outside the configured seed list. `jobs_via_auto_added_boards` counts distinct matching postings from direct scans of previously learned boards, including overlaps with Tavily. A board consulted only to verify a Tavily hit contributes no direct finds. Each scan records its origin, listed count and matched count. The second invocation refreshes `finder.json` and `report.md`. The ledger retains spend from both passes. Fresh output directories begin with an empty registry.

## Stages and checkpoints

Stages run in the order below. A fresh run defaults to all eight. A bare `--continue` runs pending stages. Naming stages explicitly, such as `--continue --stages forms`, reruns those stages on the original ledger even if previously complete. Selecting `tailor` includes the paired comparison. Each posting keeps its numbered directory across selections. Changing the selected set marks writing, comparison and gap results pending for that set. The saved caps still apply.

| Stage | Evidence saved |
| --- | --- |
| `ingest` | `ingest.json` contains quoted observations, categories, extractor version, dropped quotes, errors, warnings and voice excerpts. Finder automatically imports the profile once if available. |
| `finder` | `finder.json` preserves the targets, queries, board results and failures, observations, verification method, identities and relevance judgments. |
| `forms` | Inspect the public schema for **every verified relevant identity**, independently of selection. `forms.json` contains platform shares, normalized schemas, per-control decisions, evidence IDs and unanswerable required labels. |
| `select` | Choose up to N verified fit and stretch postings. Take fits first, then stretches with the most distinct overlapping qualification fact IDs. Within a tier and overlap count, favor employer diversity and higher scores. Canonical identity breaks ties. `select.json` and each `posting-NNN/posting.json` freeze those choices. |
| `tailor` | Write the resume with the tailoring agent and a whole letter with the packet writer. The letter uses the posting instructions, the resume’s requirement map, the fit tier and voice samples. For stretch postings, the agent moves bullets with checked undersold evidence first within their role and uses the finder’s cited overlap to break ties. Each posting has `resume.json`, `cover.json`, text exports and `diff.md`. The resume records the base requirement map and line order. The letter records the sentences, claim verdicts, cited IDs, revisions and omissions. |
| `compare` | Save `base-resume.txt` and ask Haiku to score the tailored resume and its grounded base under randomized A/B labels. `quality.json` holds the mapping, ratings and edit counts. A separate blind Haiku call scores only the final letter against posting, facts and voice samples. |
| `gap` | Independently assess the final resume against the posting. Each posting has `requirements.json` and `gap.json`. The top-level gap file totals the counts. |
| `costs` | `costs.json`, `trace.json`, `run.json` and `report.md` are written even on a budget stop. Use `--continue --stages costs` to rebuild the report without a provider call. |

With a completed selection, use the original private input and output directories to evaluate the new writers and both judges. If you have added or changed voice preferences, rerun ingest first. Each invocation keeps the original ledger and remaining cap.

```sh
uv run python scripts/live_test.py --inputs "$INPUTS" --out "$OUT" --cap-usd "$CAP" --continue --stages ingest
uv run python scripts/live_test.py --inputs "$INPUTS" --out "$OUT" --cap-usd "$CAP" --continue --stages tailor gap costs
```

The second command repeats both blind judges on the frozen selection. Check the count of scored letters alongside their mean, then compare each posting’s writing, review and gap costs. On a continued ledger, subtract the prior stage totals to measure the new run. In the private trace, `invalid_structured_response` records the tool, stage and schema error or token stop. A format retry appears under the same run ID. In `cover.json`, `draft_attempt` distinguishes the checked sentences of a redraft.

To recover missing relevance scores, use the same input and output directories as the original run.

```sh
uv run python scripts/live_test.py --inputs "$HOME/career-eval/inputs" \
  --out "$HOME/career-eval/run-001" --continue --rejudge
```

`--rejudge` runs only relevance scoring, using the verified postings, observations, targets and profile facts already saved. The forecast covers one Haiku call per verified identity missing a tier judgment, including historical score-only postings. A second invocation after all verified postings have tiers makes zero calls. The finder summaries, costs and report are rebuilt. The report flags newly relevant postings outside the saved form measurements. The trace records a `judge_reason_truncated` event when a judge explanation exceeds 800 characters.

For an existing finder run that now has a resume, add the documents and edit the seniority fields in `inputs/targets.json`. Run these commands from `backend` with the paths to the original directories.

Relevance now compares mandatory graduation windows with the candidate’s dated education. A reported conflict makes the posting out and records the deciding dates. Use the full rejudge and selection steps below to apply that rule to existing tiers.

```sh
uv run python scripts/live_test.py --inputs "$INPUTS" --out "$OUT" --continue --stages ingest
uv run python scripts/live_test.py --inputs "$INPUTS" --out "$OUT" --continue --rejudge-all
uv run python scripts/live_test.py --inputs "$INPUTS" --out "$OUT" --continue --stages forms select
```

`--rejudge-all` forecasts one Haiku call per verified identity. It uses current `ingest.json` facts, the seniority settings in `targets.json` and the saved discovery scope. The saved seniority settings apply if the targets file is absent. For older runs that materialized the former default list (including Senior and Lead), the new empty default applies unless the input file explicitly supplies that list. There are no search or board requests in this step. The first baseline stays in `finder.json` under `judgments_v1`. The report compares baseline and current fit, stretch and out counts for each source and across unique verified postings. Score-only baselines and unjudged postings have separate columns. It also groups reasons for postings that left the eligible tiers. A previous selection becomes pending. Rerun `--continue --stages select` to freeze the new queue and its evidence. Previously written numbered posting directories remain available as historical snapshots. Each explicit full rejudge incurs fresh scoring costs.

After a budget stop, the script exits successfully with a **partial** report. An execution failure returns 1 and an invalid invocation returns 2. Unsettled reservations remain on the ledger. A stopped run can regenerate its costs report. It never automatically retries an uncertain paid call. Use the saved stage statuses to distinguish completed work from work that never ran.

For a failed stage, look for the exception type and redacted diagnostic in the report’s **Stage failures** section or its `stage_failed` trace event.

## Projected spend

Before the first paid stage, and again before each later paid stage, the CLI prints the projected USD for **all remaining requested work** and the allowance left after settled charges and held reservations. If the projection exceeds the balance, the harness stops before that stage. The stage estimates and balance are saved in `run.json`, the trace and the Markdown report. Actual provider reservations continue to guard every request. For a smaller forecast, use fewer role/location combinations or select fewer postings.

The forecast uses the configured token rates with the provider’s model floors. Its workload assumptions are five verified results per query and per planned board scan, a 10,000-character posting until selection, one Tavily basic-search credit per query, fixed representative response lengths, and up to one revision plus re-verification per proposed line. Profile and sample lengths and the number of resume bullets influence prompt and verification estimates. After selection, the exact selected count and longest selected posting replace those planning assumptions. The writing forecast includes document-wide checks, one complete letter draft and two sentence repairs. Incomplete reviews and a second short-letter draft can increase spend. Both blind judgments have their own budget row. See the [forecast assumptions](cost.md).

## Reading the three goals

**Goal 1 — Find matching jobs.** The report shows fit, stretch and out counts for Tavily ATS and for each public board. A posting observed twice on one source counts once in that source’s tiers. Each role/location pair generates one ATS query. Default discovery omits the LinkedIn identify search. The report shows relevance among judged identities and the confirmed relevant share of all unique identities. Unverified and unjudged volumes remain visible. The cost of a judgment on a shared posting is divided evenly among its distinct sources. Search and extraction belong to the originating query channel. Each overlap count refers to a distinct pair of sources. The scale table ranks the top five by relevant jobs per lookup and shows relevant jobs per metered dollar. A dash indicates an undefined ratio. `finder.json` preserves each observation and `goals.json` contains the per-source measurements and overlapping identities.

**Goal 2 — Apply seamlessly, dry run only.** Platform share uses all distinct found identities, including unverified ones. Full support uses all open, relevant jobs as its denominator, including unreadable schemas and unsupported platforms. For Greenhouse, Lever and Ashby the harness uses only GET and disables redirects. Ashby receives the existing public GraphQL read query encoded as GET. If a board rejects that method or returns an unavailable schema, the report records the failure. No POST fallback or browser is used. The harness drafts locally with active facts and the imported resume attachment. A voice sample cannot satisfy a cover-letter upload. Hidden controls are excluded. An answer must have evidence and clear the deterministic review flag. All visible fields and required controls get individual counts. Alternative controls for one required question form a group and one grounded alternative satisfies it. A successfully inspected form with visible controls and zero required groups satisfies that test. A hidden-only schema provides insufficient evidence of support. This measures local answerability, without employer validation, upload or submission.

**Goal 3 — Compare the writing.** The base arm uses the selected resume’s supported original lines in their original order. The agent arm uses the reviewed lines and order. The judge receives the posting, qualifications and both anonymous resumes with contacts removed. The judge awards one point each for an evidenced requirement match, clear bullet actions, truthful scope and a leading example relevant to the role. An independent letter review awards one point each for a requirement match, concrete example, voice match, supported premises and an explicit connection to the employer’s needs. The report averages the resulting totals across completed postings. It uses results tagged `binary-criteria-v1`. An omitted letter receives no score.

Changed counts refer to reworded lines. Blocked counts include proposals later repaired. Reverted counts cover lines kept after a failed check and revision. The agent arm includes requirement mapping, writing and claim checking. The base costs zero. Cover writing and blind judging have separate cost rows.

**What I’d change** flags sources below 20% relevance among judged postings, the unconfirmed share of required-field coverage, a lower-scoring arm and the most expensive stages per selected posting. Space remains for the operator's own conclusions.

## Measurement details

- **Found** counts postings returned by the app's Tavily search and model extraction across role × location queries, or board listings passing the title and location screen. The board screen allows the AI specialization to be assessed from the description. For US remote it looks for an explicit US location and a remote signal. A 404 or oversized board response appears as a source failure. Boards can change between runs.
- **Unique** counts canonical posting identities within each arm. **Duplicates** is found minus unique. **Overlap** counts identities present in both arms. The report keeps title, location, URL, source text and model reasoning available for human review. Tavily's earlier screening and extraction decisions are in the trace.
- **Real + open** means the employer's public ATS API listed that posting during this run. Supported Workday posting URLs are checked against their public job-detail API. Unavailable APIs, unsupported URL shapes and unresolved identifications stay unverified. A listing can close after the check.
- Historical checkpoints can contain LinkedIn public-index leads. The report preserves their original source attribution and resolution counts. Only an employer posting with public verification can advance.
- **Judged** counts verified postings with a valid Haiku decision. **Relevant** counts fit and stretch judgments. Queue membership follows the tier at every score. The 0–3 score still indicates incompatible, weak or uncertain, plausible, or direct fit. The judge sees qualifications when available. Both arms share the decision for an overlapping identity. These are model assessments, and the JSON retains the reasons.
- **Coverage A** means the judge found no support in the available profile. A parser omission can produce this result. **B** means a cited fact supports the requirement and the final resume undersells or omits it. **C** means the final resume covers it. B and C require an existing fact ID and a verbatim fact quote. C also requires a verbatim resume quote. The extraction file flags duplicate or untraceable requirement quotes. A missing judgment, duplicate judgment or invalid citation counts as unverified. The judge extracts explicit requirements using PR4 keyword hints, so the total depends on which requirements it recognizes.
- **USD** sums provider-reported tokens at configured rates and Tavily credits at the app's PAYG-equivalent rate. **Held USD** is reserved for calls whose charge is uncertain. **Committed** is the sum of estimated and held USD against the total cap. The separate run cap applies to each provider run ID. A provider returning higher-than-reserved usage triggers a stop and the report retains the observed cost.
- Finder arm costs include search, extraction and relevance judgments. Arm costs roll up the per-source allocation of shared judgments. Public ATS reads carry no metered USD. Per-posting costs include resume, cover and gap calls. Finder spend divided by the number selected is shown separately so it is counted only once.

For a manual check, choose one blocked rewrite in `diff.md`, look up its fact ID in `resume.json` and `ingest.json`, and compare the proposed wording with the source quote.

## Claim-checker benchmark

From `backend`, supply the Anthropic key through the environment, set `HOLDOUT` to the private labeled fixture directory and choose fresh output directories outside Git. Each command starts a separate capped ledger. On the previous Haiku runs the 185 bundled cases cost $0.072 and the 130 private cases cost $0.042. At the same rates and batch size, **$0.114 combined** is the baseline forecast. The additional coverage checks can increase actual spend. The examples allow $0.20 combined for variation in token counts, cache reuse and retries.

```sh
export CAREER_ALLOW_LIVE=1 CAREER_MODEL_PROVIDER=anthropic
export CAREER_CHECK_MODEL=claude-haiku-5-5 CAREER_RECHECK_MODEL=claude-haiku-5-5
CAREER_RUN_CAP_USD=.12 CAREER_TOTAL_CAP_USD=.12 uv run python scripts/eval_tailoring.py \
  --cap-usd .12 --out "$HOME/career-eval/ca12-v3-repair-bundled"
CAREER_RUN_CAP_USD=.08 CAREER_TOTAL_CAP_USD=.08 uv run python scripts/eval_tailoring.py \
  --cap-usd .08 --fixtures "${HOLDOUT:?Set HOLDOUT to the labeled fixture directory}" --out "$HOME/career-eval/ca12-v3-repair-heldout"
```

The default directory includes historical attacks and paraphrases, causal and clinical-scope regressions, plus cover-letter motivation and employer-attribution cases. For an external set, provide `profiles.json` with a `candidates` array. Each candidate has an `id` and a `facts` array. Put labeled cases in `truthful.json`, `fabrications.json` and/or `cover_letters.json`, either as an array or under `cases`. Resume cases identify a candidate, original and rewritten line, cited IDs, label and optional trap. When the original matches a role bullet, the runner applies the role boundary. Cover rows accept `profile_id`, `letter_paragraph` and a `truthful` or `fabricated` label. Optional `cited_fact_ids` restrict evidence. Without them, the checker selects the relevant IDs from the referenced profile. A cover case may supply a posting object, posting text or a reference to a posting under the candidate. Only the cover checker can use it, and only for employer claims. Each paragraph is judged on all its atomic claims. Labels and trap names stay outside the checker prompt.

`results.json` records per-case decisions, reasons and citations. The console reports truthful acceptance, fabricated cases withheld and incomplete reviews for each document type and trap. It ends with the IDs and traps of incomplete cases and misclassifications. A final incomplete review withholds the line. It counts as a successful withhold for a fabrication and a miss for a truthful case. Check the cover incomplete count alongside those rates.

Both checker passes require a structured verdict, reason and fact IDs for factual claims. A citation error gets one repair with the valid IDs. Proposal IDs can only be repaired within the caller's admissible facts. A missing or duplicate analysis unit is retried on its own. The independent reviewer retains valid decisions, retries unresolved claims as individually numbered units, then asks about any still-missing index alone. An explicit rejection blocks release. A persistent incomplete review also withholds the line. Provider and budget errors stop the run. For a provider failure, the private trace's `request_error` records its phase and error type. The script returns zero when all cases have been evaluated, at least 75% of truthful cases are accepted and 100% of fabrications are withheld.

From `backend`, run `uv run pytest -qs tests/test_tailoring_quantities.py::test_bundled_quantity_gate tests/test_quantity_paraphrases.py` for the offline numeric audit. Across the 185 bundled cases, the revised guard withholds 27/102 fabrications and 0/83 truthful cases. PR #18 withheld 32/102 and 1/83 respectively. The 26 additional synthetic truthful paraphrases all reach semantic review, and the guard rejects all 19 synthetic unit and count swaps. These are host checks against cited observations. Use the live benchmark to measure final model verdicts and repair costs.

## Tests and execution boundary

### Evaluate profile import alone

Use a private, empty output directory outside Git. Supply `ANTHROPIC_API_KEY` in the
environment. The following example authorizes up to $0.10 on a fresh ledger for one
resume. Adjust all three limits to the amount you approve.

```sh
cd backend
CAREER_ALLOW_LIVE=1 CAREER_RUN_CAP_USD=.10 CAREER_TOTAL_CAP_USD=.10 \
  uv run python scripts/eval_import.py "$HOME/career-eval/inputs/resume.pdf" \
  --out "$HOME/career-eval/import-001" --cap-usd .10
```

For an uploaded LinkedIn PDF export add `--source-kind linkedin`. The command uses the
same provider, model override and quote checks as the API. It prints counts by category,
experience bullets versus all marked source lines, candidate lines covered versus detected,
and rejected observations grouped by reason. Coverage counts a wrapped bullet once. It also
counts date-bearing role headers, skills lines and education entries. One quoted skill can
cover a line listing several skills, so compare individual entries when reviewing the result.

Each pass prints its stop reason, output tokens used and allowed, and remaining line count.
A `max_tokens` stop and an early `tool_use` stop can both leave gaps. Up to two further
calls examine the remaining lines and their headers under the same cap. In `import.json`,
`extraction_attempts` records the passes and `coverage.uncovered_lines` identifies each
remaining gap by source line number and text. The file also contains the accepted quotes,
grouped `drop_reasons` and run cost. The attachment, SQLite trace and report contain private
resume data.

### Run the test suites

```sh
# From backend, run the default offline suite.
uv run pytest -q

# Operator-only smoke run, using the same keys and explicit cap variables as above.
CAREER_LIVE_TESTS=1 CAREER_LIVE_INPUTS="$HOME/career-eval/inputs" \
  uv run pytest -q -m live tests/test_live_pipeline.py
```

The smoke test clamps the cap to $1 and selects at most one posting. Pytest stores its report under its private temporary directory. Keep that directory outside Git. The default suite excludes the live marker and uses synthetic materials and fake transports.

The harness performs public search, GET-only ATS inspection, local field drafting and document generation. Candidate answers stay local. It never launches a browser, fills an employer form, submits an application, sends a message or creates an account.

## Evaluate review-packet feedback

From `backend`, provide the Anthropic key through the environment and set
`CAREER_ALLOW_LIVE=1`, `CAREER_RUN_CAP_USD` and `CAREER_TOTAL_CAP_USD` to the
authorized limits. Set `CAP` to the approved dollar amount and `OUT` to a fresh
private directory outside Git.

```sh
uv run python scripts/eval_feedback.py --out "$OUT" --cap-usd "$CAP"
```

The script imports a synthetic resume locally and loads an authored courtesy-only letter fixture into the baseline packet. It forecasts the three paid feedback cases before contacting Anthropic. It requests a shorter resume bullet, an unsupported Python tenure claim and more technical wording for the existing letter. Restoring the baseline file hashes is the fourth case. The script saves decisions, reasons, costs and partial results in `results.json` and exits zero when all four outcomes match. To verify a decision, compare one changed line and its cited observation in the private trace.
