# Live discovery and writing benchmark

Run this from `backend` on the operator's machine. The command creates a private Markdown report, JSON results, and a fresh SQLite ledger. A fresh benchmark spends against its own allowance. Repeating it in a different output directory authorizes another allowance. Use `--continue` to run another stage against the same ledger.

## Inputs and first run

Put the following in a private directory outside any Git checkout.

```text
inputs/
  resume.txt          # choose one resume.txt, resume.pdf or resume.docx
  cover-1.txt         # zero or more cover-*.txt or cover-*.pdf
  targets.json        # optional
```

Use UTF-8 for plain text. The PR3 importer keeps each recognized resume fact, its source quote and ID. The cover writer receives up to 2,000 characters of style context per sample. These samples never enter the fact store. With an absent or unreadable resume the finder uses the supplied targets and seniority preferences. The report explains import problems and skips selection and downstream writing.

The importer collapses layout whitespace within each extracted line. Source quotes refer to the stored extracted text, and the original attachment keeps its uploaded bytes. Rerunning `ingest` with the same file refreshes whitespace in older stored observations while preserving their IDs and review status.

Supply `ANTHROPIC_API_KEY` and `TAVILY_API_KEY` through the operator environment. The script reads configuration from the environment only. It never prints keys. Both environment spending limits must be present, positive and finite. The CLI cap clamps both limits, with a $5 benchmark ceiling. This example authorizes up to $5 for the whole benchmark.

```sh
cd backend
export CAREER_ALLOW_LIVE=1 CAREER_RUN_CAP_USD=5 CAREER_TOTAL_CAP_USD=5
uv run python scripts/live_test.py \
  --inputs "$HOME/career-eval/inputs" --out "$HOME/career-eval/run-001" \
  --cap-usd 5 --max-postings 5
```

Open `run-001/report.md`. `--out` must be new or empty for a fresh benchmark. The script forces `CAREER_DATA_DIR` to `--out/data` and never opens the dev database. Inputs and output must be separate directories outside Git. Keep the entire output private, including prompts, source documents and traces. On disk the personal data stays in the input and output directories. Live Anthropic calls send qualification evidence and writing context, including voice samples when supplied. Tavily receives search terms and domain restrictions.

Search extraction and the experimental LLM writer default to Sonnet 4.6 (`claude-sonnet-4-6`). The strict writer retains PR4’s Haiku 5.5 default and existing writing and section overrides. `CAREER_TAILOR_MODEL` overrides the LLM writer for both documents and, as before, PR4’s strict resume writer. The claim verifier and relevance/gap judges use Haiku 5.5. The blind quality judge always uses Sonnet 4.6. A different model outside those two requires explicit input and output prices per million tokens. The provider applies its existing model-specific floors, including $3 input and $15 output for Sonnet. Each call reserves its estimated maximum before generation. Search credits also consume the cap.

The built-in roles cover forward deployed engineering, solutions engineering, AI solutions engineering, AI implementation management, implementation consulting and AI technical project or program management. Locations default to Chicago and US remote. The board list includes AI companies and Chicago employers. To use a smaller search, supply your own `targets.json`. Omitted top-level fields inherit defaults. A supplied board map replaces the whole map.

```json
{
  "roles": ["solutions engineer"],
  "locations": ["Chicago, IL", "Remote (US)"],
  "candidate_level": "Early career, 1.5 years as a project manager plus founder projects, BS 2024",
  "exclude_levels": ["senior", "staff", "principal", "lead", "director", "manager of managers", "internship"],
  "boards": {
    "greenhouse": ["anthropic", "sproutsocial"],
    "lever": ["palantir"],
    "ashby": ["openai", "ramp"]
  }
}
```

`candidate_level` is optional free text. The example lists the default excluded levels. Supply an empty list to clear them. The relevance judge uses resume qualifications and the candidate description together. An opening clearly seeking an excluded level, or requiring far more years than the candidate has, gets a zero. The explanation cites the years requested when the posting specifies them.

## Stages and checkpoints

Stages run in the order below. A fresh run defaults to all eight. A bare `--continue` runs pending stages. Naming stages explicitly, such as `--continue --stages forms`, reruns those stages on the original ledger even if previously complete. Selecting `tailor` includes the paired comparison. Each posting keeps its numbered directory across selections. Changing the selected set marks writing, comparison and gap results pending for that set. The saved caps still apply.

