# Finder to application review

Choose **Yes** in Finder to save the opening and queue preparation. Open **Apply** from the home page. **Prepare N** picks up earlier saved openings. The existing local worker processes cards one at a time. The worker and API must point at the same private `CAREER_DATA_DIR`. Start the worker with `cd backend && uv run python3 -m career_agent.worker`.

Freehire searches default to repeated Greenhouse, Ashby and Lever source filters. Turn off **Only jobs I can auto-apply to** for broader Freehire results. A Freehire source match still needs a supported employer URL. Finder resolves a single Freehire go-link, keeps the cleaned destination and ATS in the saved posting, and fills in older records on backlog read or preparation. Unresolved redirects have a short retry delay. Full-time, part-time, contract and temporary employment are eligible. Entry and Associate exclude internships.

## Private inputs

Keep the base resume PDF under the private data directory. Copy `backend/apply-profile.example.json` to `$CAREER_DATA_DIR/apply-profile.json` and replace its fictional values. Import the base resume in Finder for qualification facts. The PDF path selects an attachment. The stored profile facts supply writing evidence.

| Field | Meaning |
| --- | --- |
| `first_name`, `last_name`, `email`, `phone` | Application contact fields. |
| `location` | Object with `city`, `state` and `country`, or null for unknown. An explicit null clears the projected location for this workflow. |
| `linkedin_url`, `github_url`, `website` | Candidate-owned URLs, each nullable. |
| `work_authorized_us`, `needs_sponsorship` | Boolean US screening facts. Omit unknown facts. Generic questions require a known work country. |
| `start_date_offset_days` | Days after preparation to propose as the start date. Defaults to 14. |
| `salary_policy` | `posting_range`. Text fields use the advertised range. Numeric fields use its midpoint when units fit. |
| `fallback_salary_text` | Optional suggestion shown for review when the pay question cannot be answered. |
| `eeo_policy` | `decline`. Optional survey answers stay blank. A required survey needs an identifiable decline option or personal input. |
| `resume_pdf` | Absolute path inside the private directory, up to 5 MB. If omitted, the worker can use the selected original uploaded PDF. |
| `standard_answers` | Optional ordered list of screening answers. The fictional profile example includes experience, startup work, relocation and travel. |

Each standard answer has a `match` array, an `answer`, an optional `flag` and an optional `note`. Each match term is a case-insensitive regex search on the question label after whitespace normalization. Plain words match as substrings. The first matching rule wins over answer memory. For select and radio controls the deck prefers an exact option label, then a unique prefix. Ambiguous choices stay blank. A note appears beside the answer. Set `answer` to `null` and `flag` to `true` to leave the field blank and show “Needs your answer” with your note. Personal consents and survey controls keep their existing handling. Current city and location questions use the respective profile values.

The file overlays the existing application profile for deck preparation. Missing facts stay unknown. Greenhouse cards include the hosted phone-country and education controls. The worker uses the profile country, or defaults to United States when the profile confirms US work authorization and the number validates as a US number. Education answers cite a single imported school record. Prep checks the public school and discipline lists. It prefers an exact label, then a unique match for the main subject or school. An offered “Other” needs review. Missing matches stay blank. Lever location searches use the city and verify the selected label against the hidden location record when available. A job-specific PDF replacement can be selected on the card. The worker verifies the selected bytes at upload.

## Review and cost

The card shows the employer posting, score, cover letter, questions, sources and required gaps. **E** focuses the letter when present. Edit individual fields, then **Save edits** or **Accept**. The worker renders the final letter as a one-page PDF when an upload uses it. A text-only field receives the reviewed text directly. **N** opens skip reasons. Both Finder and Apply save the reason to the Finder job. The already-applied notice also considers a previously accepted deck card at the same employer. A prior card acceptance can therefore produce a notice before any employer submission.

Answer memory lives in scoped `apply_answer` records. Select **Save eligible answers for reuse** before saving or accepting in the web deck to remember reusable answers. On CLI acceptance, both the default and `--no-remember` keep edits on this card. Pass `--remember` to opt in. Previously stored memory remains available. Salary, legal status, personal consent, demographic choices and employer-specific motivation require the current profile, posting or personal decision.

### Cover letter template

Copy `backend/letter-template.example.md` to `$CAREER_DATA_DIR/letter-template.md`. Write the greeting, paragraphs and sign-off as plain text. Use `{company}` and `{role}` for the posting's company and title, and `{name}` for the name in the application profile. Put the sentence frame and punctuation in the template, for example `What stands out to me is {reason}.` If your existing template puts `{reason}` on its own, replace that slot with the framed sentence. Place `{proof}` where you want your evidence. Finish with a line containing `## Proof points`, followed by one `- id: text` line per proof. Use unique IDs without spaces. Order the proofs with your preferred fallback first.

For a form with a cover-letter upload or text field, one call to `CAREER_COVER_MODEL` selects a proof ID and supplies a noun phrase about the employer’s posted work. The target is 12–20 words, with a maximum of 30. The phrase may start lowercase and must omit numbers, first-person language, applicant claims and references to the proof. The deck strips a trailing period and checks for five-word lifts from the posting or proofs. An invalid selection gets one retry with the specific validation error. If it fails again, the deck inserts “the {role} work described in the posting”, selects the first proof and flags the card for review. The selected proof goes into `{proof}` verbatim. The card shows its ID, and you can edit the assembled letter before acceptance.

