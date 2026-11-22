# Finder v1

Finder searches for a target number of new jobs using the criteria you enter in the web form or a private CLI settings file. Each search result points to a company board. Finder reads the employer's current list, checks each opening against your rules, and asks a model to judge only the survivors. A passing job reaches SQLite while its search branch is still running. At the end you see the ranked backlog and what each route cost.

## Try it offline

From the repository root, run the following in a shell. On the first run, copy the example to make your private settings file.

```sh
cd backend
cp -n criteria.example.yaml criteria.yaml
uv run python -m career_agent.finder run --criteria criteria.yaml --dry-run
```

The demo uses synthetic companies, search results, feeds and model replies. It uses the same filters, concurrent branches, database writes, ranking and reporting as a live run. It costs $0. The first run with the example settings can fill all 20 places. Each subsequent run can find only openings it has yet to save. The demo has its own persistent database under `.data/finder-demo`. The `CAREER_DATA_DIR` setting changes the parent directory.

To try feedback, use an ID from the printed table in place of `1`.

```sh
uv run python -m career_agent.finder mark 1 yes --note 'Matches the work I want' --status saved --dry-run
uv run python -m career_agent.finder eval --dry-run
```

## Using the UI

Create the gitignored `backend/.env` in your editor. Enter your provider keys and the agreed spending limits. This example uses the repository’s default Finder model and a $1 per-run limit. The total limit includes spend already recorded in this installation. Set the input and output rates to those for your model, in USD per million tokens.

```dotenv
CAREER_ALLOW_LIVE=1
CAREER_RUN_CAP_USD=1
CAREER_TOTAL_CAP_USD=5
CAREER_SEARCH_PROVIDER=tavily
ANTHROPIC_API_KEY=<your Anthropic key>
TAVILY_API_KEY=<your Tavily key>
CAREER_INPUT_USD_PER_MTOK=0.10
CAREER_OUTPUT_USD_PER_MTOK=0.50
```

From the repository root, start or restart the API, worker and web server together.

```sh
python3 scripts/dev.py
```

