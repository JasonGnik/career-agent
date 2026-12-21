# Finder rules

Open **Finder** and choose a role and a location. Finder derives job families from your roles. To count as close, two families must share at least two duties, the same audience and the same technical focus. Add places to the same tier to give them equal priority. Add a new tier to rank those places lower. Search terms help sources find candidates. A different job title can still match.

In **Experience and travel**, enter your years of experience. Finder includes jobs that ask for up to two years more by default. Change **Years above my experience** to adjust that limit. Select the low end of experience ranges to treat a request for 3 to 5 years as 3. Site levels are independent. A senior title alone has no effect. A travel limit rejects postings above it. The softer travel threshold affects ordering when you include travel in **Ranking and history**.

Finder uses title phrases first and looks for duty phrases when the title gives no match. Wanted and nearby families pass the family check. Exclusions and the setting for other known families apply to recognized work. Unknown families stay eligible. Missing facts never trigger a cut. For salary, Finder compares the advertised maximum with your minimum. It converts hourly rates using 2,080 hours per year.

Finder, weekly preparation and Review sort by fit plus your feedback (up to 8 points either way) and a 20-point boost for jobs posted 0 to 7 days ago, measured by UTC date. Unknown dates and future dates get no boost. For example, a 70% fit from yesterday ranks ahead of an 85% fit from two weeks ago, but behind a 95% fit from then, assuming no feedback. The fit percentage stays the same. Your chosen priorities break ties.

Finder skips jobs you declined or applied to. It keeps one copy of each active posting. Other openings at the same company stay eligible. Each card shows how many times you have applied there. This count excludes drafts and dry runs. It has no effect on ranking. Weekly preparation still protects prior decisions.

## Save a profile

The picker saves each change. The API accepts the same options. Read `GET /finder/criteria?view=selections`, change `rule_profile`, and send the selections back to `PUT /finder/criteria`. The OpenAPI schema for `Profile` lists the valid enums. `GET /finder/options` returns `rule_schema` with the option titles, descriptions, and family vocabulary.

The workspace owner can also set `rule_profile` in the private `finder-preferences.json` under the data directory. A profile document with a top-level `criteria` object works there too. Saved picker rules take precedence. Earlier controls supply discovery terms and the initial profile. Review imported settings before searching, particularly custom places outside the metro catalog and older pay or date choices between presets.

Each rule returns a fact, setting, action, and rule ID. Read `rule_reasons` on a save or rejection event for the decision at search time. The backlog evaluates stored postings against the current criteria. A saved job remains available if a later edit would exclude it. Historical judgments remain visible on older jobs. New jobs have no model score and cannot satisfy automatic submission policies that require one.

## Run the offline checks

From the backend directory, run the synthetic demo and tests without provider credentials.

```sh
uv run python -m career_agent.finder run --criteria criteria.example.yaml --dry-run
uv run pytest -q tests/test_finder*.py
```

To evaluate private human decisions, set `FINDER_EVAL_DIR` to a directory outside the repository with `batch-*.jsonl` and `profiles/*.json`. The script reads the recorded baseline and uses the check date on each row. Only yes and no contribute to agreement. It reports maybes separately. The optional replay opens a copy of the application database read-only.

```sh
uv run python scripts/finder_human_eval.py
uv run python scripts/finder_human_eval.py --replay-copy "$DB_COPY" --profile "$PROFILE_ID"
```

Replay reports cumulative survivors in rule order. The saved cohorts have full posting text. The broader recorded cohort also includes rejected events that retain only a title, location, and employer. Missing fields pass, so that estimate cannot predict the number of live results. Listings discarded before the first recorded event cannot be reconstructed.
