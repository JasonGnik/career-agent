# Finder v1

Finder searches for a target number of new jobs using the criteria you enter in the web form or a private CLI settings file. Finder reads company boards and direct public search results, checks each opening against your rules, and asks a model to judge only the survivors. A passing job reaches SQLite while its search branch is still running. At the end you see the ranked backlog and what each route cost.

## Try it offline

From the repository root, run the following in a shell. On the first run, copy the example to make your private settings file.

```sh
cd backend
cp -n criteria.example.yaml criteria.yaml
uv run python3 -m career_agent.finder run --criteria criteria.yaml --dry-run
```

The demo uses synthetic companies, search results, feeds and model replies. It uses the same filters, concurrent branches, database writes, ranking and reporting as a live run. It costs $0. The first run with the example settings can fill all 20 places. Each subsequent run can find only openings it has yet to save. The demo has its own persistent database under `.data/finder-demo`. The `CAREER_DATA_DIR` setting changes the parent directory.

To try feedback, use an ID from the printed table in place of `1`.

```sh
uv run python3 -m career_agent.finder mark 1 yes --note 'Matches the work I want' --status saved --dry-run
uv run python3 -m career_agent.finder eval --dry-run
```

## Using the UI

Create the gitignored `backend/.env` in your editor. All live searches require Anthropic for resume import, title rewriting and fit judgments. Add a Tavily key only when Greenhouse or Ashby discovery is enabled. Freehire-only and LinkedIn-guest-only searches work with the Anthropic key and the agreed spending limits. This example uses the repository’s default Finder model and a $1 per-run limit. The total limit includes spend already recorded in this installation. Set the input and output rates to those for your model, in USD per million tokens.

```dotenv
CAREER_ALLOW_LIVE=1
CAREER_RUN_CAP_USD=1
CAREER_TOTAL_CAP_USD=5
ANTHROPIC_API_KEY=<your Anthropic key>
# Only for Greenhouse or Ashby discovery
CAREER_SEARCH_PROVIDER=tavily
TAVILY_API_KEY=<your Tavily key>
CAREER_INPUT_USD_PER_MTOK=0.10
CAREER_OUTPUT_USD_PER_MTOK=0.50
```

From the repository root, start or restart the API, worker and web server together.

```sh
python3 scripts/dev.py
```

