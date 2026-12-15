# Finder job fields

Finder preserves the site's level wording in `JobRecord.site_seniority`. An empty string means there is no usable label. A site label describes what the site supplied and does not establish who assigned it. Finder keeps distinct, trimmed skill strings in source order in `skills`. Missing skills give an empty tuple.

Freehire stores trimmed top-level `category` and `department` strings. Missing or malformed values stay empty. A team name alone does not establish a department.

`source_location` keeps Freehire's trimmed location or joined cities before Finder appends countries. An empty string means neither supplied usable text. Older records and other sources default to `None`. `country_codes` keeps distinct ISO 3166-1 alpha-2 codes from `countries` in lowercase and source order, including codes from long lists. It defaults to an empty tuple. Display and filtering still use `location`.

## Source matrix

| Source | Level and employment | Workplace and location | Pay and publication | Minimum years and skills |
| --- | --- | --- | --- | --- |
| [Freehire job schema](https://freehire.me/docs/api) | `experience_level`, `employment_type` | `work_mode`, then `remote` if true. Use `location` or `cities` and append up to three `countries` when the list is short. | `salary.{min,max,currency,period}`, then enriched pay if bounds are missing. Use `posted_at`. | `enrichment.experience_years_min` and top-level `skills` |
| [SmartRecruiters postings](https://developers.smartrecruiters.com/docs/objects) | `experienceLevel.label`, `typeOfEmployment.label` | `location` supplies `city`, `region`, `country`, [`hybrid`](https://developers.smartrecruiters.com/changelog/jobs-api-posting-api-support-hybrid), `typeOfRemote` and `remote` when available. | [`compensation`](https://developers.smartrecruiters.com/changelog/posting-api-expose-compensation) uses `min`, `max`, `currency`, `period`. Use `releasedDate`. | Unknown |
| [Workable widget](https://help.workable.com/hc/en-us/articles/115012771647-Using-the-Workable-API-to-create-a-careers-page) and [job fields](https://workable.readme.io/reference/jobsshortcode) | `experience`, `employment_type` | `workplace_type`, then `telecommuting`. Read visible `locations`, single `location` or flat city, region and country fields. Array entries may use `state_code`, `country_name` or `country_code`. | `salary.{salary_from,salary_to,salary_currency}` has no assumed period. Use `published_on`. | Unknown. General `keywords` can include topics unrelated to skills. |
| [Ashby](https://developers.ashbyhq.com/docs/public-job-posting-api) via the employer feed | Level unknown, `employmentType` | `workplaceType`, `isRemote`, `location`, `secondaryLocations` and address country | `compensation.compensationTierSummary`, `publishedAt` | Unknown |
| [Greenhouse](https://docs.greenhouse.io/job-board.html) via the employer feed | Unknown | `location.name` and country when supplied. Workplace may be unknown. | Pay unknown. The adapter uses `first_published` when present. | Unknown |
| Lever via the seeded employer feed | Level unknown, `categories.commitment` | `workplaceType`, then positive `isRemote`. Use `categories.allLocations` or `categories.location` and append `country`. | `salaryRange.{min,max,currency,interval}` when both endpoints exist. `createdAt` converted to UTC is a creation date. | Read `descriptionPlain` or rendered `description` and the `lists` sections. |
| LinkedIn guest adapter, code inspection only | The adapter currently leaves level and employment unset. The supported level vocabulary is Internship, Entry Level, Associate, Mid-Senior Level, Director and Executive. | The search mode maps to on-site, remote or hybrid. Detail location falls back to the card. | Pay unknown. The card time element supplies `datetime`. | Detail description. |
| Workday, iCIMS, other external employers and aggregators reached through Freehire | Same fields as the Freehire row. Missing tags stay unknown. | Same location and mode as Freehire. | Same salary and date as Freehire. | Same description and skills as Freehire. The destination URL alone supplies no qualifications. |

## Which route owns a field

The direct public board route reads SmartRecruiters and Workable. Seeded boards read Greenhouse, Lever and Ashby. Finder gets board names from explicit seeds, workspace history, and the bundled list. Each public feed supplies the job fields. The separate MyGreenhouse adapter is disabled. Freehire can point to any of these sites, including a redirect or syndicator. Finder does not read additional job facts from the destination just because it recognizes the domain. The mapping above describes adapter output. Source coverage and the accuracy of supplied tags must be tested separately.

The title and employer come from the source listing. Lever uses `text`, `hostedUrl` and the board tenant. Freehire includes title, company, slug and application URL. The tenant, provider identifier, canonical URL, and normalized employer, title and location help identify repeat listings. Use explicit employer exclusions against the employer name. A board name alone is unreliable evidence about the employer.

Use a supplied level before inferring rank. This adapter change retains that evidence for matching. The existing filter still uses its earlier inference rules. Required experience remains an independent check. The low end of a required range controls the years check. Preferred qualifications and missing evidence need separate treatment. Work authorization, citizenship, sponsorship, clearance, employment terms, duties and skills can appear in the posting description on every route. Unknown authorization is distinct from a negative answer. Never infer citizenship from a work location or work permission.

## Limits and precedence

- Freehire's search facet `seniority` and `enrichment.seniority` do not populate the site label. Enriched employment also stays out of the employment tag. Enriched years must be a nonnegative integer. Zero is meaningful. The existing salary fallback uses `enrichment.salary_min`, `salary_max`, `salary_currency` and `salary_period` together. The record has no separate pay provenance field.
- SmartRecruiters detail fields take precedence only after the existing identity and visibility checks. Listing fields can fill omissions. Workable's public widget may omit fields documented for job detail. The adapter makes no extra requests to fill gaps.
- A false remote flag cannot distinguish hybrid from on-site. Conflicting location modes without a job-wide mode stay unknown. Finder omits long Freehire country lists from `location` so broad coverage does not imply a particular local site.
- Publication dates never fall back to edit or collection times. Pay keeps its stated currency and period. A lower bound alone gives no ceiling.
- `SeedBoards` receives normalized rows from `employer_boards.read_board`. It passes through `source_posted_at`, `employment_type`, `remote_status`, `location`, `salary` and optional `site_seniority`, `experience_years_min`, `skills`. The current Ashby and Greenhouse feeds omit those last three. Employer-defined metadata has no uniform level mapping.

## Synthetic regressions

| Input in `backend/tests/test_site_fields.py` | Before | After |
| --- | --- | --- |
| Freehire full-time with enriched internship | Internship | Full-time |
| Freehire city array with a null and Paris | Type error | Paris |
| Workable hybrid location with telecommuting enabled | Remote | Hybrid |
| SmartRecruiters detail omits listing employment and release date | Both lost | Both retained |
| Site level and skill fields | No record fields | Site wording and ordered skills where supplied |
