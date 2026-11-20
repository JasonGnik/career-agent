# Live discovery and writing benchmark

Run this from `backend` on the operator's machine. The command creates a private Markdown report, JSON results, and a fresh SQLite ledger. A fresh benchmark spends against its own allowance. Repeating it in a different output directory authorizes another allowance. Use `--continue` to run another stage against the same ledger.

## Inputs and first run

Put the following in a private directory outside any Git checkout.

```text
inputs/
  resume.pdf          # or resume.docx
  cover-example.pdf   # zero or more cover-*.pdf
  targets.json        # optional
```

The PR3 importer keeps each recognized resume fact, its source quote and ID. The cover writer receives up to 2,000 characters of extracted style context per sample. These samples never enter the fact store. With an absent or unreadable resume the finder judges roles and locations alone. The report explains import problems and skips selection and downstream writing.

Supply `ANTHROPIC_API_KEY` and `TAVILY_API_KEY` through the operator environment. The script reads configuration from the environment only. It never prints keys. Both environment spending limits must be present, positive and finite. The CLI cap clamps both limits. This example authorizes up to $5 for the whole benchmark.

```sh
cd backend
export CAREER_ALLOW_LIVE=1 CAREER_RUN_CAP_USD=5 CAREER_TOTAL_CAP_USD=5
uv run python scripts/live_test.py \
  --inputs "$HOME/career-eval/inputs" --out "$HOME/career-eval/run-001" \
  --cap-usd 5 --max-postings 5
```

Open `run-001/report.md`. `--out` must be new or empty for a fresh benchmark. The script forces `CAREER_DATA_DIR` to `--out/data` and never opens the dev database. Inputs and output must be separate directories outside Git. Keep the entire output private, including prompts, source documents and traces. On disk the personal data stays in the input and output directories. Live Anthropic calls send qualification evidence and writing context, including voice samples when supplied. Tavily receives search terms and domain restrictions.

The defaults use Sonnet 4.6 (`claude-sonnet-4-6`) for search extraction and Haiku 5.5 (`claude-haiku-5-5`) for writing and judgments. Existing opportunity and writing model settings win, including PR4's per-section overrides. A different model outside those two requires explicit input and output prices per million tokens. The provider applies its existing model-specific floors, including $3 input and $15 output for Sonnet. Each call reserves its estimated maximum before generation. Search credits also consume the cap.

The built-in roles cover forward deployed engineering, solutions engineering, AI solutions engineering, AI implementation management, implementation consulting and AI technical project or program management. Locations default to Chicago and US remote. The board list includes AI companies and Chicago employers. To use a smaller search, supply your own `targets.json`. Omitted top-level fields inherit defaults. A supplied board map replaces the whole map.

```json
{
  "roles": ["solutions engineer"],
  "locations": ["Chicago, IL", "Remote (US)"],
  "boards": {
    "greenhouse": ["anthropic", "sproutsocial"],
    "lever": ["palantir"],
    "ashby": ["openai", "ramp"]
  }
}
```

## Stages and checkpoints

Stages run in the order below. List one or more space-separated names after `--stages`. The default requests all six. For example, run `--stages finder` first. Later use the same inputs and output with `--continue --stages select tailor gap`. The first selection fixes the posting set and its size. A continuation reuses completed stages and cannot raise the saved caps. Start a fresh output directory to compare changed materials or targets.

| Stage | Evidence saved |
| --- | --- |
| `ingest` | `ingest.json` contains PR3 observations, categories, errors, warnings and voice excerpts. Finder automatically imports the profile once if available. |
| `finder` | `finder.json` preserves the targets, queries, board results and failures, observations, verification method, identities and relevance judgments. |
| `select` | From a completed finder checkpoint, choose up to N verified postings scoring at least 2. Take the highest-scoring posting from each employer first, then fill by score. Canonical identity breaks ties. `select.json` and each `posting-NNN/posting.json` freeze those choices. |
| `tailor` | From the selection, call PR4's live resume and cover proposers and grounding checks. Each posting directory contains `resume.txt`, `cover.txt`, their JSON evidence and `diff.md`. Compare the base, proposed and final wording, including rejected rewrites, flags, moves and omissions. |
| `gap` | From the writing checkpoint, extract explicit requirements into a per-posting `requirements.json` before a second Haiku call judges each one against the imported facts and the exact final resume. Each posting's `gap.json` retains quotes and reasons. The top-level file totals the counts. |
| `costs` | `costs.json`, `trace.json`, `run.json` and `report.md` are written even on a budget stop. Use `--continue --stages costs` to rebuild the report without a provider call. |

After a budget stop, the script exits successfully with a **partial** report. An execution failure returns 1 and an invalid invocation returns 2. Unsettled reservations remain on the ledger. A stopped run can regenerate its costs report. It never automatically retries an uncertain paid call. Use the saved stage statuses to distinguish completed work from work that never ran.

## Reading the measurements

- **Found** counts postings returned by the app's Tavily search and model extraction across role × location queries, or board listings passing the title and location screen. The board screen allows the AI specialization to be assessed from the description. For US remote it looks for an explicit US location and a remote signal. A 404 or oversized board response appears as a source failure. Boards can change between runs.
- **Unique** counts canonical posting identities within each arm. **Duplicates** is found minus unique. **Overlap** counts identities present in both arms. The report keeps title, location, URL, source text and model reasoning available for human review. Tavily's earlier screening and extraction decisions are in the trace.
- **Real + open** means the employer's public ATS API listed that posting during this run. Supported Workday posting URLs are checked against their public job-detail API. Unavailable APIs, unsupported URL shapes and unresolved identifications stay unverified. A listing can close after the check.
- **LinkedIn identified** counts model-extracted individual job results from at most one Tavily public-index query. The harness never fetches, logs into or automates LinkedIn. A unique employer, title and location match to a public board can resolve a lead. The result records this inference. Only the employer posting can advance.
- **Judged** counts verified postings with a valid Haiku decision. **Relevant** counts scores of 2 (plausible fit) or 3 (direct fit). Score 1 means weak fit or uncertain geography and 0 means incompatible. The judge sees qualifications when available. Both arms share the decision for an overlapping identity. These are model assessments, and the JSON retains the reasons.
- **Coverage A** means the judge found no support in the available profile. A parser omission can produce this result. **B** means a cited fact supports the requirement and the final resume undersells or omits it. **C** means the final resume covers it. B and C require an existing fact ID and a verbatim fact quote. C also requires a verbatim resume quote. The extraction file flags duplicate or untraceable requirement quotes. A missing judgment, duplicate judgment or invalid citation counts as unverified. The judge extracts explicit requirements using PR4 keyword hints, so the total depends on which requirements it recognizes.
- **USD** sums provider-reported tokens at configured rates and Tavily credits at the app's PAYG-equivalent rate. **Held USD** is reserved for calls whose charge is uncertain. **Committed** is the sum of estimated and held USD against the total cap. The separate run cap applies to each provider run ID. A provider returning higher-than-reserved usage triggers a stop and the report retains the observed cost.
- Finder arm costs include search, extraction and relevance judgments. A shared judgment is split evenly between its arms. Public ATS reads carry no metered USD. Per-posting costs include resume, cover and gap calls. Finder spend divided by the number selected is shown separately so it is counted only once.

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

The harness performs public search, read-only ATS requests and local document generation. It has no browser, employer-form preparation, application submission, email, messaging or account-creation step.