Open [Finder](http://127.0.0.1:3000/finder). The [API docs](http://127.0.0.1:8000/docs) include `GET /finder/status`, which checks the saved sources and reports readiness and the configured per-run cap. Finder defaults to $1 per run when the setting is blank. Process environment values take precedence over `backend/.env`, then the root `.env`, then local provider settings. Ctrl-C stops the stack.

1. **Your profile.** Upload a PDF, DOCX, TXT or Markdown resume, or choose **Paste text**. Select **Import resume**. This uses the existing profile extractor and can spend against your configured caps. The card shows the filename, import time and fact counts. Open **Facts used by the fit judge** to see the qualifications, including role titles, employers, dates, bullets, skills and education. Use **Replace resume** to change the active document.
2. **Search criteria.** Select a role, add any cities you want, and choose **Remote** to include remote openings. A role’s name selects or deselects it. Its **×** removes it from your list. Use **+ Add role** to add a custom title or a removed preset. **Reset roles** restores the 13 unselected presets. Each city also has a remove button. These edits save immediately. Adjust salary, freshness and job count, and choose your sources. Freehire starts enabled. Greenhouse, Ashby and LinkedIn guest are opt-in. Source changes save immediately and refresh the readiness check. **Find jobs** saves these criteria in the local database and queues the search. The button explains what's missing if the judge has no usable qualifications or the required criteria are empty.
3. **Finding jobs.** The step row follows title rewriting, search, ranking and completion. Each source chip counts jobs saved. The ticker explains the latest decision. Up to four recently updated branches show the source, title, current activity and found/judged/saved counts. Finished branches use a dimmer line. Open **Details** for total listings scanned, matching titles found, unreadable fit judgments, spend and cost per saved job. Refreshing resumes the active run from its SQLite events.
4. **Review.** The finished card shows listings scanned, judgments, new saves and estimated spend. It shows title matches and the two leading reasons openings were passed over, including counts even when some jobs were saved. Open **Details** for the complete breakdown. A feed warning counts distinct employer boards that never returned a successful read in this run. Each failed attempt records its route, board token and HTTP status or error in a `finder_feed_error` event. Each job card shows one opening. The card shows the computed overall score and verdict band, four model subscores, strengths, gaps and a one-line summary. Job details come from the posting. The checklist compares your frozen criteria with the evidence. A check indicates a match, an exclamation indicates a mismatch, and a question mark indicates missing evidence. Previously stored jobs without a checklist retain their original judgment.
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
    W --> F["Group titles for each enabled source"]
    F --> S["Search the route's ATS domains"]
    S --> B["Observed posting URL or board home"]
    B --> E["Read official employer feed"]
    F --> DIRECT["Freehire full-text listings or LinkedIn guest cards and details"]
    DIRECT --> M
    E --> M["Match role, seed or rewritten title"]
    M -->|match| J["Normalize the job and clean the posting text"]
    J --> D["Check identity and reserve a target slot"]
    D --> R["Check criteria and optional link"]
    R --> L["Score four dimensions"]
    UPL["Resume file or pasted text"] --> EXT["Extract cited resume facts"]
    EXT --> P["Scoped SQLite profile facts"]
    P --> L
    L -->|valid scores| A["Save immediately with unique keys"]
    A --> Q["SQLite backlog"]
    Q --> K["Rank and cap"]
    K --> T["Ranked table and route comparison"]
    T --> H["Run summary in SQLite"]
    Q --> U["User yes/no and note"]
    U --> G["Judge agreement"]
    classDef code fill:#deedff,stroke:#24598f,color:#10283f
    classDef model fill:#f2e2ff,stroke:#74428a,color:#391649
    classDef data fill:#dcf4e6,stroke:#387250,color:#183d28
    class V,F,S,E,DIRECT,M,J,D,R,A,K,T,G code
    class W,L,EXT model
    class C,B,P,Q,H,U,UPL data
```

| Box | Implementation, relative to `backend/src/career_agent/` |
| --- | --- |
| Criteria and source record | `finder/criteria.py` defines the fields and checks. `finder/yaml_config.py` reads the file. |
| Resume import and judge profile | `api.py` accepts the upload. `profile_model_import.py` extracts cited facts and `profile_facts.py` stores them. `finder/profile.py` selects and redacts the same facts for the card and the judge. |
| Title rewrite and fit judge | `finder/model.py` defines both prompts and validates both replies. `providers.py` gates and meters each live call. `profile_facts.py` and `relevance.py` select usable qualification facts. |
| Branch creation, admission and stopping | `finder/graph.py` owns the thread pool, remaining places, per-branch work and trace events. |
| Search, board discovery, public feed and normalization | `finder/sources.py` connects the route to `tavily_search.py` and `employer_boards.py`. `finder/freehire.py` and `finder/linkedin_guest.py` read direct public results with `finder/public_search.py`. `posting_guard.py` extracts visible text and flags unusual instructions. |
| Identity and rules | `job_identity.py` identifies equivalent posting URLs. `finder/job_key.py` identifies matching company/title pairs across sources. `finder/backlog.py` checks both identities in SQLite. `finder/criteria.py` uses the shared experience parser in `experience.py`. |
| Immediate save, rank, labels and agreement | `finder/backlog.py` owns the Finder table. `store.py` supplies the existing scoped database, event log and spending ledger. |
| Reports and demo | `finder/graph.py` builds the route summary. `finder/__main__.py` prints both tables and handles commands. `finder/demo.py` supplies the offline responses. |

### How the branches share one target

In `backend/src/career_agent/finder/graph.py:272`, Finder interleaves the source queries. Greenhouse, Ashby and LinkedIn guest each take one title per branch. Freehire can search five alternatives together. Eight rewritten titles produce two Freehire branches by default.

```python
                queries = [batched(titles, source.batch_size) if hasattr(source, 'batch_size') else titles
                           for source in active]
                branches = [Branch(self, query, source) for group in zip_longest(*queries)
                            for source, query in zip(active, group) if query is not None]
                self.fan_out(branches)
```

The dispatcher in `backend/src/career_agent/finder/graph.py:317` runs these lines.

```python
        with ThreadPoolExecutor(max_workers=min(12, len(branches))) as pool:
            # Submit each title/source pair once. Any branch can fill every remaining slot.
            futures = [pool.submit(branch.run) for branch in branches]
            # Wait for all workers (including in-flight requests) before totaling costs and ranking.
            for future in futures:
                future.result()
```

| Line in `backend/src/career_agent/finder/graph.py` | What happens |
| --- | --- |
| 317 | Open a pool of up to 12 worker threads. Other workers can search while one waits for an employer feed. |
| 319 | Submit every branch once. Each worker follows its own search results and can keep finding jobs while another source is empty or slow. |
| 321–322 | Wait for every submitted branch to finish so ranking and cost totals include completed work from all routes. |

For a target of ten, one branch can supply all ten jobs. The workers coordinate through three steps.

1. **Reserve before judging.** Under the lock at `backend/src/career_agent/finder/graph.py:75`, a worker checks the canonical posting URL, normalized company and remaining capacity. Line 85 reserves one slot for that company. A slot is available only while saves plus reservations are below the target.
2. **Release or count the save.** At `backend/src/career_agent/finder/graph.py:99`, the worker releases the reservation. A rejection frees the slot for another job. A successful SQLite insert counts as one save, regardless of the overall score. While every remaining slot is reserved, line 69 makes workers wait before starting another search.
3. **Stop together.** At `backend/src/career_agent/finder/graph.py:101`, the final save signals the global stop. Line 63 sets the event and line 64 wakes waiting workers. The branch loop at line 210 checks before taking its next opening. A spending cap also signals a stop. If every branch uses up its searches or runs out of supply first, Finder ranks the jobs it already has and reports how many it saved.

SQLite performs a second check in a write transaction. A unique canonical URL and a unique active-company index protect the backlog across simultaneous CLI processes. The pre-judge reservation belongs to one run, so two independent processes could both pay for a judgment while only one saves the job. Finder also checks submitted applications in the existing local tracker. Skipping a job keeps its posting identity in history and frees the company for another opening.

## Edit the criteria

`backend/criteria.example.yaml` is the shareable example. Git ignores files named `criteria.yaml`. The reader supports a flat YAML mapping, block lists, one-line lists, comments, quoted strings and JSON-style files. Copy the example's structure and quote a location containing a comma inside a one-line list, such as `["Chicago, IL"]`.

The web card starts with 13 unselected role chips and an empty city list. The backend publishes the catalog through `GET /finder/options`. The card reads the editable choices from `GET /finder/criteria?view=selections`. The default `GET /finder/criteria` response contains the engine rules. `finder/options.py` owns each option and its mapping. Editing a role or city saves the current form under the local SQLite `finder_criteria` setting. **Find jobs** saves any remaining edits. The queue freezes the selections and derived engine rules together, so later edits cannot change a queued run.

| Control | Stored selection → engine fields | What happens |
| --- | --- | --- |
| Roles | `role_list` stores visible chips. Selected `role_categories` and `custom_roles` → `target_roles`, `seed_titles` | Selected categories supply related titles for the rewrite. Selected custom roles pass through as entered. A deselected chip stays in the list until you remove it. |
| Location | `cities` → `locations` | Add metros or custom places. Known metros use employer labels such as Chicago or San Francisco. The Bay Area also includes Oakland, San Jose, Palo Alto and Mountain View. |
| Workplace | `workplace` → `local_workplace`, `remote_ok` | New criteria enable On-site, Hybrid and US Remote. Existing saved selections keep their choices. On-site and Hybrid use the selected cities. Either mode alone requires matching workplace evidence. Selecting both accepts a matching city with an unspecified local arrangement. Remote-only ignores the city list. |
| Remote region | `remote_regions` → `remote_regions` | US is the default. US & Canada allows both. Anywhere uses an empty list. An explicitly remote posting with unstated hiring geography keeps an unknown region check. |
| Experience level | `experience_levels` → `max_years_required`, `excluded_title_terms`, judge guidance | The highest selected band sets the hard ceiling. The judge sees all selected bands and the maximum required years below. With no selection, any level is eligible. |
| Minimum base salary | `salary_min` → `salary_min` | Annual USD in $10,000 steps up to $300,000. Zero becomes no floor (`null`). Before judging, Finder rejects comparable annual USD base pay when its stated maximum is below the floor. A range reaching the floor stays eligible. A lower bound alone, missing pay, unknown units and non-USD pay also stay eligible. |
| Prefer startups | `prefer_startups` | Off by default. An evidenced startup wins an exact overall-score tie. Freehire’s company type takes priority. When it is absent, the judge can cite a short phrase in the posting identifying the employer as a startup. |
| Posted within | `posted_within_days` | Any time, 24 hours, 3, 7, 14 or 30 days. Structured runs use elapsed time from the run start. A date without a time uses midnight UTC. With a limit, undated and future postings are excluded. |
| Number of jobs | `target_count` | Seek 5–100 new matches. Default 20. |
| Sources | `routes` → `enabled_routes` | Freehire defaults on. Greenhouse, Ashby and LinkedIn guest default off. At least one must be enabled. |

**Experience levels.** The highest selected level sets the maximum required years. Internship allows 1 year, Entry 3, Associate 4, and Mid-Senior 12. Director and Executive have an open ceiling.

With **Entry + Associate**, the maximum is four years. A requirement of five years or more fails the filter. Finder uses Freehire’s stated experience minimum when the description omits years. Senior (including Sr.), staff, lead, principal, director, VP, vice president, chief, head of and engineering management titles are excluded. Project, technical project, implementation and program managers remain eligible. Internship titles require selecting Internship when a level filter is active. For nonconsecutive selections, the judge assesses the listed bands individually.

Web searches allow up to three Tavily searches per title and board source, keep up to 120 active backlog jobs, and estimate each Tavily credit at $0.008. A branch can exhaust its distinct search queries before it reaches three. The default run spending cap is $1.

**Existing settings and CLI files.** Previously selected roles and cities reappear on the new card, including custom titles. Older notes, preferences and advanced settings are ignored for web searches. An older experience ceiling uses the nearest finite band when possible. Remote regions and posting ages outside the presets remain selected dropdown options. Counts are bounded to 5–100. Salary floors round up to the next $10,000, to a maximum of $300,000. Explicit options in private CLI files still apply to CLI searches.

The existing `criteria.example.yaml` and legacy CLI files keep their original rule semantics, including hard keyword checks and UTC calendar-day recency. The CLI also accepts flat structured YAML. This example sets the same choices as the UI.

```yaml
role_categories: [Solutions Engineer]
cities: ["Chicago, IL", "New York, NY", "San Francisco Bay Area", "Austin, TX"]
workplace: [On-site, Hybrid, Remote]
remote_regions: [US]
experience_levels: [Entry, Associate]
salary_min: 70000
prefer_startups: true
posted_within_days: 7
target_count: 100
routes: [freehire_search]
```

### What each source reads

| Source | Discovery and limits |
| --- | --- |
| Greenhouse and Ashby | Tavily finds company boards. Finder reads each board’s official public feed and counts every listed title. |
| Freehire | Public, unauthenticated `GET /api/v1/agent/jobs/search` on `https://freehire.me`. Set the process environment variable `FREEHIRE_API_URL` for another instance. Each request asks for text descriptions and up to five `title:` alternatives. Finder pages local and remote searches in rotation, using selected cities for local jobs and hiring countries or regions for remote jobs. Seniority and posting age apply to both. The web budget allows 24 pages of 100 results per title batch, within a 10,000-result window per query. All Freehire branches in a run share a 500 ms delay between requests. HTTP 429 stops further Freehire requests for that run. When a result has no employer URL, Finder uses the public Freehire job page (`/jobs/<slug>`). |
| LinkedIn guest | An opt-in, read-only adapter calls the public `jobs-guest` search and detail endpoints. Across a run it allows eight search requests and 20 detail requests, with up to two result pages and 20 cards per title. Requests are serialized and spaced at least 1.5 seconds apart. Each GET uses a fresh client with redirects disabled and sends no cookies or account credentials. HTTP 429, 999 and access denials stop further guest requests. Empty or unavailable responses leave a `feed_error`; other routes can continue. |

Freehire’s search results can carry employer type and salary currency, period and bounds in the posting enrichment. [Freehire API reference](https://freehire.me/docs/api)

Direct searches use no Tavily credits. Every job still goes through the same rules, fit judge and shared run budget. Search requests carry titles and search facets. Each model call requests one named tool with a validated schema. Finder disables Haiku 5.5 thinking for these calls. Only the judge receives candidate qualification facts, identified by their local fact IDs. The judge scores the cleaned posting excerpt against the candidate's qualifications and preferences. The posting, discovery URL and board remain inspectable alongside the separate model assessment.

### Scoring and eligibility

The scoring dimensions follow the ai-job-search rubric. Each is an integer from 0 through 100. Finder computes the weighted average in code and preserves the 0.05-point resolution of the result.

| Dimension | Weight | Evidence |
| --- | ---: | --- |
| Technical skills | 30% | Required and preferred skills compared with demonstrated capabilities |
| Experience | 25% | Work history, function and domain |
| Behavioral / culture | 15% | Evidence in the posting about the candidate’s preferred work environment |
| Career alignment | 30% | Tasks, career direction and potential for growth |

The derived bands are **Strong Fit** at 75+, **Good Fit** at 60 to below 75, **Moderate Fit** at 45 to below 60, **Weak Fit** at 30 to below 45, and **Poor Fit** below 30. Every valid score is eligible for saving. The judge supplies one to three plain-text strengths and gaps each, grounded in the cleaned posting and candidate evidence. Links and posting markup invalidate the bullets.

Before paying for a judgment, Finder checks title and seniority exclusions, required years, location, comparable salary floor, aggregator employers, missing descriptions, dealbreakers, required keywords and posting dates. It also checks explicit clearance and citizenship requirements, work authorization and statements that the employer cannot sponsor a visa. Known conflicts each have a distinct rejection reason. For example, a candidate authorized to work in the US who needs no sponsorship passes a US work-authorization requirement. A strict US citizenship condition is checked separately against the citizenship field. A country-only location such as `United States; United States` with unknown workplace qualifies for a matching remote region. A local city search still requires city evidence.

A silent posting or unknown eligibility evidence can be scored and carries an **Eligibility unverified** marker. The posting guard’s unusual-instructions marker is also visible on scored cards.

### Private Finder preferences

Finder looks for `$CAREER_DATA_DIR/finder-preferences.json` beside its SQLite database when the run starts. The optional file takes precedence as a whole. Its fields are optional. Work-authorization entries apply to the named country. Use the following shape in the private data directory.

```json
{
  "can_meet_clearance": null,
  "work_authorization": {
    "United States": {
      "authorized": null,
      "citizen": null,
      "needs_sponsorship": null,
      "can_meet_clearance": null
    }
  },
  "career_goals": [],
  "behavioral_preferences": []
}
```

Use `true`, `false` or `null` for each status. For example, set `citizen` to `false` for a known noncitizen, and `can_meet_clearance` to `false` when a mandatory clearance is a dealbreaker. The top-level clearance setting also covers postings with an unknown country. An explicit country-specific clearance setting takes precedence. Unknown status stays unverified. The two arrays accept short strings describing career goals and preferred kinds of work.

Without the file, Finder reads usable facts in the candidate scope. It reads country-qualified `application.work_authorization`, `application.visa_sponsorship`, `application.citizenship` and `application.can_meet_clearance` facts, the optional global `application.can_meet_clearance` fact, along with career goals, target roles, industries, behavioral preferences and company-size preferences under `criteria`. With no evidence, eligibility stays unknown and scoring uses resume/posting overlap, with gaps called out explicitly.

### Ranking and history

Finder sorts by descending overall score. With **Prefer startups** enabled, a verified startup wins a tie. Canonical URL provides stable ordering for remaining ties. Posting age still controls the date filter. The legacy `recency_bonus` setting is accepted for compatibility and has no effect on rank. Historical jobs keep their original evidence, review status and IDs. They follow rubric-scored jobs, ordered by their legacy numeric score, and their cards identify the missing rubric assessment.

Ranking uses the whole active backlog, so it can include jobs saved by previous criteria. New discovery uses the current file. When the cap is exceeded the lowest-ranked records become `skipped` and keep their judgments and feedback for evaluation. `new` and `saved` appear in the ranked table. A locally marked `applied` job continues to block new openings at its company.

## Read the route comparison

These illustrative counts show how the two sources contribute to an offline run. Scheduling can change which route claims a job first.

| Route | Scanned | Found | Unique | Passed filter | Judged | Invalid | Saved |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| greenhouse_site_search | 36 | 36 | 17 | 8 | 8 | 0 | 8 |
| ashby_site_search | 34 | 34 | 9 | 4 | 4 | 0 | 4 |
| Overall | 70 | 70 | 26 | 12 | 12 | 0 | 12 |

### Reading a large scan with few saves

**30,982 scanned** can include thousands of unrelated titles on one employer board and repeat reads of that board from different branches. It counts inspected rows. Only title matches receive individual decision events. Seniority, punctuation and parenthetical qualifiers can vary; Implementation Lead and Implementation Manager are accepted close variants. A generic rewritten “Engineer” cannot broaden a specific engineering search to every engineer. A standalone generic search such as “Engineer” matches the base job title and its seniority variants.

The finished card reads `finder_summary.outcome` in SQLite. It shows scanned, title-matched, judged and saved counts. Its Details disclosure gives a count for each filter or skip reason. For example, “remote excluded” points to the workplace setting, while “remote hiring region outside configured regions” means the posting specified a different hiring geography. Previous settings that explicitly excluded Remote keep that choice; select **Remote** to include US-remote postings alongside a city.

| Ticker wording | Evidence |
| --- | --- |
| already considered in this run | The same posting URL was encountered again or a matching job key already reached this run’s judge. |
| already in your list | The canonical URL or company/title key matches a recorded active posting. |
| already have a role at this company in your list | A different opening at that company has status new or saved. |
| previously skipped this posting | The posting itself was skipped. Another role at that employer remains eligible. |
| already applied to this posting / already applied at this company | Finder status is applied, or the application tracker has submission evidence. |

Finder uses the supplied employer display name when available and separates recognizable words in board slugs. If only a known job board such as Energy Jobline ZR is named as the employer, the posting gets a dedicated aggregator rejection. Location rules use the full source string, including LinkedIn metro labels. A US-remote selection admits US remote work alongside the selected local cities. Location rejection events include the source label. Review cards collapse repeated locations and show a count for longer lists.

The additional job key matches variations in employer spacing and common attached legal suffixes, including `Invenergy` and `invenergyllc`. A separate trailing AI, ML or Labs qualifier is stripped. For example, `Giga AI` and `Giga` share an identity while `OpenAI` stays intact. It folds punctuation and accents, distinguishes C++ from C#, and adds a hash when a long key is shortened. When a name or title cannot be represented faithfully in ASCII, the key uses the source ID or canonical URL. Existing rows are backfilled without merging historical records. The write transaction checks both identities and the one-active-role-per-company rule.

The posting guard removes hidden Unicode and concealed HTML text. Visible instructions such as “ignore previous instructions” also raise a flag. The judge receives the cleaned excerpt and can still score the opening. A flagged job displays **This posting contains unusual instructions** in its employer details. Its decision events store a flag without copying the description.

**Scanned** counts all rows in each feed read. **Found** counts rows with matching titles, including matches left unprocessed when another branch fills the target. The same board can appear in more than one branch. **Unique** counts rows admitted after identity and company checks. **Passed filter** counts the survivors of the deterministic rules and any requested link check. **Judged** counts postings evaluated, including final invalid results. Finder retries an invalid or truncated structured answer once, within the run budget. Both attempts are metered. **Invalid** counts postings still unreadable after the retry. An isolated failure appears in the reason counts and the search continues. An unreadable-judgment warning and partial outcome require more than half of judged postings to fail, including the case where every judgment failed. Feed errors and budget stops retain their own reporting. Valid overlong summaries and checklist notes are shortened and traced with `truncated: true`. **Saved** counts successful inserts. These are counts for this run. The ranked backlog can have a different size.

Cost per saved job divides settled LLM and estimated search costs by new jobs saved. For example, $0.02 of judging and one $0.008 credit for one save gives $0.028 per saved job. A route with zero saves displays a dash. The overall row includes the shared rewrite once. A held reservation indicates uncertain billing and is shown separately. The paid provider's usage trace is the place to inspect an interrupted request.

The CLI prints the run ID. In `.data/application.db` (or the demo database), `finder_jobs` contains source observations, verdicts, statuses, feedback and notes. The `events` table contains `finder_rewrite`, branch start/stop, search, feed fetch, dedupe skips, filter rejects, judgments, saves, rank and the final `finder_summary`. A `finder_judge_invalid` event records the stop reason, validation problem and model call ID. The corresponding `model_response` preserves the structured verdict or available subscores. Posting descriptions stay in job records. Use this query in a SQLite viewer with the printed ID.

```sql
SELECT kind, payload FROM events
WHERE run_id = 'replace-with-the-printed-id'
ORDER BY id;
```

## Run live with agreed caps

Configure the Anthropic key, positive input/output token rates, and the agreed `CAREER_RUN_CAP_USD` and `CAREER_TOTAL_CAP_USD`. The per-run cap must fit within the total cap. The provider defaults `CAREER_FINDER_MODEL` to the repository's Haiku model. Finder reads the same local candidate profile and uses the same spending ledger as the other live entry points.

For a small first search, set `target_count` to 2, `per_branch_search_budget` to 1, and enable one route. Each unit of branch search budget allows one Tavily discovery request on a board route or eight Freehire pages. Greenhouse and Ashby discovery require the Tavily key and the Tavily search provider (the default). After agreeing the caps, run this from `backend` to opt in for one invocation.

```sh
CAREER_ALLOW_LIVE=1 \
  uv run python3 -m career_agent.finder run --criteria criteria.yaml --check-links
```

The optional `--check-links` makes a public HTTP request before judging and requires a successful response. It follows only redirects that preserve the posting identity on supported ATS hosts. Guest search verifies the public detail during discovery, so the flag does not issue a second guest request. For Freehire links the optional link check supports the Greenhouse and Ashby hosts. Without the flag, Finder uses the source listing as its availability evidence. An HTTP success or a feed listing describes availability at the time of the check. A spending stop ends new work, retains committed rows, prints the partial summary and exits with status 2.

## Evaluate your labels

```sh
uv run python3 -m career_agent.finder mark 7 no --note 'Too much night work' --status skipped
uv run python3 -m career_agent.finder eval
```

Both commands work locally. Use `--dry-run` on both to select the demo store. The optional `--status` records your choice of `new`, `saved`, `skipped` or `applied`. The status is local bookkeeping. The yes/no label is a separate assessment of the recommendation.

Agreement is the percentage of labeled recommendations you marked yes. For example, two yes and one no give 66.7% agreement on three reviewed jobs. With zero labels the CLI reports that there are no reviews yet. The labels measure agreement on reviewed openings across all score bands. Measuring missed opportunities would require sampling rejected jobs for human labels.

## Implemented and planned

Finder v1 includes Greenhouse, Ashby, Freehire and opt-in LinkedIn guest, a pluggable `JobSource` protocol, a disabled MyGreenhouse placeholder, a fixed Python thread-pool graph, deterministic ranking, a dry run, local feedback, and inspectable SQLite traces and costs. A new adapter can implement `search(query, criteria, budget)` and register under its route name. The same branch admission, judgment and storage rules then apply.

MyGreenhouse discovery, Langfuse tracing, a separate model reranking pass and a Finder-to-applier handoff are later work.

For a small learning exercise, set the demo's `target_count` to 3, run it, label one result, and compare `finder_summary` with the agreement report. The first describes what the run found and spent. The second describes your review.
