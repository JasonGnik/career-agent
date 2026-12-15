# Interview evaluation

The evaluation sends fictional résumés through the production Anthropic provider. It saves answers, confirms the profile, and reads the application profile again. It never sends an application.

## Reproduce a run

Set `ANTHROPIC_API_KEY` in your shell and leave submission disabled. Use a dedicated, gitignored ledger for the whole experiment. The cap applies across runs that share the ledger. A new ledger starts a new allowance. Choose a new report name for each run.

```sh
uv run --project backend --locked python scripts/interview_eval.py \
  --cap 0.50 --structured --report artifacts/interview/standard.json
uv run --project backend --locked python scripts/interview_eval.py \
  --cap 0.50 --structured --dictated --report artifacts/interview/alternate.json
```

To repeat the original text interview, remove `--structured` and choose new report names. With structured answers, `--dictated` changes only the résumé layout.

Use `--cases implementation nurse welder marketing analyst` for a smaller run. The script writes one record per candidate and aggregate totals. The ledger contains only generated fixtures, session state, and accounting events. Keep it local. All candidates share one ledger with distinct scopes. A failed confirmation, model fallback, cost mismatch, unsupported credential claim, or unexpected disclosure fails the tap replay.

For the offline checks, run the following commands.

```sh
(cd backend && uv run --locked pytest -q tests/test_eval_text_interview.py)
uv run --project backend --locked python scripts/application_readiness.py
```

The second command checks nine saved employer forms separately. Its synthetic profile and job-specific answers exercise the application handoff. Some employer attestations and ambiguous controls still require human review.

## What the numbers measure

The 16 careers span healthcare, welding, marketing, analytics, implementation, teaching, logistics, design, accounting, food service, electrical work, translation, chemistry, recruiting, software, and equipment maintenance. Four answer patterns vary location, eligibility, pay, and seniority. The alternate run changes résumé layouts. In text mode it also removes punctuation and adds corrections. Both runs use the same answer key. Neither uses recordings.

The text scripts deliberately leave out two postal codes, two review targets, and one travel preference. Follow-ups use the original topic reply with the missing detail restored. The scorer stops after four total rounds or 30 questions. Every row counts, including failures. The scorer keeps the last visible draft if a request fails.

- **Coverage** counts the 1,008 expected fields present across 16 sessions. **Correct** compares those fields to the answer key. It checks every target title in order and the order of location tiers. It accepts ties in any order, case and punctuation changes, equivalent phone and month formats, and additional skills. Extra days on month-only employment dates count as wrong.
- **Omissions** count invented values for fields the candidate left blank, such as an employer-facing salary, a reference, a link, or an EEO answer. They earn no credit toward coverage.
- **Schema** counts populated interview keys and the full application schema after confirmation. Defaults and deliberate empty selections count as resolved interview keys. Application counts include the fields a person may withhold. The expected application values exclude employer-specific answers that require a live posting.
- **Writing** awards five points per session for concise first-person prose, a distinct short summary, a named résumé skill, a measurable achievement, and no flagged filler or unexpected numerals. This proxy can penalize legitimate dates and miss unsupported claims. It cannot judge style like a reader.
- **Adjacent** checks distinct titles against a separate, occupation-specific vocabulary. It excludes exact requests and divides matching suggestions by the number proposed, with a minimum denominator of three. The vocabulary stays out of model input. This lexical check can miss valid alternatives or credit a near-synonym. It does not measure hiring likelihood.
- **Cost** sums the provider's reported usage at the repository's model rates, including cache reads and writes. The report separates any unsettled reservations and checks the draft cost against settled charges.

## How the tap replay works

The structured run uses the same résumés, scoring key, and matching rules as the text run. The model sees only the résumé. Each scripted answer uses the interview's `Turn(edits=...)` API. The script accepts up to eight suggested titles, excluding exact targets. The adjacent score covers the model suggestions. The browser also offers local suggestions.