Open [Finder](http://127.0.0.1:3000/finder). The [API docs](http://127.0.0.1:8000/docs) include `GET /finder/status`, which reports readiness and the configured per-run cap. Finder defaults to $1 per run when the setting is blank. Process environment values take precedence over `backend/.env`, then the root `.env`, then local provider settings. Ctrl-C stops the stack.

1. **Your profile.** Upload a PDF, DOCX, TXT or Markdown resume, or choose **Paste text**. Select **Import resume**. This uses the existing profile extractor and can spend against your configured caps. The card shows the filename, import time and fact counts. Open **Facts used by the fit judge** to see the qualifications, including role titles, employers, dates, bullets, skills and education. Use **Replace resume** to change the active document.
2. **Search criteria.** Enter a target role, a city or **Include remote jobs**, and a positive target job count. Choose Greenhouse, Ashby or both. Lists accept one entry per line. **Find jobs** saves these criteria in the local database and queues the search. The button explains what's missing if the judge has no usable qualifications or the required criteria are empty.
3. **Finding jobs.** The step row follows title rewriting, search, ranking and completion. Each source chip counts jobs saved. The line below shows the latest activity. Open **Details** for total listings scanned, matching titles found, unreadable fit judgments, spend and cost per saved job. Refreshing resumes the active run from its SQLite events.
4. **Review.** The finished card shows listings scanned, judgments, new saves and estimated spend. With zero saves it shows the leading reasons. A feed warning counts distinct employer boards that never returned a successful read in this run. Each failed attempt records its route, board token and HTTP status or error in a `finder_feed_error` event. Each job card shows one opening. The fit score and one-line summary come from the model. Job details come from the posting. The checklist compares your frozen criteria with the evidence. A check indicates a match, an exclamation indicates a mismatch, and a question mark indicates missing evidence. Previously stored jobs without a checklist retain their original judgment.
5. **Yes** (Y) saves the opening for later. **Skip** (S) marks it skipped. Each choice records your label and advances to the next job. **New search** returns to the criteria card. A failed or budget-limited run reports the problem and keeps any openings already saved.

### Where the judge reads your profile

The file upload and pasted text both go to `POST /profile/import/resume`. The browser sends pasted text as `pasted-resume.txt`. The existing importer saves its cited observations in the **`profile_facts` table of `$CAREER_DATA_DIR/application.db`, under scope `local-candidate`**. The default path is `.data/application.db` under the repository root. An uploaded original stays in the local data directory. The most recent successful resume upload selects the document for Finder. Replacing it keeps older documents and their traces available locally. Usable qualifications from other sources in the same candidate profile, including user corrections, are also eligible. Conflicting or superseded observations stay in the local ledger.

`GET /finder/profile` shows the current file and counts of usable facts by category. Its disclosure and the judge share one selection of qualifications and source quotes. Identity fields stay private, and Finder removes email and phone details from qualification text. A resume containing only contact details leaves **Find jobs** disabled. Live search and the web resume import require live mode. The isolated CLI dry run works without a resume.

## Follow one job through the graph

Blue boxes run ordinary Python, purple boxes call the model, and green boxes hold source data or local records. Each feed records how many listings were scanned and how many titles matched. Decisions on matching jobs leave individual traces.

```mermaid
flowchart TD
    C["Saved UI criteria or private criteria.yaml"] --> V["Validate settings"]
    V --> W["Rewrite titles once"]
    W --> F["Create one branch per title and source: Greenhouse or Ashby"]
    F --> S["Search the route's ATS domains"]
    S --> B["Observed posting URL or board home"]
    B --> E["Read official employer feed"]
    E --> M["Match role, seed or rewritten title"]
    M -->|match| J["Normalize one JobRecord"]
    J --> D["Check identity and reserve a target slot"]
    D --> R["Check criteria and optional link"]
    R --> L["Judge fit, stretch or no"]
    UPL["Resume file or pasted text"] --> EXT["Extract cited resume facts"]
    EXT --> P["Scoped SQLite profile facts"]
    P --> L
    L -->|fit or stretch| A["Save immediately with unique keys"]
    A --> Q["SQLite backlog"]
    Q --> K["Rank and cap"]
    K --> T["Ranked table and route comparison"]
    T --> H["Run summary in SQLite"]
    Q --> U["User yes/no and note"]
    U --> G["Judge agreement"]
    classDef code fill:#deedff,stroke:#24598f,color:#10283f
    classDef model fill:#f2e2ff,stroke:#74428a,color:#391649
    classDef data fill:#dcf4e6,stroke:#387250,color:#183d28
    class V,F,S,E,M,J,D,R,A,K,T,G code
    class W,L,EXT model
    class C,B,P,Q,H,U,UPL data
```

| Box | Implementation, relative to `backend/src/career_agent/` |
| --- | --- |
| Criteria and source record | `finder/criteria.py` defines the fields and checks. `finder/yaml_config.py` reads the file. |
| Resume import and judge profile | `api.py` accepts the upload. `profile_model_import.py` extracts cited facts and `profile_facts.py` stores them. `finder/profile.py` selects and redacts the same facts for the card and the judge. |
| Title rewrite and fit judge | `finder/model.py` defines both prompts and validates both replies. `providers.py` gates and meters each live call. `profile_facts.py` and `relevance.py` select usable qualification facts and identify the passing tiers. |
| Branch creation, admission and stopping | `finder/graph.py` owns the thread pool, remaining places, per-branch work and trace events. |
| Search, board discovery, public feed and normalization | `finder/sources.py` connects the route to `tavily_search.py` and `employer_boards.py`. The existing `sources.py` reads Greenhouse feeds. |
| Identity and rules | `job_identity.py` identifies equivalent posting URLs. `finder/backlog.py` checks SQLite. `finder/criteria.py` uses the shared experience parser in `experience.py`. |
| Immediate save, rank, labels and agreement | `finder/backlog.py` owns the Finder table. `store.py` supplies the existing scoped database, event log and spending ledger. |
| Reports and demo | `finder/graph.py` builds the route summary. `finder/__main__.py` prints both tables and handles commands. `finder/demo.py` supplies the offline responses. |

### The exact fan-out lines

In `backend/src/career_agent/finder/graph.py:248` the branch list is built as follows.

```python
                branches = [Branch(self, title, source) for title, source in product(titles, active)]
                self.fan_out(branches)
```

- **248** pairs each title with each enabled, implemented source. Eight titles and two sources make 16 branches. Each branch keeps its own search iterator and counters.
- **249** passes that list to the dispatcher.

The dispatcher starts at `backend/src/career_agent/finder/graph.py:293`.

```python
    def fan_out(self, branches):
        remaining = branches
        with ThreadPoolExecutor(max_workers=min(12, len(branches))) as pool:
            while remaining and not self.admissions.stop.is_set():
                share = ceil((self.criteria.target_count - self.admissions.saved) / len(remaining))
                futures = [pool.submit(branch.advance, share) for branch in remaining]
                for future in futures:
                    future.result()
                remaining = [branch for branch in remaining if branch.stop_reason is None]
```

| Line | What it does |
| --- | --- |
| 293 | Defines the function that schedules branch work. |
| 294 | Starts with every branch eligible to search. |
| 295 | Opens a pool of up to 12 worker threads. While one waits for a feed, others can work. |
| 296 | Starts a round if any branches remain and the run can continue. |
| 297 | Divides the unfilled places among those branches and rounds up. |
| 298 | Gives each branch to a worker with its share. A future is a handle for that piece of work. |
| 299 | Visits each handle after all the work for this round has been submitted. |
| 300 | Waits for completion and surfaces unexpected errors. |
| 301 | Keeps branches that reached their share and can resume their iterator. If other routes run dry, the remaining branches get the unfilled places. |

A worker checks both the canonical posting URL and the normalized company. A Greenhouse tracking link and its hosted URL can identify the same opening. Company normalization folds case, punctuation, spaces and common legal suffixes. The public feeds often identify the employer by its board token. Unrelated board names for one corporate parent can still look like different employers.

Before judging, the worker reserves the company and one of the remaining places under a shared lock. If another opening at that company is under review, it waits. A rejection releases the company for a different opening. A successful database write releases the reservation and advances the count. Pending reservations plus saves can never exceed the target. A slow final judge therefore cannot trigger extra judge calls.

SQLite performs a second check in a write transaction. A unique posting key and a unique active-company index protect the backlog across simultaneous CLI processes. The pre-judge reservation belongs to one run, so two independent processes could both pay for a judgment while only one saves the job. Finder also checks submitted applications in the existing local tracker. Skipping a job keeps its posting identity in history and frees the company for another opening.

## Edit the criteria

`backend/criteria.example.yaml` is the shareable example. Git ignores files named `criteria.yaml`. The reader supports a flat YAML mapping, block lists, one-line lists, comments, quoted strings and JSON-style files. Copy the example's structure and quote a location containing a comma inside a one-line list, such as `["Chicago, IL"]`.

The UI starts with empty role and location lists. It saves changes under `finder_criteria` in local SQLite settings when you start a run. The CLI reads the YAML file you pass to `--criteria`.

| Field | Effect |
| --- | --- |
| `target_roles` | At least one role is required. Finder looks for matching words in employer titles, allowing punctuation and seniority prefixes. |
| `seed_titles` | Optional titles to help rewrite the search. Finder accepts roles, seeds and the 8–10 generated variants. If the rewrite fails, it searches the seeds, or the roles if the seeds are empty. |
| `locations` | Cities or areas for on-site and hybrid jobs. Enter at least one location or enable remote work. With an empty city list, only eligible remote jobs pass. |
| `remote_ok` | Includes remote openings when enabled. |
| `remote_regions` | Hiring regions for remote jobs. Defaults to `[US]`. An empty list accepts any region. Missing hiring geography stays unknown in the checklist. |
| `excluded_title_terms` | Rejects a title containing any listed word or phrase, including a seniority term. For example, `intern` excludes an internship and still allows “Internal”. |
| `max_years_required` | Rejects a stated mandatory minimum above this number. Preferred or uncertain experience goes to the judge. Leave blank to skip this screen. |
| `must_have_keywords` | Every phrase must appear in the title or description. |
| `dealbreakers` | Any matching phrase in the title, company, description or location rejects the job. |
| `salary_min` | Optional annual USD base pay floor. The judge flags a stated range entirely below it. Missing pay, incomparable units and overlapping ranges remain unknown. |
| `candidate_notes` | Optional context for the judge, such as preferred level or responsibilities. Resume facts supply evidence of qualifications. |
| `target_count` | Positive number of new good jobs to seek. Default 20. |
| `posted_within_days` | Maximum posting age in UTC days. A limit rejects missing, invalid and future publication dates. Leave blank to include undated openings. |
| `per_branch_search_budget` | Maximum basic Tavily requests per title and route. The UI and example allow two. Zero skips search. |
| `backlog_cap` | Maximum number of active jobs retained after ranking. Default 40. |
| `enabled_routes` | Choose one or both public feeds, `greenhouse_site_search` and `ashby_site_search`. The optional-source interface retains a disabled `mygreenhouse` placeholder. |
| `recency_bonus` | Maximum ranking points for freshness. Today's opening gets the full bonus, a 15-day-old opening half, and a posting at least 30 days old or undated gets zero. |
| `tavily_credit_usd` | Estimated USD per basic search credit for reservations and reporting. The example uses $0.008. |

The live feeds use the Greenhouse Job Board API at `boards-api.greenhouse.io` and Ashby's public posting API at `api.ashbyhq.com`. Search sees a title, public criteria refinements and the route's allowed domains. Each model call requests one named tool with a validated schema. Finder disables Haiku 5.5 thinking for these calls. Only the judge receives candidate qualification facts, identified by their local fact IDs. Its tier, score and reason are stored separately from the employer's posting, discovery URL and board.

Ranking uses the whole active backlog, so it can include jobs saved by previous criteria. New discovery uses the current file. When the cap is exceeded the lowest-ranked records become `skipped` and keep their judgments and feedback for evaluation. `new` and `saved` appear in the ranked table. A locally marked `applied` job continues to block new openings at its company.

## Read the route comparison

These illustrative counts show how the two sources contribute to an offline run. Scheduling can change which route claims a job first.

| Route | Scanned | Found | Unique | Passed filter | Fit | Stretch | Invalid | Good saved | LLM USD | Search USD | Held USD | USD/good |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| greenhouse_site_search | 36 | 36 | 17 | 8 | 5 | 3 | 0 | 8 | 0 | 0 | 0 | 0 |
| ashby_site_search | 34 | 34 | 9 | 4 | 1 | 3 | 0 | 4 | 0 | 0 | 0 | 0 |
| Overall | 70 | 70 | 26 | 12 | 6 | 6 | 0 | 12 | 0 | 0 | 0 | 0 |

The UI lists Greenhouse and Ashby. An older summary keeps its original overall spend and counts even if it included a retired source.

**Scanned** counts all rows in each feed read. **Found** counts rows with matching titles, including matches left unprocessed when another branch fills the target. The same board can appear in more than one branch. **Unique** counts rows admitted after identity and company checks. **Passed filter** counts the survivors of the deterministic rules and any requested link check. **Fit** and **stretch** count valid judgments. **Invalid** counts unreadable replies, replies cut off by the model’s output limit, and incomplete judgments. A valid verdict with an overlong reason, summary or checklist note still counts toward its tier. Finder shortens the prose and records `truncated: true` on the `finder_judge` event. The cost of each reply still counts toward spend. **Good saved** counts successful inserts. These are counts for this run. The ranked backlog can have a different size.

Cost per good job divides settled LLM and estimated search costs by new good jobs saved. For example, $0.02 of judging and one $0.008 credit for one save gives $0.028 per good job. A route with zero saves displays a dash. The overall row includes the shared rewrite once. A held reservation indicates uncertain billing and is shown separately. The paid provider's usage trace is the place to inspect an interrupted request.

The CLI prints the run ID. In `.data/application.db` (or the demo database), `finder_jobs` contains source observations, verdicts, statuses, feedback and notes. The `events` table contains `finder_rewrite`, branch start/stop, search, feed fetch, dedupe skips, filter rejects, judgments, saves, rank and the final `finder_summary`. A `finder_judge_invalid` event records the stop reason, validation problem and model call ID. The corresponding `model_response` preserves the structured verdict or available tier and score. Posting descriptions stay in job records. Use this query in a SQLite viewer with the printed ID.

```sql
SELECT kind, payload FROM events
WHERE run_id = 'replace-with-the-printed-id'
ORDER BY id;
```

## Run live with agreed caps

Use the existing repository provider setup for the Anthropic and Tavily keys, positive input/output token rates, and the agreed `CAREER_RUN_CAP_USD` and `CAREER_TOTAL_CAP_USD`. The per-run cap must fit within the total cap. The provider defaults `CAREER_FINDER_MODEL` to the repository's Haiku model. Finder reads the same local candidate profile and uses the same spending ledger as the other live entry points.

For a small first search, set `target_count` to 2, `per_branch_search_budget` to 1, and enable one route. After agreeing the caps, run this from `backend` to opt in for one invocation.

```sh
CAREER_ALLOW_LIVE=1 CAREER_SEARCH_PROVIDER=tavily \
  uv run python -m career_agent.finder run --criteria criteria.yaml --check-links
```

The optional `--check-links` makes a public HTTP request before judging and requires a successful response. It follows only redirects that preserve the posting identity on supported ATS hosts. Without the flag, the current official feed supplies the availability evidence. An HTTP success or a feed listing describes availability at the time of the check. A spending stop ends new work, retains committed rows, prints the partial summary and exits with status 2.

## Evaluate your labels

```sh
uv run python -m career_agent.finder mark 7 no --note 'Too much night work' --status skipped
uv run python -m career_agent.finder eval
```

Both commands work locally. Use `--dry-run` on both to select the demo store. The optional `--status` records your choice of `new`, `saved`, `skipped` or `applied`. The status is local bookkeeping. The yes/no label is a separate assessment of the recommendation.

Agreement is the percentage of labeled recommendations you marked yes. For example, two yes and one no give 66.7% agreement on three reviewed jobs. With zero labels the CLI reports that there are no reviews yet. Since the backlog contains fit/stretch judgments, this scaffold measures agreement on recommended openings. Measuring missed opportunities would require sampling rejected jobs for human labels.

## Implemented and planned

Finder v1 includes the Greenhouse and Ashby public routes, a pluggable `JobSource` protocol, a disabled MyGreenhouse placeholder, a fixed Python thread-pool graph, deterministic ranking, a dry run, local feedback, and inspectable SQLite traces and costs. A new adapter can implement `search(query, criteria, budget)` and register under its route name. The same branch admission, judgment and storage rules then apply.

MyGreenhouse discovery, Langfuse tracing, a separate model reranking pass and a Finder-to-applier handoff are later work.

For a small learning exercise, set the demo's `target_count` to 3, run it, label one result, and compare `finder_summary` with the agreement report. The first describes what the run found and spent. The second describes your review.