Removing the private template restores the existing generated letter and adds “No letter template; using generated letter” to the card. That writer drafts the letter and free-text answers together, then checks them against profile evidence. With a template or a form without a letter field, free-text questions use their own drafting and evidence checks. A form without a letter field incurs zero letter calls. The existing charge ledger, `CAREER_RUN_CAP_USD` and `CAREER_TOTAL_CAP_USD` apply.

## Browser execution

With `CAREER_ALLOW_SUBMIT` unset, the deck displays **DRY RUN — submit disabled**. **A** accepts the current card for a headless Chromium fill. The worker verifies the current public schema, fills approved fields, uploads attachments, reads back selected values and file hashes, and writes a full-page PNG to `$CAREER_DATA_DIR/apply-screenshots/finder-<id>.png`. Dry runs allow public reads and attachment transfers. The submit control is only sought in the live-dispatch branch. Form events and the Playwright route guard block application submission during preparation and dry-run filling.

**Dry run uses placeholder attachments** is the default. Each approved file field gets a generated one-page PDF with a generic filename. Readback verifies and records the SHA-256 of the actual placeholder. This applies to the resume, cover-letter PDF and manually replaced attachments. The reviewed prose still fills ordinary text fields. Set `CAREER_DRY_RUN_PLACEHOLDER_FILES=0` on the API and worker to skip dry-run uploads entirely. An unanswered required upload then needs manual attention. The deck uses original documents only when the accepted card authorizes submission and the worker has submission enabled.

**Accept anyway** can queue a partial fill for inspection. Missing required answers prevent submission. A mismatch, closed form, login, captcha, redirect or unrecognized required control leads to **needs manual**. Browser results include a screenshot when Chromium could open the page. Application events and readback are available locally. A browser that fails to launch cannot produce a screenshot.

To enable actual submission, the operator must explicitly set `CAREER_ALLOW_SUBMIT=1` in the API and worker process environments and restart them. Use that environment for a CLI acceptance as well. Reload the deck and review its live banner before accepting. The accepted card freezes its submission authorization. Enabling the flag later does not upgrade a queued dry run. Live dispatch requires successful readback, one identified submit control and fresh employer confirmation. An uncertain attempt needs manual reconciliation. A subsequent worker startup never replays the click.

Greenhouse, Ashby and Lever use the public form readers. Lever also needs the public application page for its custom controls. Workday, iCIMS, SmartRecruiters, aggregators, accounts, verification challenges and unrecognized controls require manual handling. The tracker keeps dry-run fills and confirmed submissions separate, with daily bars and cumulative lines alongside the existing Sankey.

Greenhouse preparation also reads the public hosted form for education and other controls missing from the board API. On its hosted uploader, readback requires a visible filename and completion without a progress indicator or error. An invisible reCAPTCHA badge appears as a submission-time risk on the card. A visible verification challenge still requires manual action. Ashby fills use the current field selectors after comparing the reviewed question identities, labels, types, options and requirements.

## CLI

`python -m career_agent.apply_deck questions` prints the private question bank as JSON, most frequently seen first. Each completed preparation records each unanswered label that needs input once, including optional questions marked for review. Re-preparing counts a new sighting. The record keeps the first and latest timestamps, count, and the latest example's label, control type, option labels, employer and Finder ID. Answered alternatives and skipped optional questions are excluded. Use `questions --offline` for the isolated fixture bank.

Run these from the worktree. Use an existing private data directory with the configured provider, an agreed spending cap and a real saved Finder ID for the operator test.

```sh
cd backend
export CAREER_DATA_DIR=/absolute/path/to/private-career-data
unset CAREER_ALLOW_SUBMIT
JOB_ID=123
uv run python3 -m career_agent.apply_deck prepare "$JOB_ID"
uv run python3 -m career_agent.apply_deck status "$JOB_ID"
uv run python3 -m career_agent.apply_deck accept "$JOB_ID"
uv run python3 -m career_agent.apply_deck status
```

The CLI takes the worker lease and executes only the requested card. Replace 123 with the Finder ID. To supply missing answers, pass `--edits '{"field-id":"answer"}'` at acceptance using IDs from the per-job status output. For an intentionally incomplete inspection use `--accept-anyway`. A failed preparation that reached **needs manual** before acceptance can be retried with `prepare`.

To retest an existing dry run after a form or drafting fix, use `prepare "$JOB_ID" --refresh` with submission disabled. This queues fresh writing and replaces the old draft and card-specific edits. Review the new card before accepting again. The tracker retains prior events and cumulative cost. A card previously authorized for real dispatch cannot be refreshed this way.

Run the synthetic example from `backend/` with a fresh directory and the fixture ID. The offline CLI reads its profile and template from an isolated `deck-offline` subdirectory and uses local Chromium and fake writing.

```sh
export CAREER_DATA_DIR="$(mktemp -d)"
mkdir -p "$CAREER_DATA_DIR/deck-offline"
cp letter-template.example.md "$CAREER_DATA_DIR/deck-offline/letter-template.md"
uv run python3 -m career_agent.apply_deck prepare 1 --offline
uv run python3 -m career_agent.apply_deck questions --offline
uv run python3 -m career_agent.apply_deck accept 1 --offline
uv run python3 -m career_agent.apply_deck status --offline
```

The API exposes `GET /apply-deck`, `POST /apply-deck/prepare`, `POST /apply-deck/<id>/decision`, `GET /apply-deck/<id>/screenshot` and `GET /apply-deck/activity`. Decisions check the card version. Private SQLite records of kinds `apply_card`, `apply_answer`, `question_bank` and `application` preserve the material, recurring questions, approval and tracker evidence. Compare one card’s required-field readback with its screenshot during the first operator test.