The script supplies full contact and address details, the travel limit, and the review pace on the first pass. It leaves work history, education details, résumé skills, and summary writing to the importer. Half the candidates decline every disclosure. The others leave all six blank.

The report separates three checks.

1. `first_correct` counts matches before review. `first_gaps` counts required fields and conflicts at that point.
2. `reviewed_correct` counts matches after scripted edits in **Review your profile**. Each candidate adds a skill and a preferred travel limit below the maximum. Some also add a link, tie two places, or set specific extra years and a letter voice. These answers come from a fixed script. The scorer never supplies corrections.
3. `correct` counts matches after confirmation and a fresh read. `application_checks` and `application_errors` cover the separate application profile.

One question counts one scripted screen, including a skipped disclosure. Counts exclude the résumé upload and review edits. The script bypasses the browser. Measure taps and elapsed time with Playwright separately.

## Measured progress

The baseline was the first text extractor on this branch. It used the same model and scripts as subsequent versions. The earlier paid call was a different interaction, so its price is excluded. Unless marked as a median, each row covers one run of all 16 scripted sessions with `claude-haiku-5-5`. Questions and follow-up rounds are totals across the sessions. Follow-up rounds exclude the opening round.

| Version | Confirmed | Present | Correct | Omissions violated | Questions | Follow-up rounds | Writing | Adjacent | Total USD |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| First text extractor | 8 | 963 | 877 | 37 | 186 | 30 | 90.0% | 25.0% | 0.05474 |
| Explicit limits and title suggestions | 14 | 1,004 | 994 | 6 | 147 | 15 | 88.8% | 96.4% | 0.03411 |
| Contact and EEO handling | 16 | 1,004 | 998 | 0 | 138 | 9 | 82.5% | 93.8% | 0.02895 |
| Evidence for skips and writing instructions | 14 | 1,008 | 1,001 | 0 | 149 | 18 | 100% | 95.3% | 0.03579 |
| Link handling and grounded postal codes | 16 | 1,007 | 1,005 | 0 | 133 | 4 | 100% | 96.4% | 0.02303 |
| Alternate role functions and contact parsing | 15 | 1,007 | 1,004 | 0 | 136 | 8 | 100% | 92.2% | 0.02400 |
| Same version, second trial | 14 | 964 | 960 | 0 | 135 | 7 | 95.0% | 92.2% | 0.02329 |
| Travel evidence and retry, median of five runs | 16 | 1,008 | 1,007 | 0 | 135 | 6 | 98.8% | 96.9% | 0.02453 |
| Derive families from selected titles | 16 | 1,007 | 1,006 | 0 | 134 | 5 | 100% | 98.4% | 0.02267 |
| Same version, second trial | 16 | 1,008 | 1,008 | 0 | 137 | 7 | 100% | 94.3% | 0.02420 |
| Same version, unpunctuated answers | 16 | 1,007 | 1,005 | 0 | 136 | 7 | 98.8% | 85.9% | 0.02445 |

The five-run check produced 1,006 to 1,008 correct fields per run. One recruiter session hit the follow-up limit for relocation. In the next two typed trials, 20 people finished in eight questions and 12 answered one extra round. One trial missed the marketer's duties and misranked the electrician's locations. Both trials saved 416 of 464 application fields. The remaining fields included intentionally withheld answers and employer-specific questions. The two runs matched all 848 application checks. The alternate-layout run changed one phone number, missed a credential, and missed one posting-dependent salary.

Manual inspection caught two nurse summaries that upgraded listed skills into certifications. The writing score in the table missed them. The revised scorer flags unsupported certification or license claims separately and deducts the grounding point. The benchmark fails if it detects one.

## Replay after phone and credential checks

| Inputs | Confirmed | Present | Correct | Questions | Follow-up rounds | Writing | Adjacent | Total USD |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Typed | 16 | 1,007 | 1,006 | 135 | 5 | 98.8% | 98.4% | 0.02239 |
| Unpunctuated, alternate layout | 16 | 1,003 | 1,000 | 136 | 7 | 96.3% | 92.7% | 0.02404 |

