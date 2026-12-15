# Interview coverage

Run the offline replay from the repository root. Point it at a private directory with `criteria-schema.json` and `profiles/*.json`. The report numbers profiles in filename order. Keep it local.

```sh
timeout 60 uv run --project backend --locked python scripts/interview_eval.py "$PRIVATE_DIR" --questions --complete
```

## What the counts mean

The baseline calls the original `onboarding.questions` and `onboarding.answer` functions for a fresh user without a résumé. It counts the 11 first-run questions in `web/app/interview/queue.ts`, including skips. It excludes optional stories and application controls. The score gives credit for exact role titles and a single tier of places. A flat list loses the boundaries between tiers. A yes or no about authorization cannot identify a person's citizenship or visa category.

The new replay sends grouped text through `interview_text.extract`. Each reply combines common phrases or uses the option names on the chips. The replay accepts the documented defaults for how to read ranges, posting age, skipped jobs, company history, and company exclusions. The reported turn count measures scripted replies. It does not measure speech recognition accuracy or predict the number of clarifications a person will need.

Each criterion counts once. A list counts as one correct answer only if every item and its position match. The optional per-family ceiling counts when the reference supplies it. The replay validates the assembled profile against the external schema. It checks the display name, summary, externally assigned ID, and initial version separately. The optional `$schema` URI points to a local file and carries no candidate information.

With `--complete`, the replay uses a temporary store per person. It sends seven replies through the intake API, follows the first pending field as the UI does, confirms once, and reloads the saved profile. This run combines roles and levels in one answer. It supplements every person with the same fictional contact details, experience note, application answers, and pace of 100 jobs per week. The extra answers let the test finish without guessing any real person's details.

## Application questions

The `--questions` report lists 20 common questions per person. Seven ask about US citizenship and eligibility, sponsorship, degree, clearance held and willingness to obtain it, and relevant experience. The other 13 come from `backend/onboarding_questions.json` and require details outside the criteria contract. The report treats a visa category alone as insufficient evidence for a citizenship or job authorization answer.

A separate check measures the drafter on the repository's nine Ashby, Greenhouse, and Lever captures under `backend/tests/fixtures/ats`. It calls `normalize_form` and `draft_form` with the posting country. It groups alternatives such as résumé upload and pasted text, excludes hidden fields, and counts an answer only when it needs no review. Use `--questions` for each person's full list of required questions marked `ready` or `ask`.

The profile-only check supplies US sponsorship and unambiguous US authorization. Visa holders still need to confirm authorization for the job. The check provides no résumé, personal contact information, saved answers, or consent. With `--complete`, the replay runs the same forms again with the saved application profile. Neither run attaches a résumé.

| Common question | What the criteria support |
| --- | --- |
| Do you need US sponsorship? | Explicit sponsorship setting for the combined question. Confirm separate time frames or visa details. |
| Are you authorized to work here? | Use unambiguous status for a US job. Confirm visa conditions, other countries, and questions tied to an unselected country. |
| What degree or clearance do you hold? | The criteria record the level. Ask for the school, subject, dates, or supporting details. |
| Where do you live? Would you relocate or commute on specific days? | Ask. Acceptable job locations and modes do not establish residence or a commitment to move. |
| What is your expected salary? | Ask. The minimum search salary is private. |
| How many years in this exact role, after graduation or with a particular tool? | Ask for evidence. The search profile records relevant years and a separate stretch allowance. |
| What are your legal name, contact details, links, employer, title, and work history? | Ask or import a résumé. A display name is insufficient. |
| When can you start? What notice or restrictive agreements apply? | Ask for application answers. |
| Why this employer? Have you worked here before? Do you agree to the terms? | Ask about the specific job, employer history, and consent. |
| What should we report for voluntary disclosures? | Ask for the person's preferences. |

The same limits apply to the additional Workday questions in `backend/onboarding_questions.json`. Address, postal code, prior employers, education dates, referral source, and disclosure choices need separate evidence.

## Adversarial replay

Use a private directory outside this repository. Put one UTF-8 file per speaker in `transcripts/*.txt`, one reply per line. In `keys/<same stem>.json`, put the explicitly supplied field values in `expected` and the names of corrected fields in `corrections`. Freeze both directories before comparing versions.

```sh
umask 077
timeout 60 uv run --project backend --locked python scripts/adversarial_eval.py "$PRIVATE_DIR" --report "$PRIVATE_DIR/results.json"
```

Each speaker gets a new temporary workspace. The replay posts replies in order and reloads the intake before scoring. It reads keys only after all replays finish. Compare the printed SHA-256 across runs. Reports contain private values.

Only extracted fields count. The score ignores profile metadata and free-form summaries, treats unordered selections as sets, preserves location tiers, and compares phone digits. A wrong value loses one point and a missing value earns zero. Extra fields lose one point each. A correction counts only when the final value matches and has no open issue.

Turns count fixed user replies. Repetitions count reuse of the first unresolved field before a reply, even if the surrounding prompt changed. Neither metric measures time to completion. Check readiness separately. A speaker who skips a required answer should still have an incomplete profile.
