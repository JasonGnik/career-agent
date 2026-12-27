# Finder v1 archive

Finder now uses local rules. See [Finder rules](finder-rules.md) for the current picker, API, and replay commands.

Finder reads company boards and public search results, then checks each opening against your rules. A passing job reaches SQLite while its search branch is still running. At the end you see the ranked backlog and a summary for each route.

## Try it offline

From the repository root, run the following in a shell. On the first run, copy the example to make your private settings file.

```sh
cd backend
cp -n criteria.example.yaml criteria.yaml
uv run python3 -m career_agent.finder run --criteria criteria.yaml --dry-run
```

The demo uses synthetic companies and listings. It runs the same local filters, concurrent branches, database writes, ranking and reporting as a live run. It has its own persistent database under `.data/finder-demo`. The `CAREER_DATA_DIR` setting changes the parent directory.

To try feedback, use an ID from the printed table in place of `1`.

```sh
uv run python3 -m career_agent.finder mark 1 yes --note 'Matches the work I want' --status saved --dry-run
uv run python3 -m career_agent.finder eval --dry-run
```

## Using the UI

From the repository root, start or restart the API, worker and web server together.

```sh
python3 scripts/dev.py
```

Open [Finder](http://127.0.0.1:3000/finder). Automated clients can call `GET /finder/status` with the [local API credential](../README.md#start-the-workspace). Readiness depends on whether the server allows live calls. Source selection never requires a search key. Ctrl-C stops the stack.

1. Add a résumé or profile facts. Résumé extraction can use a configured model.
2. Select a role, location, and [rules](finder-rules.md). Expand **Search settings** to choose sources. Freehire starts enabled. Choose **Startup ATS boards** to read known Greenhouse, Ashby, and Lever boards.
3. Start the search. The progress view shows what each source found and saved. Refreshing resumes the active run from its SQLite events.
4. Review the results. Open **Details** for filter and skip reasons. A feed warning counts distinct employer boards that never returned a successful read in this run.

### Where Finder reads your profile

The file upload and pasted text both go to `POST /profile/import/resume`. The browser sends pasted text as `pasted-resume.txt`. The existing importer saves its cited observations in the **`profile_facts` table of `$CAREER_DATA_DIR/application.db`, under scope `local-candidate`**. The default path is `.data/application.db` under the repository root. An uploaded original stays in the local data directory. The most recent successful resume upload selects the document for Finder. Replacing it keeps older documents and their traces available locally. Usable qualifications from other sources in the same candidate profile, including user corrections, are also eligible. Conflicting or superseded observations stay in the local ledger.

`GET /finder/profile` shows the current file and counts of usable facts by category. Identity fields stay private, and Finder removes email and phone details from qualification text. A resume containing only contact details leaves **Find jobs** disabled. The isolated CLI dry run works without a resume.

## Follow one job through the graph

Each source feeds the same checks. Decisions on individual jobs leave traces in the local database.

```mermaid
flowchart TD
    C["Saved UI criteria or private criteria.yaml"] --> V["Validate settings"]
    V --> F["Group titles for each enabled source"]
    F --> E["Read known employer boards"]
    F --> DIRECT["Search Freehire by tier"]
    DIRECT --> J["Normalize the job and clean the posting text"]
    E --> J
    J --> D["Check posting identity"]
    D --> R["Grade with local rules and verify the posting"]
    R --> A["Save immediately with unique keys"]
    A --> Q["SQLite backlog"]
    Q --> K["Rank by saved priorities"]
    K --> T["Ranked table and route comparison"]
    T --> H["Run summary in SQLite"]
    Q --> U["User yes/no and note"]
```

| Box | Implementation, relative to `backend/src/career_agent/` |
| --- | --- |
| Criteria and source record | `finder/criteria.py` defines the fields and checks. `finder/yaml_config.py` reads the file. |
| Profile | `api.py` accepts the upload. `profile_facts.py` stores the facts and `finder/profile.py` selects and redacts them. |
| Branch creation, admission and stopping | `finder/graph.py` owns the thread pool, per-branch work and trace events. |
| Search, board discovery, public feed and normalization | `finder/sources.py` registers `finder/seed_boards.py` for direct reads through `employer_boards.py`. `finder/freehire.py` reads direct public results with `finder/public_search.py`. `posting_guard.py` extracts visible text and flags unusual instructions. |
| Identity and rules | `job_identity.py` identifies equivalent posting URLs. `finder/job_key.py` identifies matching company/title pairs across sources. `finder/backlog.py` checks both identities in SQLite. `finder/criteria.py` uses the shared experience parser in `experience.py`. |
| Immediate save, rank, labels and agreement | `finder/backlog.py` owns the Finder table. `store.py` supplies the existing scoped database, event log and spending ledger. |
| Reports and demo | `finder/graph.py` builds the route summary. `finder/__main__.py` prints both tables and handles commands. `finder/demo.py` supplies the offline responses. |

### How branches share results

Up to 12 workers search in parallel. Workers check posting URLs, then apply the hard rules and check requisitions, company/title keys and long-form mirrors. SQLite checks identity again under a write lock. Multiple openings at the same employer can coexist.

Each branch has a source request limit. Finder requests locations in profile tier order. It grades each fetched page with local rules, checks the newest qualifying postings first and uses rule rank to break date ties. Direct employer boards cover several locations at once. Finder holds later tiers from those boards until needed. It stops requesting pages once the shared pool fills. Requests already in flight can finish.

## Edit the criteria

`backend/criteria.example.yaml` is the shareable example. Git ignores files named `criteria.yaml`. The reader supports a flat YAML mapping, block lists, one-line lists, comments, quoted strings and JSON-style files. Copy the example's structure and quote a location containing a comma inside a one-line list, such as `["Chicago, IL"]`.

The backend publishes the catalog through `GET /finder/options`. The card reads the editable choices from `GET /finder/criteria?view=selections`. The default `GET /finder/criteria` response contains the engine rules. The queue freezes the selections and derived engine rules together, so later edits cannot change a queued run.

Use `routes` in saved selections or `enabled_routes` in the example CLI format. The web picker defaults to Freehire. The example CLI file also enables direct employer boards.

### What each source reads

| Source | Discovery and limits |
| --- | --- |
| Startup ATS boards (`ats_board_seed`) | Finder reads public Greenhouse, Ashby, and Lever feeds directly. It checks configured seeds, `$CAREER_DATA_DIR/finder-seed-boards.txt`, recent workspace posting URLs, and the bundled list, in that order. |
| SmartRecruiters and Workable (`public_boards`) | Finder reads the public listings for supported employers. These jobs require manual applications. |
| Freehire | Public, unauthenticated `GET /api/v1/agent/jobs/search` on `https://freehire.me`. Set the process environment variable `FREEHIRE_API_URL` for another instance. Each request asks for text descriptions and up to five `title:` alternatives. Finder rotates requests within a location tier, using selected cities for local jobs and hiring countries or regions for remote jobs. When enabled, seniority and posting age filters apply to both. The web budget allows 24 pages of 100 results per title batch, within a 10,000-result window per query. All Freehire branches in a run share a 500 ms delay between requests. HTTP 429 stops further Freehire requests for that run. Finder validates supported external IDs to reach the ATS directly. For a masked URL it can resolve one Freehire redirect. |
| LinkedIn guest | Disabled for live searches. Older settings can still refer to this route. |

Freehire’s search results can carry employer type and salary currency, period and bounds in the posting enrichment. [Freehire API reference](https://freehire.me/docs/api)

All sources share the same [rules](finder-rules.md). Search requests carry titles and search facets. Finder filters and ranks listings locally without model calls.

### Eligibility

Finder checks explicit clearance and citizenship requirements, work authorization and statements that the employer cannot sponsor a visa. Known conflicts each have a distinct rejection reason. For example, a candidate authorized to work in the US who needs no sponsorship passes a US work-authorization requirement. A strict US citizenship condition is checked separately against the citizenship field. Missing evidence leaves eligibility unverified.

### Private Finder preferences

Finder looks for `$CAREER_DATA_DIR/finder-preferences.json` beside its SQLite database when the run starts. The private file belongs to its workspace owner. Direct citizenship confirmations from that user take precedence over this file. Conflicting current answers leave citizenship unknown. Other accounts use their own profile facts. Its fields are optional. Work-authorization entries apply to the named country. Use the following shape in the private data directory.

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

Without the file, Finder reads usable facts in the candidate scope. It reads country-qualified `application.work_authorization`, `application.visa_sponsorship`, `application.citizenship` and `application.can_meet_clearance` facts, the optional global `application.can_meet_clearance` fact, along with career goals, target roles, industries, behavioral preferences and company-size preferences under `criteria`. With no evidence, eligibility stays unknown.

### Ranking and history

Finder ranks jobs by your saved priorities. Feedback can break ties. Historical scores do not determine the order. See [Finder rules](finder-rules.md).

Finder keeps twice the review pace in the visible backlog. A pace of 50 per week means 100 verified jobs. A pace of 10 per day means 20. A skip releases the review slot for the next ranked job. When the count falls below pace, the worker searches with the saved settings. If supply runs out, it waits for another change or the weekly check before trying again.

Every seven days the running worker checks the backlog, replaces unavailable jobs and ranks the result. It also checks overdue work on startup. The database retains prior decisions outside the visible pool. A job can close between checks.

## Reading a large scan with few saves

**Scanned** counts inspected rows. It can include thousands of unrelated titles on one employer board and repeat reads of that board across runs. The rules decide which jobs to save.

The finished card reads `finder_summary.outcome` in SQLite. It shows scanned, found and saved counts. Its Details disclosure gives a count for each filter or skip reason. For example, “remote excluded” points to the workplace setting, while “remote hiring region outside configured regions” means the posting specified a different hiring geography. Previous settings that explicitly excluded Remote keep that choice; select **Remote** to include US-remote postings alongside a city.

| Ticker wording | Evidence |
| --- | --- |
| already considered in this run | The same posting URL was encountered again or the run already recorded a matching job key. |
| already in your list | The canonical URL or company/title key matches a recorded active posting. |
| previously skipped this posting | The posting itself was skipped. Another role at that employer remains eligible. |
| already applied to this posting | Finder status is applied, or the application tracker has submission evidence. |

Finder uses the supplied employer display name when available and separates recognizable words in board slugs. If only a known job board such as Energy Jobline ZR is named as the employer, the posting gets a dedicated aggregator rejection. Location rules use the full source string, including LinkedIn metro labels. A US-remote selection admits US remote work alongside the selected local cities. Location rejection events include the source label. Review cards collapse repeated locations and show a count for longer lists.

The additional job key matches variations in employer spacing and common attached legal suffixes, including `Invenergy` and `invenergyllc`. A separate trailing AI, ML or Labs qualifier is stripped. For example, `Giga AI` and `Giga` share an identity while `OpenAI` stays intact. It folds punctuation and accents, distinguishes C++ from C#, and adds a hash when a long key is shortened. When a name or title cannot be represented faithfully in ASCII, the key uses the source ID or canonical URL. Existing rows are backfilled without merging historical records. The write transaction checks both identities.

The posting guard removes hidden Unicode and concealed HTML text. Visible instructions such as “ignore previous instructions” also raise a flag. A flagged job displays **This posting contains unusual instructions** in its employer details. Its decision events store a flag without copying the description.

**Saved** counts successful inserts in this run. The ranked backlog can have a different size.

The CLI prints the run ID. In `.data/application.db` (or the demo database), `finder_jobs` contains source observations, statuses, feedback and notes. The `events` table records branch start and stop, search, feed fetch, deduplication, filter rejections, saves, rank and the final `finder_summary`. Use this query in a SQLite viewer with the printed ID.

```sql
SELECT kind, payload FROM events
WHERE run_id = 'replace-with-the-printed-id'
ORDER BY id;
```

## Run against public sources

Live Finder reads the local candidate profile. Add usable profile facts before searching. For a small first search, set `per_branch_search_budget` to 1 and enable only `freehire_search`. Each unit allows up to eight Freehire pages per title batch. Run this from `backend`.

```sh
CAREER_ALLOW_LIVE=1 \
  uv run python3 -m career_agent.finder run --criteria criteria.yaml
```

Live Finder always verifies postings. The CLI still accepts `--check-links` for compatibility. Up to eight checks run concurrently. Finder prefers the public ATS API and can check an individual employer page when status is unavailable. Redirects, closed pages and inconclusive checks stay out of the pool.

## Evaluate your labels

```sh
uv run python3 -m career_agent.finder mark 7 no --note 'Too much night work' --status skipped
uv run python3 -m career_agent.finder eval
```

Both commands work locally. Use `--dry-run` on both to select the demo store. The optional `--status` records your choice of `new`, `saved`, `skipped` or `applied`. The status is local bookkeeping. The yes/no label is a separate assessment of the recommendation.

Agreement is the percentage of labeled recommendations you marked yes. For example, two yes and one no give 66.7% agreement on three reviewed jobs. With zero labels the CLI reports that there are no reviews yet. The labels measure agreement on reviewed openings. Measuring missed opportunities would require sampling rejected jobs for human labels.

## Add a source

A new adapter can implement `JobSource.search(query, criteria, budget)` and register under its route name. The same admission and storage rules then apply.

## Verified pool benchmark

Five alternating runs per version compared the Finder graph at `75f8535` with the verified pool. Each used fresh SQLite storage, a synthetic 50/week profile, 300 Chicago postings followed by 200 US remote postings, the normal Freehire page delay and simulated HTTP responses. Every fifth job failed the experience rule. IDs ending in 1 returned 404. Times exclude application preparation.

| Measurement | Before | Verified pool |
| --- | ---: | ---: |
| Median time to return ranked results | 3.388 s | 0.863 s |
| Range | 3.306 to 3.771 s | 0.839 to 0.886 s |
| Median time to persist 100 live jobs by fixture truth | 0.805 s | 0.791 s |
| Range | 0.772 to 0.878 s | 0.773 to 0.817 s |
| Pages and postings fetched | 5 / 500 | 2 / 200 |
| Dead jobs caught / checks | 0 / 0 | 15 / 115 |
| Live jobs shown | 350/400 | 100/100 |
| Source errors | 0 | 0 |

The time ranges for the first 100 live inserts overlap. Stopping early saved three page requests and the SQLite writes for surplus results. SQLite commits and connection closes dominated the branch profile.

A separate read-only replay of 50 human labels across three profiles gave mean NDCG@10 of 0.899651 on both versions. Yes, maybe and no scored 2, 1 and 0. The ideal ranking used every label, and the actual ranking used jobs kept by the rules. Agreement on definite labels was 34/38 on both. This tests ranking on fixed inputs. It cannot measure jobs missed by stopping discovery early.

A small live check used four historical public Greenhouse links and one board with 119 listings. With a target of two, Finder rejected three API 404s that also redirected to board homepages. Both shown jobs returned 200 on the API and hosted pages. The board returns all listings in one response, so both versions fetched the same number. Network timing on this sample varied.