All 32 sessions reached confirmation with zero required gaps. Twenty needed eight answers, nine needed nine, and three needed ten. The scorer detected no unwanted disclosures, unsupported credential claims, or cost mismatches. Each interview cost $0.00110 to $0.00207, with a mean of $0.00145. The shared ledger across experiments, probes, and retries recorded $0.62242 for 566 metered calls with no outstanding reservations.

The two runs matched 2,006 of 2,016 expected fields. The typed run missed a portfolio and mismatched a credential. The alternate run omitted a past job's five fields and mismatched one stretch setting, one recency setting, and one location ranking. The saved profiles matched 847 of 848 application checks. The missing portfolio accounted for the difference.

The implementation case retained every requested title, the ordered location tiers, and all scored facts in both runs. Examples of proposed roles included Technical Account Manager, Customer Success Engineer, Email Marketing Manager, Care Coordinator, Pipefitter, and Risk Analyst. The model sometimes returned variants of requested titles. Review suggestions before using them.

The runs measure a small, repeatedly inspected US sample with synthetic résumés. They do not establish accuracy for unseen candidates, prose without review, international forms, or the time a person needs to answer.

## Release check after integrating the updated application schema

The application profile now includes cover letter preferences, bringing its size to 31 fields. The first integration run exposed a conflict between elapsed employment dates and stated experience. The local parser now prefers a single explicit total. The model reads the original résumé independently of the local parser.

| Inputs | Confirmed | Present | Correct | Questions | Follow-up rounds | Writing | Adjacent | Total USD |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Typed | 16 | 1,007 | 1,005 | 138 | 8 | 100% | 92.2% | 0.02461 |
| Unpunctuated, alternate layout | 16 | 1,008 | 1,004 | 134 | 5 | 96.3% | 94.8% | 0.02232 |

All 32 confirmed with zero required gaps. Twenty-two finished in eight questions. The mean was 8.5 questions and $0.00147. The ledger matched every displayed cost and totaled $0.71627 across evaluation iterations. No disclosure or credential guard failed.

Of 2,016 expected facts, 2,015 were present and 2,009 matched. The typed run missed one previous job’s duties, misread a current job start and ranked one location incorrectly. The alternate layout had two seniority errors, one current job start error and one relocation error. That relocation answer was the only mismatch in 896 saved application checks. These checks include the explicitly provided letter preferences. The fixed script is useful for regression testing, but a new applicant still needs to review the proposed answers.

### Adjacent titles

The model proposes three to five titles based on demonstrated work, skills, credentials, seniority and direction. It receives no list of occupations from the scorer. The interview keeps requested titles separate from suggestions. On each edit, Finder derives categories from the remaining titles. Exact titles outside the category list survive as custom searches. Review is the approval step. Suggestions can be removed independently before publishing.

## Structured answers after the tap redesign

Each row covers one run of 16 candidates with `claude-haiku-5-5`. All 32 confirmed with zero required gaps before or after review. Each layout used 452 scripted screens and 60 optional review edits.

| Résumé layout | Correct before review | Correct after reload | Application checks passed | Writing | Adjacent | Total USD |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Standard | 948 | 1,008 | 448 | 97.5% | 96.4% | 0.0158541 |
| Alternate | 948 | 1,008 | 448 | 97.5% | 93.2% | 0.0161455 |

Across the two layouts, the last text release matched 2,009 of 2,016 expected fields and 895 of 896 application checks. The structured replay matched 2,016 fields and 896 application checks. The model processed one résumé per candidate. No disclosure, credential, or accounting check failed.

Earlier trials exposed two failures. The model sometimes returned no adjacent suggestions without a target title. One alternate résumé lost a previous job and changed the current start date. The upload prompt now requests suggestions before title selection. The local parser recognizes aligned job columns. The shared evaluation ledger recorded $0.1436106 for 146 calls across all trials with no outstanding reservations.