| Stage | Evidence saved |
| --- | --- |
| `ingest` | `ingest.json` contains PR3 observations, categories, errors, warnings and voice excerpts. Finder automatically imports the profile once if available. |
| `finder` | `finder.json` preserves the targets, queries, board results and failures, observations, verification method, identities and relevance judgments. |
| `forms` | Inspect the public schema for **every verified relevant identity**, independently of selection. `forms.json` contains platform shares, normalized schemas, per-control decisions, evidence IDs and unanswerable required labels. |
| `select` | From a completed finder checkpoint, choose up to N verified postings scoring at least 2. Take the highest-scoring posting from each employer first, then fill by score. Canonical identity breaks ties. `select.json` and each `posting-NNN/posting.json` freeze those choices. |
| `tailor` | From the selection, call PR4's live resume and cover proposers and grounding checks. Each posting directory contains `resume.txt`, `cover.txt`, their JSON evidence and `diff.md`. Compare the base, proposed and final wording, including rejected rewrites, flags, moves and omissions. |
| `compare` | Use the saved strict outputs to build an independent cited resume and letter, verify every proposed line and run a blinded paired review. Each posting has `llm-resume.txt`, `llm-cover.txt`, their attempt JSON, `quality.json` and an expanded `diff.md`. |
| `gap` | From the writing checkpoint, extract explicit requirements into a per-posting `requirements.json` before a second Haiku call judges each one against the imported facts and the strict arm’s final resume. Each posting's `gap.json` retains quotes and reasons. The top-level file totals the counts. |
| `costs` | `costs.json`, `trace.json`, `run.json` and `report.md` are written even on a budget stop. Use `--continue --stages costs` to rebuild the report without a provider call. |

To recover missing relevance scores, use the same input and output directories as the original run.

```sh
uv run python scripts/live_test.py --inputs "$HOME/career-eval/inputs" \
  --out "$HOME/career-eval/run-001" --continue --rejudge
```

`--rejudge` runs only relevance scoring, using the verified postings, observations, targets and profile facts already saved. The forecast covers one Haiku call per verified identity missing a judgment. A second invocation after all verified postings have scores makes zero calls. The finder summaries, costs and report are rebuilt. The report flags newly relevant postings outside the saved form measurements. The trace records a `judge_reason_truncated` event when a judge explanation exceeds 800 characters.

For an existing finder run that now has a resume, add the documents and edit the seniority fields in `inputs/targets.json`. Run these commands from `backend` with the paths to the original directories.

```sh
uv run python scripts/live_test.py --inputs "$INPUTS" --out "$OUT" --continue --stages ingest
uv run python scripts/live_test.py --inputs "$INPUTS" --out "$OUT" --continue --rejudge-all
uv run python scripts/live_test.py --inputs "$INPUTS" --out "$OUT" --continue --stages forms select
```

`--rejudge-all` forecasts one Haiku call per verified identity. It uses current `ingest.json` facts, the seniority settings in `targets.json` and the saved discovery scope. If the targets file is absent, the saved seniority settings or their defaults apply. There are no search or board requests in this step. The first baseline stays in `finder.json` under `judgments_v1`. The report counts postings that fell below 2 and groups their reasons. A previous selection becomes pending. Only successfully rescored postings enter the new selection. Each explicit full rejudge incurs fresh scoring costs.

After a budget stop, the script exits successfully with a **partial** report. An execution failure returns 1 and an invalid invocation returns 2. Unsettled reservations remain on the ledger. A stopped run can regenerate its costs report. It never automatically retries an uncertain paid call. Use the saved stage statuses to distinguish completed work from work that never ran.

For a failed stage, look for the exception type and redacted diagnostic in the report’s **Stage failures** section or its `stage_failed` trace event.

## Projected spend

Before the first paid stage, and again before each later paid stage, the CLI prints the projected USD for **all remaining requested work** and the allowance left after settled charges and held reservations. If the projection exceeds the balance, the harness stops before that stage. The stage estimates and balance are saved in `run.json`, the trace and the Markdown report. Actual provider reservations continue to guard every request. For a smaller forecast, use fewer role/location combinations or select fewer postings.

The forecast uses the configured token rates with the provider’s model floors. Its workload assumptions are five verified results per query and per configured board, a 10,000-character posting until selection, one Tavily basic-search credit per query, fixed representative response lengths, and up to one revision plus re-verification per proposed line. Profile and sample lengths and the number of resume bullets influence prompt and verification estimates. After selection, the exact selected count and longest selected posting replace those planning assumptions. Actual search yield, token usage and revision counts can differ.

## Reading the three goals

**Goal 1 — Find matching jobs.** The report distinguishes Tavily ATS queries, the single LinkedIn identification query and each public board. The report shows relevance among judged identities and the confirmed relevant share of all unique identities. Unverified and unjudged volumes remain visible. The cost of a judgment on a shared posting is divided evenly among its distinct sources. Search and extraction belong to the originating query channel. Each overlap count refers to a distinct pair of sources. The scale table ranks the top five by relevant jobs per lookup and shows relevant jobs per metered dollar. A dash indicates an undefined ratio. `finder.json` preserves each observation and `goals.json` contains the per-source measurements and overlapping identities.

**Goal 2 — Apply seamlessly, dry run only.** Platform share uses all distinct found identities, including unverified ones. Full support uses all open, relevant jobs as its denominator, including unreadable schemas and unsupported platforms. For Greenhouse, Lever and Ashby the harness uses only GET and disables redirects. Ashby receives the existing public GraphQL read query encoded as GET. If a board rejects that method or returns an unavailable schema, the report records the failure. No POST fallback or browser is used. The harness drafts locally with active facts and the imported resume attachment. A voice sample cannot satisfy a cover-letter upload. Hidden controls are excluded. An answer must have evidence and clear the deterministic review flag. All visible fields and required controls get individual counts. Alternative controls for one required question form a group and one grounded alternative satisfies it. A successfully inspected form with visible controls and zero required groups satisfies that test. A hidden-only schema provides insufficient evidence of support. This measures local answerability, without employer validation, upload or submission.

