# Finder to application review

Start the interview, upload your résumé and confirm your profile. **Plan** shows the roles, filters, sources and daily review pace. The first estimate uses the [30-day search sample](finder-scoring-supply.md#10-live-run-after-those-decisions-2-dec-2026-run-3a58762c) and scales down for shorter windows. Later visits show the last search count. Choose **Edit criteria** to adjust the search or **Start search** to begin. Finder saves matches beyond your chosen review pace of 1 to 1,000 jobs per day or week.

**Apply** opens when the search finds jobs. Choose **Yes** to proceed or **No** to skip a job. A job may need another answer or your approval of a draft. Dry runs never submit. **Setup** shows the confirmed interview alongside editable application answers. **Tracker** shows progress and manual steps.

Choose [how to handle cover letters](#cover-letters) in **Settings** or the interview.

The worker queues results for preparation even if you close the page. Opening Application review also queues eligible older jobs. Supported forms enter the Yes/No stack once prepared. The application pipeline gives access to specific review cards and earlier decisions. Start the local worker with `cd backend && uv run python3 -m career_agent.worker`. The worker and API must point at the same private `CAREER_DATA_DIR`.

`/finder/label` saves evaluation labels independently. Application review prioritizes labeled yeses and leaves labeled nos out of the review queue.

Fresh Finder settings select Chicago, the San Francisco Bay Area and New York City in that order, with a 30-day search window. Within each label group, the deck orders prepared cards by the selected locations and gives postings within the preferred age window priority within each location. The fresh preference is seven days. Edit these settings in Finder. Startups are eligible by default and **Prefer startups** is off. Existing saved Finder criteria take precedence over these defaults.

Freehire searches default to repeated Greenhouse, Ashby and Lever source filters. Turn off **Only jobs on supported application boards** for broader Freehire results. A Freehire source match still needs a supported employer URL. Finder resolves a single Freehire go-link, keeps the cleaned destination and ATS in the saved posting, and fills in older records on backlog read or preparation. Unresolved redirects have a short retry delay. Full-time, part-time, contract and temporary employment are eligible. Entry and Associate exclude internships.

## Private inputs

Keep the base resume PDF under the private data directory. The bundled `backend/apply-profile.example.json` provides Jason's intake defaults. Copy it to `$CAREER_DATA_DIR/apply-profile.json` to edit it, or merge the fields you need into an existing private profile. Add contact and document information in that private file. Explicit private values override bundled values. Private `standard_answers` run first, followed by bundled patterns that do not appear in the private rules. The first matching rule supplies the answer. Import the base resume in Finder for qualification facts. The PDF path selects an attachment. The stored profile facts supply writing evidence.

| Field | Meaning |
| --- | --- |
| `first_name`, `last_name`, `email`, `phone` | Application contact fields. |
| `location` | Object with `city`, `state` and `country`, or null for unknown. An explicit null clears the projected location for this workflow. |
| `linkedin_url`, `github_url`, `website` | Candidate-owned URLs, each nullable. |
| `work_authorized_us`, `needs_sponsorship` | Boolean US screening facts. Omit unknown facts. Generic questions require a known work country. |
| `start_date_offset_days` | Days after preparation to propose as the start date. Defaults to 14. |
| `salary_policy` | `posting_range`. Text fields use the advertised range. Numeric fields use its midpoint when units fit. |
| `salary_floor`, `salary_estimate_low`, `salary_estimate_high` | Editable fallback for a required numeric or explicitly requested range when the posting has no range. A suggested number uses the band midpoint. |
| `fallback_salary_text` | Optional suggestion shown for review when the pay question cannot be answered. |
| `previous_employers`, `current_company` | Employer facts used for screening answers. |
| `eeo_policy` | `decline`. Optional survey answers stay blank. A required survey needs an identifiable decline option or personal input. |
| `resume_pdf` | Absolute path inside the private directory, up to 5 MB. If omitted, the worker can use the selected original uploaded PDF. |
| `standard_answers` | Optional ordered list of screening answers. The bundled list covers clearance, citizenship, office and shift availability, travel and other screening answers. |

Each standard answer has a `match` array, an `answer`, an optional `flag` and an optional `note`. Each match term is a case-insensitive regex search on the question label after whitespace normalization. Plain words match as substrings. The first matching rule wins over answer memory. For select and radio controls the deck prefers an exact option label, then a unique prefix. Ambiguous choices stay blank. A note appears beside the answer. Set `answer` to `null` and `flag` to `true` to leave the field blank and show “Needs your answer” with your note. Personal consents and survey controls keep their existing handling. Current city and location questions use the respective profile values.

The file overlays the existing application profile for deck preparation. Missing facts stay unknown. Greenhouse cards include the hosted phone-country and education controls. The worker uses the profile country, or defaults to United States when the profile confirms US work authorization and the number validates as a US number. Education answers cite a single imported school record. Prep checks the public school and discipline lists. It prefers an exact label, then a unique match for the main subject or school. An offered “Other” needs review. Missing matches stay blank. Lever location searches use the city and verify the selected label against the hidden location record when available. A job-specific PDF replacement can be selected on the card. The worker verifies the selected bytes at upload.

## Review and cost

The worker fills known employer fields from your profile and saved answers. Opening a card or a manual row makes no model request. In Finder, **Yes** moves preparation and any needed answer drafting ahead of background work. A Yes on the labeling screen only records a label.

For a card with unanswered prose questions, **Yes, draft answers** starts writing and checking immediately. Review the result and fill any gaps. You can also enter your own answers. **Yes — Apply** authorizes the reviewed application and moves it ahead of background work. Submission requires separate permission. **No** skips the application. **Y** and **N** match the buttons. **E** opens the cover letter in template mode. Open **Tracker** to see submitted and in-progress applications.

After the cards, open a row under **Needs attention / manual** to see the worker’s reason, missing field labels, and any screenshot or readback. Workday cards use the public posting. The questions appear after Yes opens the employer form. If a question needs you, it returns at the end of the review stack. Choose **Continue application** to use your answer on the open tab, or **Answer later** to move it to the end again. Closing the application or restarting the worker requires manual follow-up.

**Save edits** records your corrections. Reusable answers become profile facts with the original text, card and field as evidence. Corrections retain earlier versions. A future draft that cites a card edit needs review. Personal decisions such as recording consent remain in that card’s history. **Yes** remembers eligible answers in scoped `apply_answer` records, including proposals accepted as shown.

**No** and **Confirm skip** record the posting and your reason in your profile. You can still see rejected cards in Tracker. Finder drops that vacancy from future review and keeps other roles at the same company. Choose **No manager roles** or **No software engineering roles** to move those roles down the list. Feedback adjusts ordering by up to eight points within a posting day. It also orders unscored jobs within that day. The original fit grade stays intact.

The decline policy uses a required pronouns field's explicit free-text opt-out when the employer supplies one. An optional “Other” follow-up is filled as inapplicable once the preceding selection rules it out. A draft about project results can cite the same resume evidence as the preceding project answer and stays visible for review. The browser checks that these follow-ups still refer to the reviewed questions before it fills them.

To record answers you already confirmed without approving a prepared card, use `python3 -m career_agent.apply_deck save <finder-id> --remember --edits '<JSON object keyed by field ID>'`. For choice questions, use the choice values listed by `apply_deck status <finder-id>`.

### Cover letters

Open **Settings** or the interview, choose an option under **Cover letters**, then select **Save choice**.

- **No cover letter** leaves the field empty. A required field needs your attention.
- **Attach a blank page** uses the same blank, one-page PDF for every required upload.
- **Use my PDF as-is** accepts an unencrypted PDF up to 5 MB, including a scanned or blank page. The file stays unchanged.
- **Use my text** replaces only `{company}` and `{role}`. Keep the result short enough for one page when a PDF is required.

These choices skip AI for cover letters. Check **Also include it when optional** to include a letter on optional fields. Otherwise, the app leaves those fields empty. For an upload, **Download PDF** gives you a copy for manual applications. A text-only field cannot accept a PDF.

### Cover letter template

**Use profile template settings** preserves the previous behavior. In template mode, use **Import my letter** in the interview or profile. Paste text or upload a PDF, DOCX, TXT or Markdown file. **Find swaps** sends the letter to your configured model once. **Mark manually** works offline. Check the highlighted text and choose **Edit swaps** to change it. **Confirm template** saves your version. Each job then fills `{company}`, `{role}`, `{name}` and the `{why_team}` sentence locally.

Fresh preparation uses the bundled `backend/letter-template.example.md` as the fallback. Use **Your application answers** to edit the template saved at `$CAREER_DATA_DIR/letter-template.md`. The approved letter fills `{role}` and `{company}` from the posting using string substitution. Custom templates can also use `{name}`. An older private template with `{reason}` or `{proof}` falls back to the bundled letter and shows a note on the card. Update the private template to use it again.

The deck proposes the rendered letter for job-specific free-text prompts such as “Why this company?” and “Anything else?” Review each proposal in its own field. Template rendering and profile lookups make zero model calls. Previously prepared cards retain their reviewed drafts. Edit an old draft on its card or refresh an eligible dry-run card with the CLI to pick up the latest template and intake.

## Browser execution

With `CAREER_ALLOW_SUBMIT` unset, the deck displays **DRY RUN — submit disabled**. **Y** approves the current card for a headless Chromium fill. The worker verifies the current public schema, fills approved fields, uploads attachments, reads back selected values and file hashes, and writes a full-page PNG to `$CAREER_DATA_DIR/apply-screenshots/finder-<id>.png`. Dry runs allow public reads and attachment transfers. The submit control is only sought in the live-dispatch branch. Form events and the Playwright route guard block application submission during preparation and dry-run filling.

**Dry run uses placeholder attachments** is the default for employer websites. Offline loopback fixtures can verify the exact selected letter. Each approved file field gets a generated one-page PDF with a generic filename. Readback verifies and records the SHA-256 of the actual placeholder. This applies to the resume, cover-letter PDF and manually replaced attachments. The reviewed prose still fills ordinary text fields. Set `CAREER_DRY_RUN_PLACEHOLDER_FILES=0` on the API and worker to skip dry-run uploads entirely. An unanswered required upload then needs manual attention. The deck uses original documents only when the accepted card authorizes submission and the worker has submission enabled.

In dry-run mode, **Yes, with missing answers** can queue a partial fill for inspection. Missing required answers prevent submission. A mismatch, closed form, login, captcha, redirect or unrecognized required control leads to **needs manual**. Browser results include a screenshot when Chromium could open the page. Application events and readback are available locally. A browser that fails to launch cannot produce a screenshot.

Start the API, worker and web app together using `python3 scripts/dev.py --live-submit` with the private `CAREER_DATA_DIR` set. To enable actual submission in a separately managed deployment, set `CAREER_ALLOW_SUBMIT=1` in the API and worker process environments and restart them. Use that environment for a CLI acceptance as well. Reload the deck and review its live banner before accepting. The accepted card freezes its submission authorization. Enabling the flag later does not upgrade a queued dry run. Live dispatch requires successful readback, one identified submit control and fresh employer confirmation. An uncertain attempt needs manual reconciliation. A subsequent worker startup never replays the click.

To run a second local stack, use a separate Git worktree and `CAREER_DATA_DIR`. Start it with `--web-port 43981 --api-port 43980` and open the web port printed by the script.

Greenhouse, Ashby and Lever use public form readers. Lever also needs the public application page for custom controls. A rate-limited Workday posting check can still create a card from the saved posting. Yes opens the verified employer destination and starts a single browser pass. If Workday requires an employer account or blocks access, the application goes to manual follow-up with the reason. Otherwise, the worker fills known answers, attaches the candidate’s resume and holds the same page open while waiting for any additional answers. The worker clicks Submit once on Review and records submission after receiving an application ID from the employer. iCIMS, SmartRecruiters, aggregators and verification challenges stay in manual follow-up. The tracker displays dry-run fills and confirmed submissions, with daily bars and cumulative lines alongside the existing Sankey.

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

Run the synthetic example from `backend/` with a fresh directory and the fixture ID. The offline CLI reads its profile and template from an isolated `deck-offline` subdirectory and uses local Chromium and a local employer form.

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

### Editing reusable answers and following up

Open **Your application answers** on `/apply` to edit contact details, reusable screening answers, salary settings, and the cover letter template. The form also surfaces frequent gaps observed during preparation. It saves individual changes in `$CAREER_DATA_DIR/apply-profile.json` and writes the template to `$CAREER_DATA_DIR/letter-template.md`. The bundled letter remains the fallback. Template substitutions are `{role}`, `{company}`, and optionally `{name}`. Edits apply to future preparations. Existing cards keep their saved proposals.

On `/apply` and `/tracker`, each **Needs attention / manual** row names the board (or the posting’s hostname) and gives the next step. Open the row for the posting link and your proposed materials. **Copy proposed answers** copies the full list. Choose a question under **Answers to copy** to copy just its value, or use **Copy proposed cover letter** for the letter. For an aggregator listing, follow its application link to the employer. Complete Workday email verification when the employer requests it. A completed dry run stays in the dry-run group, and a dry run with required gaps appears in manual follow-up.

### Subscription providers and retries

Anthropic remains the default. In **Settings** or **Career interview → Model and search**, select **Codex CLI** or **Claude Code CLI**, test the connection and save. For Claude Code, sign in with `claude auth login` using your Claude subscription. The server environment equivalent is `CAREER_MODEL_PROVIDER=claude`. CLI sign-in checks do not estimate remaining usage. Token counts appear in usage events when available. There is no automatic switch to a paid API.

Subscription Finder searches use your configured titles. Title, location, pay, experience and duplicate checks run before judging. A provider rate or usage error puts the affected Finder search or answer draft back in the worker queue. The worker honors a reported retry delay or reset time. Without a hint, rate errors start at five seconds and double up to fifteen minutes. Exhausted CLI usage defaults to a five-hour retry, or seven days for an explicit weekly limit. No delay applies before an error. Other work can continue. Keep the worker running or restart it to pick up queued retries.

The worker retries refused postings before resuming discovery. Discovery may repeat public board reads. Draft retries reuse completed steps for unchanged inputs under the same spending cap. Switching providers stops automatic replay under the new provider. These retries cover the app queue. Standalone model commands and explicit bulk backfills run outside it.

### Codex setup

To use your own ChatGPT plan for model calls, install
the [Codex CLI](https://learn.chatgpt.com/docs/non-interactive-mode) and put
`codex` on the backend user's PATH. Sign in with `codex login` on a machine with
a browser or `codex login --device-auth` on a headless machine. In the backend
environment or `.env`, set `CAREER_MODEL_PROVIDER=codex`,
then restart the backend and worker. Keep Codex's auth file
(`~/.codex/auth.json` when file storage is used) private and never commit it. [Codex authentication](https://learn.chatgpt.com/docs/auth)

The adapter runs one ephemeral, read-only CLI turn per model request from a
temporary directory. It skips user configuration, disables shell tools, hooks,
plugins and Codex web search, and asks for one structured response. The
application's existing harness executes and validates the proposed tool call.
Tool availability depends on the installed CLI. Each call has coding-agent
startup overhead and consumes the ChatGPT plan's Codex limits. The trace marks
subscription usage without a dollar amount. In Settings, open **Models and spending limits**
to change the Codex model. The default is `gpt-6.3-astra`. Form filling uses low
reasoning effort. Set `CAREER_CODEX_MODEL` to lock the choice. OpenAI recommends API-key
authentication for programmatic automation.
[Codex non-interactive mode](https://learn.chatgpt.com/docs/non-interactive-mode)

Codex model calls need neither an Anthropic key nor Anthropic token rates.
Finder can read public employer boards with any model provider.
Opportunity uses Anthropic server search only with the Anthropic provider.
Use Anthropic for experiments that enforce a USD model allowance. The Codex
adapter cannot enforce a subscription limit in dollars.
