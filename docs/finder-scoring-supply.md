# Finder: scoring, senior veto and supply (Dec 2026)

Status: shipped as a proposal for review. Every rule below is a small switch, so each one can be
changed or turned off.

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

## 5. Open questions for Jason

1. Is $175k the right associate pay ceiling, or should top-lab junior roles pass?
2. 3-year maximum: the brief said 4+ is senior. The old Associate setting allowed 4.
3. Should `recheck --apply` run automatically after each rules change?