**Goal 3 — Compare the writing.** The strict arm retains PR4’s proposer and grounding checks. The second arm starts from the original grounded resume lines and the same base letter sentences. It can reword role bullets using facts from that role and rewrite letter sentences using qualification evidence. Cover samples provide voice only. Each changed line must cite known fact IDs. A separate Haiku call sees that line and only its cited facts. It returns a span and reason for each claim. The harness checks that the spans cover the whole line in order, allowing differences in Unicode typography, case, punctuation and spacing around punctuation. A missing citation, incomplete check or unsupported claim keeps the original. The writer gets at most one revision of rejected lines per document, followed by the same checks. Attempt JSON and the diff record the proposed and retained wording.

Sonnet reviews the two finished document pairs under randomly assigned A/B labels, with the posting and candidate qualifications. The private `quality.json` records the mapping and four 1–5 ratings per arm, including a recruiter-preference estimate. Higher scores are better. The recommendation uses the equally weighted mean across dimensions and completed pairs. A tie or missing evidence is reported explicitly. The human reviewer makes the decision. Changed counts refer to reworded lines, blocked counts include lines later repaired, and reverted counts are lines still withheld after the final attempt. Arm spend includes verification. The independent judge has its own cost row.

**What I’d change** flags sources below 20% relevance among judged postings, the unconfirmed share of required-field coverage, a lower-scoring arm and the most expensive stages per selected posting. Space remains for the operator's own conclusions.

## Measurement details

- **Found** counts postings returned by the app's Tavily search and model extraction across role × location queries, or board listings passing the title and location screen. The board screen allows the AI specialization to be assessed from the description. For US remote it looks for an explicit US location and a remote signal. A 404 or oversized board response appears as a source failure. Boards can change between runs.
- **Unique** counts canonical posting identities within each arm. **Duplicates** is found minus unique. **Overlap** counts identities present in both arms. The report keeps title, location, URL, source text and model reasoning available for human review. Tavily's earlier screening and extraction decisions are in the trace.
- **Real + open** means the employer's public ATS API listed that posting during this run. Supported Workday posting URLs are checked against their public job-detail API. Unavailable APIs, unsupported URL shapes and unresolved identifications stay unverified. A listing can close after the check.
- **LinkedIn identified** counts model-extracted individual job results from at most one Tavily public-index query. The harness never fetches, logs into or automates LinkedIn. A unique employer, title and location match to a public board can resolve a lead. The result records this inference. Only the employer posting can advance.
- **Judged** counts verified postings with a valid Haiku decision. **Relevant** counts scores of 2 (plausible fit) or 3 (direct fit). Score 1 means weak fit or uncertain geography and 0 means incompatible. The judge sees qualifications when available. Both arms share the decision for an overlapping identity. These are model assessments, and the JSON retains the reasons.
- **Coverage A** means the judge found no support in the available profile. A parser omission can produce this result. **B** means a cited fact supports the requirement and the final resume undersells or omits it. **C** means the final resume covers it. B and C require an existing fact ID and a verbatim fact quote. C also requires a verbatim resume quote. The extraction file flags duplicate or untraceable requirement quotes. A missing judgment, duplicate judgment or invalid citation counts as unverified. The judge extracts explicit requirements using PR4 keyword hints, so the total depends on which requirements it recognizes.
- **USD** sums provider-reported tokens at configured rates and Tavily credits at the app's PAYG-equivalent rate. **Held USD** is reserved for calls whose charge is uncertain. **Committed** is the sum of estimated and held USD against the total cap. The separate run cap applies to each provider run ID. A provider returning higher-than-reserved usage triggers a stop and the report retains the observed cost.
- Finder arm costs include search, extraction and relevance judgments. Arm costs roll up the per-source allocation of shared judgments. Public ATS reads carry no metered USD. Per-posting costs include resume, cover and gap calls. Finder spend divided by the number selected is shown separately so it is counted only once.

For a manual check, choose one blocked rewrite in `diff.md`, look up its fact ID in `resume.json` and `ingest.json`, and compare the proposed wording with the source quote.

## Tests and execution boundary

```sh
# From backend, run the default offline suite.
uv run pytest -q

# Operator-only smoke run, using the same keys and explicit cap variables as above.
CAREER_LIVE_TESTS=1 CAREER_LIVE_INPUTS="$HOME/career-eval/inputs" \
  uv run pytest -q -m live tests/test_live_pipeline.py
```

The smoke test clamps the cap to $1 and selects at most one posting. Pytest stores its report under its private temporary directory. Keep that directory outside Git. The default suite excludes the live marker and uses synthetic materials and fake transports.

The harness performs public search, GET-only ATS inspection, local field drafting and document generation. Candidate answers stay local. It never launches a browser, fills an employer form, submits an application, sends a message or creates an account.
