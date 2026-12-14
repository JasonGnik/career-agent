# Finder: scoring, senior veto and supply (Dec 2026)

This historical proposal predates the removal of the score cutoff for review. See [current ranking and history](finder-v1.md#ranking-and-history).

## 1. "All 69 jobs have an empty score": what actually happened

The jobs were scored. The rubric result (Technical 30% · Experience 25% · Behavioral 15% ·
Career 30%) is stored in `finder_jobs.overall`, with the four sub-scores next to it. The legacy
`score`/`tier` columns belong to the old 0-3 relevance judge. The v1 graph never wrote to them,
so anything that read `score` (including our own status reports) saw NULL for every row.

The real gaps were elsewhere:

* **No hard senior veto.** Serval ($215k, "3-6+ years"), Workhelix ("not an entry-level role", at
  least 5 years) and Filevine ($240-260k) ranked at the top. The years parser missed common shapes
  (`*3+ years*`, `at least 5 years`, `3-6+ years in ...`, `3 to 5 years in a ... role`). When it gave
  up, the source's own stated minimum was also ignored.
* **No apply threshold.** Every judged job was "saved", whatever it scored.
* **Location and remote edge cases** (see section 3).

### Changes

* `backlog.save` now mirrors the rubric into the legacy columns: `score = round(overall)` and
  `tier = band`. Old readers stop seeing NULL.
* `Criteria.apply_threshold` (default 60, the bottom of "Good Fit"):
  * runs report `above_threshold`;
  * ranked rows carry `apply_ready`.
* `finder recheck --criteria FILE [--apply]` re-runs today's hard rules on `new`/`saved` rows. With
  `--apply`, `new` rows that now fail move to `skipped`, with the reason in `note`. `saved` rows are
  never changed.

## 2. Senior veto (Entry/Associate searches only)

Any one of these rejects a posting before the model is paid to judge it:

| Rule | Default | Why |
|---|---|---|
| Stated minimum of 4+ years | `SENIOR_YEARS = 4`, so at most 3 | "Asks for 4+ years" is not associate level. This tightens the earlier Associate maximum of 4. |
| Posting says "not entry-level / not junior / not new grad" | on | The employer has said so explicitly. |
| Pay band **starts** at or above `associate_pay_ceiling` | $175,000 | A base pay *floor* that high is a senior band. A high *ceiling* is not vetoed: Sayari FDE I at $160-180k passes. |

How the years are found: the larger of the shared parser and a new Finder-only
`stated_minimum_years`.

* The new parser takes the lowest number of each requirement line (so "3-6+ years" counts as 3).
* It ignores lines marked preferred, nice-to-have, bonus or plus.
* It needs experience wording nearby, so "founded 20 years ago" is not read as a requirement.
* If neither parser finds anything, the source's stated minimum fills in, unless the prose
  mentions years only as a preference.

Tradeoff: some real junior roles with a $175k+ floor (top AI labs) are now vetoed. Raise or clear
`associate_pay_ceiling` to change this.

## 3. Location / remote fixes

* **The posting text outranks the source's remote flag.** Phrases such as "three days a week in the
  office", "this role is hybrid" or "must work on-site" mark the job as not remote, even when
  Freehire says `remote`.
  * Conditional wording ("employees near a hub are expected in the office") is deliberately *not*
    matched.
* **"United States; United States".** A hybrid or on-site posting whose location names only the
  country used to be rejected outright. Now a configured city named in the description decides
  whether it passes.
* **Global listings.** Freehire attaches long country lists to global postings ("UK; ad; ae; ...;
  United States"). The US region check passed them. Lists longer than three countries are now
  dropped, so the employer's own location text decides.
* **Motive / GoMotive duplicate.** Both rows share one employer requisition key. They were saved by
  a run made before the supported-ATS gate, when the employer URL was not resolved. The current
  graph resolves the employer URL before judging and dedupes on it, and the backlog view already
  shows one row per requisition. No new rule was added, because a board-plus-title key wrongly
  merged distinct roles in tests.

## 4. Supply

Measured on 2026-12-02 with rules only ($0, no model):

| Source | Window | Title matches (unique) | Pass all hard rules + supported ATS |
|---|---|---|---|
| Freehire, seniority facet ON (old) | 7 days | 12 | 7 (~1/day) |
| Freehire, seniority facet OFF (new default) | 7 days | 801 | 158 (~22/day, 118 companies) |
| 90 startup ATS boards (new route) | all open | — | 218 open (15 posted in the last 7 days; 8 already in Freehire) |

* **Freehire's seniority facet was the bottleneck.** Its `junior`/`middle` tags cover about 3% of US
  listings. `Criteria.freehire_seniority_facet` now defaults to off, and Finder's own vetoes do the
  levelling. Cost: more postings reach the model. Judging costs about $0.0009 each, so ~25/day is
  about $0.02/day.
* **New route `ats_board_seed`.** It reads public Greenhouse / Ashby / Lever board JSON for:
  * the shipped list `finder/seed_boards.txt` (startups only; tokens checked live);
  * an optional private `$CAREER_DATA_DIR/finder-seed-boards.txt`;
  * `criteria.seed_boards`.

  There is no search engine and no cost. Mostly it adds a one-time stock of roles, plus about two
  fresh roles a day.
* Job text stays untrusted: it is cleaned by `posting_guard` and only parsed, never followed.
* LinkedIn stays off.

## 5. Decisions (2 Dec 2026)

1. **Pay ceiling: off.** `associate_pay_ceiling` now defaults to unset. The years rule and the
   "not entry-level" wording veto stay. A high pay floor is not treated as senior on its own.
   The field is still there if you ever want to turn it back on.
2. **3-year maximum: kept.** A stated minimum of 4+ years is still the senior line.
3. **FDE roles are not vetoed or down-weighted.** Scoring is unchanged for them.
4. **Freehire seniority facet stays off.** See section 4. No further Freehire query changes in
   this round. Two date fixes apply to every source, including Freehire: a missing posting date
   is no longer a hard reject, and Lever's `createdAt` timestamp is now read as the posted date.
5. **`recheck --apply` is still manual.**

## 6. First live run after the change (2026-12-02, run a38d7552)

Setup:

* Routes: `freehire_search` + `ats_board_seed`.
* No posting-age window.
* Cost: $0.76. The run stopped on the total spend cap.
* The real price is about **$0.008 per judged job** at $1/$5 per Mtok. An earlier run reported
  $0.0008 only because its configured token rates were 10x lower.

| | Before (run 13ff4ae4) | After (run a38d7552) |
|---|---|---|
| Title matches scanned | 124 (Freehire only) | 833 (Freehire 320 + boards 513) |
| Passed hard rules, vetoes and the supported-ATS gate | 69 (no senior veto) | 93 |
| Judged and saved | 69 | 91 |
| Overall ≥ 60 | not tracked | 47 |
| Old backlog rows that still pass today's rules, on a supported ATS, ≥ 60 | — | 11 of 69 |

Notes:

* Adding "Associate Product Manager" as a role made the title pattern `{product, manager}`, which
  also matched "Product Marketing Manager" and similar titles. Those were judged at about $0.008 each
  and scored low. Title matching uses token subsets, so a role name made of very generic words is
  loose.
* Estimated good fits per day:
  * **About 8-12** new good-fit jobs a day, posted on a supported ATS. The arithmetic:
    * Freehire's 7-day rules-only supply is about 22 a day.
    * About 55% of judged jobs reach 60.
    * Allowing one role per company leaves about 75% of those.
    * Seeded boards add about 1 a day.
  * There is also a one-time stock of about 100-200 older open roles.
  * 100 a day is not reachable with Entry/Associate + these four metros + remote US. That would need
    wider roles, levels or places.


## 7. How people pick roles, and the "posted within" filter

### Roles and other criteria are per user, not hardcoded

Finder does not hardcode Jason's list into the engine. There are three layers:

1. **The catalog** (`backend/src/career_agent/finder/options.py`, the `ROLES` map). This is the
   shared menu of role families and the title variants each family searches for. The API exposes
   it at `GET /finder/options`. Adding a family here makes it appear in the Finder form for
   everyone.
2. **The user's saved picks**, stored per candidate scope in the database as
   `records(kind='settings', id='finder_criteria')`. The Finder page (`web/app/finder/`) is the
   onboarding step: the user ticks role chips, cities, workplace, experience level, a salary
   floor, sources, and "Posted within", then clicks **Find jobs**. Each change is saved with
   `PUT /finder/criteria`. They can also add a custom role that is not in the catalog.
3. **A YAML or JSON criteria file**, for the CLI: `python -m career_agent.finder run --criteria FILE`.
   The file can be the same compact "selections" shape the form uses, or the full engine
   `Criteria` object.

A new user would: open Finder, tick the roles they want (or add a custom title), set location and
level, and search. There is no separate wizard beyond that form. The CLI path is what the live
Jason runs use, so that changes can be reviewed in a file before spending.

### "Posted x weeks ago" already existed

The control is `posted_within_days` (not a new `max_age_days` field). The form offers: Any time,
Past 24 hours, Past 3 days, Past week, Past 2 weeks, Past month (30). The default in the form and
in the engine is **Any time** (`null`), so older saved searches do not suddenly shrink. For
Jason's next run it is set to **30 days**.

When the window is on:

* A posting with a known date outside the window (or in the future) is rejected.
* A posting with **no date is kept** and marked unknown. (Previously a missing date was rejected,
  which dropped Lever jobs; their public API uses `createdAt` in milliseconds, which we now
  convert.)

Dates by source:

| Source | Date field | Notes |
|---|---|---|
| Freehire | `posted_at` | Also accepted as a search facet, so old pages are not fetched. |
| Greenhouse | `first_published` | Employer publication date, not `updated_at`. |
| Ashby | `publishedAt` | ISO timestamp on the public job-board API. |
| Lever | `createdAt` | Millisecond timestamp; now converted to ISO. Was previously unread. |
| SmartRecruiters | `releasedDate` | Used if that route is enabled. |

Tavily board search, when that route is on, also passes 1 / 7 / 30 day windows to the index.

## 8. Spend caps for live Jason runs

The shared live environment file is `logs/e2e-overnight/env.sh` (not committed with secrets; it
only sets data dir and caps). As of 2 Dec 2026:

* `CAREER_RUN_CAP_USD=3` (was $1)
* `CAREER_TOTAL_CAP_USD=10` (was $1.6)

At about $0.008 per judged job, a $3 run can score a few hundred postings. The previous run
stopped early on the $1.6 total cap. These env vars are the same `CAREER_RUN_CAP_USD` /
`CAREER_TOTAL_CAP_USD` the rest of the agent already honors. Submit stays off
(`unset CAREER_ALLOW_SUBMIT`).

## 9. Roles added to the catalog (and to Jason's next search)

New or expanded families, still Entry/Associate, same cities, $70k floor:

* Solutions Consultant (also a seed of Solutions Engineer)
* Sales Engineer, including Customer Engineer
* Customer Success / Technical Account Manager, with technical and onboarding titles
  (Technical CSM, TAM, Customer Onboarding Manager, Onboarding Manager)
* Deployment Strategist
* Product Operations (and Product Operations / Ops Manager)
* Implementation Engineer, under Implementation Manager / Consultant

The previous "Associate Product Manager" custom title is left out of the next run. That title
made a very short match pattern (`product` + `manager`) and pulled in Product Marketing Manager
roles, which wasted scoring budget.

## 10. Live run after those decisions (2 Dec 2026, run 3a58762c)

Setup: Freehire + startup ATS boards, 30-day window, pay-floor veto off, expanded roles,
target 100, caps $3 / $10. Cost: **$0.87**. Stopped because the target of 100 saved jobs
was reached, not because of the cap. Submit stayed off.

`recheck --apply` first moved 69 `new` backlog rows that now fail a rule (most were older
than 30 days) to skipped. Saved / already-applied rows were left alone.

| | Prior run (a38d7552, no date window) | This run (30-day window, more roles) |
|---|---|---|
| Title matches scanned | 833 | 1,281 (Freehire 566 + boards 715) |
| Unique considered | 419 | 795 |
| Passed hard rules + supported ATS | 93 | 100 (hit the target; more may have been left) |
| Scored ≥ 60 | 47 | 57 (16 of them posted in the last 7 days) |
| Spend | $0.76 (stopped on the old $1.6 total cap) | $0.87 |

Good fits per day, honestly: **about 2–4 a day** with the 30-day window on. This run scored
16 jobs at 60+ that were posted in the last 7 days (about 2.3 a day), all at different
companies. The run stopped at 100 saved jobs, so a few more recent passers may be unscored;
I would not stretch that past about 4 a day without another uncapped count. The 30-day
stock of new 60+ jobs is 57, and the reviewable backlog has 81 new 60+ jobs still inside
the window. The earlier 8–12 a day figure mixed in older open roles and is not the daily
rate once "Past month" is on.
