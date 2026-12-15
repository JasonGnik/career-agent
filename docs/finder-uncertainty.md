# Finder decisions under uncertainty

A definite mismatch still cuts a posting, even when another check is uncertain. Otherwise a disputed check yields `maybe` and a short reason. The rules run locally on posting data. They use no provider or model.

## Per-user settings

| Boolean on Selections and Criteria | Default | Suggested checkbox |
| --- | --- | --- |
| `strict_seniority` | false | Exclude jobs with conflicting seniority evidence |
| `require_published_floor` | false | Require a published annual USD base minimum at or above my floor |
| `strict_territory` | false | Exclude jobs where only a territory or region supports my country choice |

Use the existing Finder criteria form and save the complete selections through `PUT /finder/criteria`. Read them back with `GET /finder/criteria?view=selections`. Older records get the defaults. Both conversion directions preserve the fields. The scoped `settings/finder_criteria` record and active `criteria.finder` user-edit fact store the same payload. The run freezes the derived criteria. These controls belong to each searcher's saved criteria and do not change other accounts or work authorization.

## Precedence

1. **Seniority.** The recognized site tag remains the displayed level. A conflicting explicit title, stated role, company-wide strategy responsibility or definite experience minimum warrants review when one reading fits the selection. A short minimum can make an early-career search plausible despite a Mid-Senior tag. A high minimum can dispute a junior tag. The lower bound of a required range counts. Preferred years do not. An explicit personal experience window or separate numeric cap still applies. The stage-derived cap alone can be disputed. Without a usable tag the existing title, posting and years checks apply. Management duties, direct reports and team size alone never disqualify anyone.
2. **Pay.** With a positive salary floor, a comparable annual USD base maximum below the floor cuts. A range reaching the floor passes. Total compensation or on-target earnings alone leave base pay unclear, even if a feed supplies an unlabeled annual amount. An explicit base band takes priority. The existing strict switch requires a comparable published lower bound meeting the floor. Zero disables the floor.
3. **Location.** Explicit residence restrictions take priority. An incompatible country is a cut. When only an associated territory supports a country selection, ask the candidate to verify eligibility. An explicit US state remains within a US search.

The strict seniority and territory switches cut the corresponding disputed cases. They do not reject every missing field.

The decision card lists conflicting evidence as uncertain and omits it from confirmed matches.

## Required responsibilities

Select direct reports, daily operations or revenue responsibility only when the candidate requires that duty. A clear contradiction excludes the posting. Missing evidence leaves it visible for review. Empty selections impose no supervisory or individual-contributor requirement.
