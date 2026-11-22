# Finder v1

Finder takes a criteria file and a target number of new jobs. Each search result points to a company board. Finder reads the employer's current list, checks each opening against your rules, and asks a model to judge only the survivors. A passing job reaches SQLite while its search branch is still running. At the end you see the ranked backlog and what each route cost.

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

From the repository root, start FastAPI, the queue worker, and Next.js together.

```sh
python3 scripts/dev.py
```

Open **Finder** in the home page navigation or go directly to [the Finder page](http://127.0.0.1:3000/finder). The API is available at [the local API docs](http://127.0.0.1:8000/docs). Ctrl-C stops all three processes.

1. Expand **Search criteria**, edit your roles and preferences, then choose **Save criteria**. Enter each title or location on its own line. The UI starts with the example and stores edits in the local candidate’s SQLite settings under `CAREER_DATA_DIR` (default `.data`). The CLI still reads whichever YAML file you pass.
2. Keep **Dry run** selected and choose **Run demo** for synthetic results at zero cost. To use the configured providers, clear the toggle and choose **Run live search** after setting the caps described below. Each queued run keeps a snapshot of the saved criteria. A queued run needs the worker process to advance.
3. Follow the lines from **Criteria** to **Query rewrite**. The rewrite shows the titles used for this run. Each route then has a lane with one branch per title. Scroll a lane to see its branches. Each branch counts postings found, duplicates, filter rejections, judgments and saves. A pending branch has yet to start. An active branch pulses. **Share met** means the branch is waiting for the next round. A check marks a completed step. Reduced-motion settings turn off the pulse. A stopped or failed node shows its reason, such as reaching the target or exhausting the search budget.
4. **Activity** shows the latest 50 posting decisions, newest first. Each entry names the route, search title, employer and posting title. A rejection explains the rule, a judgment gives the tier and score, and **Saved #3** means the third opening saved in this run. **Rank** counts the jobs retained in the ranked backlog after applying its cap. This can include jobs from earlier runs. The route comparison below the graph reports costs and saves for this run, with the shared rewrite counted once in the overall row.
5. Choose **View ranked jobs** in the Backlog node to jump to the cards. Each card separates the employer posting from the model judgment. **Yes** marks the job saved for a future applier and **No** marks it skipped. Both record a label for the CLI agreement report. The demo and live modes each share a backlog with the corresponding CLI mode.

While a run is active, the page checks for new events about once a second. It sends the last event ID and stops polling after it reads the final page of a finished run. Refreshing restores the latest UI run in the selected mode from SQLite. The event feed carries job identifiers and decisions. Posting descriptions stay in the local job records.

The demo waits 600 milliseconds per simulated rewrite, search, feed read or judgment so you can watch the workers progress. To change the pace, start the local stack with `CAREER_FINDER_DEMO_DELAY_MS=250 python3 scripts/dev.py`. Set the value to `0` for immediate simulated responses. Offline tests use zero delay.

## Follow one job through the graph

Blue boxes run ordinary Python, purple boxes call the model, and green boxes hold source data or local records. A decision that ends a job's path leaves a reason in the local trace.

```mermaid
flowchart TD
    C["Private criteria.yaml"] --> V["Validate settings"]
    V --> W["Rewrite titles once"]
    W --> F["Create one branch per title and enabled route"]
    F --> S["Search the route's ATS domains"]
    S --> B["Observed posting URL or board home"]
    B --> E["Read official employer feed"]
    E --> J["Normalize one JobRecord"]
    J --> D["Check identity and reserve a target slot"]
    D --> R["Check criteria and optional link"]
    R --> L["Judge fit, stretch or no"]
    P["Scoped profile facts"] --> L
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
    class V,F,S,E,J,D,R,A,K,T,G code
    class W,L model
    class C,B,P,Q,H,U data
```

| Box | Implementation, relative to `backend/src/career_agent/` |
| --- | --- |
| Criteria and source record | `finder/criteria.py` defines the fields and checks. `finder/yaml_config.py` reads the file. |
| Title rewrite and fit judge | `finder/model.py` defines both prompts and validates both replies. `providers.py` gates and meters each live call. `profile_facts.py` and `relevance.py` select usable qualification facts and identify the passing tiers. |
| Branch creation, admission and stopping | `finder/graph.py` owns the thread pool, remaining places, per-branch work and trace events. |
| Search, board discovery, public feed and normalization | `finder/sources.py` connects the route to `tavily_search.py` and `employer_boards.py`. The existing `sources.py` reads Greenhouse feeds. |
| Identity and rules | `job_identity.py` identifies equivalent posting URLs. `finder/backlog.py` checks SQLite. `finder/criteria.py` uses the shared experience parser in `experience.py`. |
| Immediate save, rank, labels and agreement | `finder/backlog.py` owns the Finder table. `store.py` supplies the existing scoped database, event log and spending ledger. |
| Reports and demo | `finder/graph.py` builds the route summary. `finder/__main__.py` prints both tables and handles commands. `finder/demo.py` supplies the offline responses. |

### The exact fan-out lines

In `backend/src/career_agent/finder/graph.py:225` the branch list is built as follows.

```python
                branches = [Branch(self, title, source) for title, source in product(titles, active)]
                self.fan_out(branches)
```

- **225** pairs each title with each enabled, implemented source. Eight titles and three sources make 24 branches. Each branch keeps its own search iterator and counters.
- **226** passes that list to the dispatcher.

The dispatcher starts at `backend/src/career_agent/finder/graph.py:259`.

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
| 259 | Defines the function that schedules branch work. |
| 260 | Starts with every branch eligible to search. |
| 261 | Opens a pool of up to 12 worker threads. While one waits for a feed, others can work. |
| 262 | Starts a round if any branches remain and the run can continue. |
| 263 | Divides the unfilled places among those branches and rounds up. |
| 264 | Gives each branch to a worker with its share. A future is a handle for that piece of work. |
| 265 | Visits each handle after all the work for this round has been submitted. |
| 266 | Waits for completion and surfaces unexpected errors. |
| 267 | Keeps branches that reached their share and can resume their iterator. If other routes run dry, the remaining branches get the unfilled places. |

A worker checks both the canonical posting URL and the normalized company. A Greenhouse tracking link and its hosted URL can identify the same opening. Company normalization folds case, punctuation, spaces and common legal suffixes. The public feeds often identify the employer by its board token. Unrelated board names for one corporate parent can still look like different employers.

Before judging, the worker reserves the company and one of the remaining places under a shared lock. If another opening at that company is under review, it waits. A rejection releases the company for a different opening. A successful database write releases the reservation and advances the count. Pending reservations plus saves can never exceed the target. A slow final judge therefore cannot trigger extra judge calls.

SQLite performs a second check in a write transaction. A unique posting key and a unique active-company index protect the backlog across simultaneous CLI processes. The pre-judge reservation belongs to one run, so two independent processes could both pay for a judgment while only one saves the job. Finder also checks submitted applications in the existing local tracker. Skipping a job keeps its posting identity in history and frees the company for another opening.

## Edit the criteria

`backend/criteria.example.yaml` is the shareable example. Git ignores files named `criteria.yaml`. The reader supports a flat YAML mapping, block lists, one-line lists, comments, quoted strings and JSON-style files. Copy the example's structure and quote a location containing a comma inside a one-line list, such as `["Chicago, IL"]`.

| Field | Effect |
| --- | --- |
| `target_roles`, `seed_titles` | Supply the roles and starting titles for one rewrite call. The model must return 8–10 distinct titles in strict JSON. An invalid or truncated reply falls back to the seeds. For a posting to pass the title rule it must contain the words of a configured role or seed title. Add synonyms here when they should also pass that rule. |
| `locations`, `remote_ok` | On-site and hybrid openings must match a configured location when the list is populated. Setting `remote_ok: true` also accepts openings advertised as remote, across locations. A location such as “Remote, Canada” passes the remote rule even when Chicago is the only listed city. |
| `max_years_required` | Rejects an observed mandatory minimum above this number. Preferred experience and uncertain alternative pathways go to the judge. Use `null` to disable the numeric screen. |
| `must_have_keywords`, `dealbreakers` | Every must-have phrase must appear in the title or description. A dealbreaker anywhere in the title, description, company or location rejects the job. Matching is case-insensitive and respects word boundaries. |
| `posted_within_days` | Maximum age in UTC calendar days, inclusive. A number rejects missing, invalid and future posting dates. `null` accepts an unknown date. Finder uses publishing evidence such as Greenhouse `first_published` and Ashby `publishedAt`. Some feeds, including Lever feeds, omit publication dates. Update and index dates cannot establish recency. |
| `target_count`, `backlog_cap` | Default to 20 new good jobs per run and 40 active jobs across runs. If the target exceeds the cap, the summary counts all new saves and the ranked table shows the retained backlog. |
| `per_branch_search_budget` | Maximum number of basic Tavily requests for each title/route pair. Each request can return up to ten observed URLs. A branch tries the plain title, then distinct location, remote and keyword refinements within its allowance. It reads each discovered board once per branch. Zero skips search. |
| `recency_bonus` | Maximum points added to the 0–100 judge score. Today's opening receives the full bonus, a 15-day-old opening receives half, and an opening at least 30 days old or of unknown age receives zero. Use zero for score-only ranking. |
| `tavily_credit_usd` | USD estimate per basic-search credit. The same configured rate funds the reservation and values reported usage. The example uses the repository's estimate of $0.008. |
| `enabled_routes` | Selects `greenhouse_site_search`, `ashby_site_search` and/or `lever_site_search`. An unknown route name fails validation before model calls. `mygreenhouse` reports its disabled status. |

The live feeds are the Greenhouse Job Board API at `boards-api.greenhouse.io`, Ashby's posting API at `api.ashbyhq.com`, and Lever's v0 postings API at `api.lever.co`. Search sees a title, public criteria refinements and the route's allowed domains. Only the judge receives candidate qualification facts, identified by their local fact IDs. Its tier, score and reason are stored separately from the employer's posting, discovery URL and board.

Ranking uses the whole active backlog, so it can include jobs saved by previous criteria. New discovery uses the current file. When the cap is exceeded the lowest-ranked records become `skipped` and keep their judgments and feedback for evaluation. `new` and `saved` appear in the ranked table. A locally marked `applied` job continues to block new openings at its company.

## Read the route comparison

This was one offline run of the example. Scheduling can change which route claims a job first.

| Route | Found | Unique | Passed filter | Fit | Stretch | Good saved | LLM USD | Search USD | Held USD | USD/good |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| greenhouse_site_search | 34 | 17 | 8 | 4 | 4 | 8 | 0 | 0 | 0 | 0 |
| ashby_site_search | 28 | 12 | 6 | 2 | 4 | 6 | 0 | 0 | 0 | 0 |
| lever_site_search | 31 | 14 | 6 | 2 | 4 | 6 | 0 | 0 | 0 | 0 |
| Overall | 93 | 43 | 20 | 8 | 12 | 20 | 0 | 0 | 0 | 0 |

**Found** counts feed rows encountered before a branch stops. **Unique** counts rows admitted after identity and company checks. **Passed filter** counts the survivors of the deterministic rules and any requested link check. **Fit** and **stretch** count valid judgments. **Good saved** counts successful inserts. These are counts for this run. The ranked backlog can have a different size.

Cost per good job divides settled LLM and estimated search costs by new good jobs saved. For example, $0.02 of judging and one $0.008 credit for one save gives $0.028 per good job. A route with zero saves displays a dash. The overall row includes the shared rewrite once. A held reservation indicates uncertain billing and is shown separately. The paid provider's usage trace is the place to inspect an interrupted request.

The CLI prints the run ID. In `.data/application.db` (or the demo database), `finder_jobs` contains source observations, verdicts, statuses, feedback and notes. The `events` table contains `finder_rewrite`, branch start/stop, search, feed fetch, dedupe skips, filter rejects, judgments, saves, rank and the final `finder_summary`. Use this query in a SQLite viewer with the printed ID.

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

Finder v1 includes the three public ATS routes, a pluggable `JobSource` protocol, a disabled MyGreenhouse placeholder, a fixed Python thread-pool graph, deterministic ranking, a dry run, local feedback, and inspectable SQLite traces and costs. A new adapter can implement `search(query, criteria, budget)` and register under its route name. The same branch admission, judgment and storage rules then apply.

MyGreenhouse discovery, Langfuse tracing, a separate model reranking pass and a Finder-to-applier handoff are later work.

For a small learning exercise, set the demo's `target_count` to 3, run it, label one result, and compare `finder_summary` with the agreement report. The first describes what the run found and spent. The second describes your review.
