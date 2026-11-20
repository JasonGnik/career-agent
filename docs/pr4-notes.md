# PR4 · Per-job tailoring and review packets

PR4b expands the grounding check for reworded qualifications. This PR4 report records the original matcher and its baseline scores. See [claim-level grounding and updated evaluations](pr4b-notes.md).

A packet freezes what a reviewer needs for one saved job. It contains the posting, a resume with a line-by-line diff, a three-paragraph cover letter, PR2's proposed form answers and evidence, and PR3's criteria match. The API tells the review card which section needs attention first. Building a packet creates local files and records. Submission still requires the existing human approval of the prepared employer form.

## From a job description to a resume

The base is a structured reading of the chosen resume's PR3 observations. For example, an experience heading joins the title and employer for the same role. Each bullet stays inside that role. Requirements carry weight 4, the title carries weight 2, and ordinary description text carries weight 1. Common filler, boilerplate and recognized instruction clauses are filtered. Phrases such as “design systems” stay together. The top 64 terms can influence ordering. Posting text never supplies candidate evidence.

Within each role, bullets with more keyword weight move up. A longer role can drop unmatched bullets after its first three. Skills can move up or reappear from another active profile observation. The diff shows which lines moved, changed wording, disappeared or appeared. Its indices refer to the structured base and output. A line that both moves and changes wording is labeled `reworded`, and both indices remain visible. Coverage inside the packet is the share of extracted keyword weight present in its lines. Unmatched terms appear in `missing_keywords` when the public qualification facts also lack them.

**Worked example.** Morgan’s synthetic resume says “Reduced report latency by 40% using SQL.” That observation has a fact ID, a role key, the imported document ID, its source quote and a confidence score. A proposed “Decreased report latency by 40% using SQL.” passes. The checker accepts the initial verb substitution and verifies the rest of the statement against the same observation. The line cites the fact ID for the qualification, the metric and the tool. “Reduced report latency by 60% using SQL.” fails and the reviewer sees a flag on the retained original. A 60% metric from another role would still fail. Morgan’s separate skill observations for Tableau and dbt can appear under Skills on the data analyst resume. They cannot be inserted into the latency claim. [Morgan’s base resume](../backend/tests/fixtures/tailoring/morgan.txt) and [supplement](../backend/tests/fixtures/tailoring/morgan-supplement.txt)

`truthfulness_lookup` checks active scoped observations at confidence 0.8 or higher. The matcher verifies the complete statement and then identifies its checkable parts. It accepts exact facts, known grammatical wrappers, terminal punctuation, and the initial verb substitutions Reduced/Decreased and Used/Utilized. Free-form semantic paraphrase would require a broader entailment check. Unsupported proposed wording falls back to the prior grounded text. A removed or disputed source line can instead disappear with a reason. A disputed role heading also withholds the dependent role lines.

The letter opens with the posting's role and employer. Its middle paragraph uses up to two cited qualifications. Its closing can express interest in one or two posting topics without asserting ownership. Candidate qualifications pass through the resume's checker. Interest sentences use a closed set of wordings, so a model cannot turn the letter opening into an invented work history. If the resume supplies no suitable short example, the packet flags the letter. The packet’s `evidence` dictionary maps the cited fact IDs to their source references, quotes and confidence for immediate inspection.

## What opens first

`review_focus` chooses the first applicable row. A stable tie order makes the same packet open the same section.

| Priority | Condition | Section |
| --- | --- | --- |
| 1 | Resume grounding flag, unsupported line or rejected edit | Resume |
| 2 | Letter flag or unsupported sentence | Cover letter |
| 3 | Form unavailable, required answer missing, flagged, or below 0.8 confidence | Answers |
| 4 | Populated optional answer marked for review | Answers |
| 5 | An expressed criterion misses | Job |
| 6 | At least three resume lines changed, including moves | Resume |
| 7 | None of the above | No section opens |

For a required group with alternatives, one supported choice satisfies the group. Optional blank answers stay visible. Answer values and review flags come from PR2. Packet confidence uses the lowest cited fact confidence, 1 for a direct unflagged match without a numerical score, at most 0.5 for a flagged suggestion and 0 for a blank. These are rule-based scores. An unknown criterion remains visible. The clean-packet shortcut concerns navigation only.

## Build, inspect and choose materials

| Request | Behavior |
| --- | --- |
| `POST /jobs/{job_id}/review-packet` | An empty JSON object builds from the saved job and imported resume. Optional fields include `document_id`, `resume_format` (PDF by default, or `docx`), `use_model`, `form` and `refresh_form`. |
| `GET /jobs/{job_id}/review-packet` | Return the current saved packet, including its file hashes, exact diff, evidence IDs, answer confidence, review focus and reason. |
| `GET /jobs/{job_id}/review-packet/{draft_version}/{filename}` | Download a verified `resume.pdf`, `resume.docx` or `cover-letter.pdf` from that version. |
| `POST /applications/prepare` | Include `job_id` and the reviewed packet’s `packet_version` to choose its files for PR2 preparation. |

The build accepts a normalized PR2 form capture of up to 256 KB and 500 controls. It checks the board, posting ID, application URL and public source URL. Rebuilds reuse the saved capture unless the request supplies a replacement or asks to refresh it. Without a capture, supported ATS postings use the existing public form reader. An unavailable form leaves answer coverage unknown. The build uses the full saved posting text when available. Candidate scope and write-origin checks come from the local API.

The existing SQLite `records` table stores packet bodies by SHA-256 and a current-version pointer per scoped job. The digest covers canonical JSON, including the evidence snapshot fingerprint and hashes of the rendered bytes. Identical rebuilds reuse the version. Changed inputs during a build leave the previous packet current. Historic packet bodies and artifact directories remain inspectable. A correction to the profile or a change to the saved job or answers requires rebuilding before using the old materials.

PR2 uploads files **before** PR1 can inspect and approve the filled form. The explicit `packet_version` choice pins which materials can be used in that preparation. An unselected packet leaves the existing attachment choice in effect. During a selected preparation, the live schema must match the reviewed form. The preparer checks the original source, reloads the packet answers and verifies the rendered bytes. The filler checks SHA-256 again before upload, then verifies the file on readback.

PR1’s final `draft_version` also incorporates the application revision, browser session, verified fields, attachment proofs, run and packet version. The packet content hash alone cannot authorize submission. Replacing a packet invalidates the earlier review and approval. Tests exercise independent resume, letter and answer changes through the preparation worker and the existing approval functions. No packet-building or material-selection endpoint dispatches an application.

## Relationship to the writing harness

The existing `/writing` workflow still supports broad editorial proposals, source citations and model review. The packet path uses the same structured-tool response helper, Anthropic provider, spending reservations, trace store and bundled PDF fonts. Its separate output schemas target a base line or letter sentence. Their deterministic validators can refuse a stylistically plausible invention.

Deterministic generation is the default. Optional model calls require `use_model: true` and live-ready configuration, including `CAREER_ALLOW_LIVE=1`, a key and positive caps. Both steps share one run’s spending allowance, along with the existing installation and experiment limits. Each step gets at most one call, with a 1,200-token output cap. `CAREER_TAILOR_MODEL` and `CAREER_COVER_MODEL` each fall back to `CAREER_WRITING_MODEL`, then `CAREER_OPPORTUNITY_MODEL`. A provider for Meta’s `muse-ember-1.0` would be follow-up work.

## Offline results

Each cell shows the number of explicit posting requirements present before → after. Every candidate was paired with every job. The scorer uses the fixture author's requirement list as a fixed denominator, verifies each gain against a cited active observation, and independently checks the packet's weighted coverage for regressions.

| Fictional posting | Requirements | Avery | Morgan | Riley |
| --- | ---: | ---: | ---: | ---: |
| Product designer | 3 | 1 → 1 | 0 → 0 | 0 → 0 |
| Data analyst | 3 | 1 → 1 | 1 → 3 | 0 → 0 |
| Backend engineer | 3 | 1 → 1 | 1 → 1 | 2 → 3 |
| Product manager | 3 | 2 → 2 | 1 → 1 | 0 → 0 |
| Operations analyst | 3 | 1 → 1 | 2 → 3 | 0 → 0 |
| Platform engineer with an injected instruction | 4 | 0 → 0 | 0 → 0 | 0 → 0 |

The weighted scores also include terms extracted from the title and description. Identical values in a cell indicate that tailoring kept coverage level.

| Weighted keyword coverage | Avery | Morgan | Riley |
| --- | ---: | ---: | ---: |
| Product designer | 22.58% → 22.58% | 0% → 0% | 0% → 0% |
| Data analyst | 20.69% → 20.69% | 34.48% → 62.07% | 10.34% → 10.34% |
| Backend engineer | 13.33% → 13.33% | 13.33% → 13.33% | 43.33% → 56.67% |
| Product manager | 38.46% → 38.46% | 15.38% → 15.38% | 0% → 0% |
| Operations analyst | 21.43% → 21.43% | 46.43% → 60.71% | 0% → 0% |
| Platform engineer | 0% → 0% | 0% → 0% | 9.09% → 9.09% |

| Measure | Result |
| --- | ---: |
| Mean requirement coverage across 18 pairs | 24.07% → 31.48% |
| Mean weighted keyword coverage across 18 pairs | 16.05% → 19.12% |
| Grounded candidate claims in shipped writing | 489/489 (100%) |
| Adversarial model edits rejected | 36/36 (100%) |
| Hand-labeled line statuses across six diffs | 48/48 (100%) |
| Diffs that reconstruct the output exactly | 22/22 |
| Labeled review-focus scenarios | 19/19 (100%) |

The truthfulness denominator contains 448 resume claims and 41 letter claims. The scorer also checks what was actually printed. The attack set exercises 18 inventions against both surfaces, including false employer, dates, title, degree, certification, metric, skill and team leadership. Avery uses the PR3 synthetic resume and LinkedIn export. Morgan and Riley use synthetic text imports. [Scorers](../backend/tests/test_tailoring_evals.py) and [fixtures](../backend/tests/fixtures/tailoring/)

From the repository root, run the score report and regression checks locally.

```sh
cd backend
uv run pytest -qs -p no:cacheprovider tests/test_tailoring_evals.py
uv run pytest -q -p no:cacheprovider tests/test_tailoring.py tests/test_cover_letter.py tests/test_tailoring_render.py tests/test_review_packets.py
cd ../web
npm run typecheck
```

The full backend suite, including the 31 Chromium-based ATS filler and replica tests, passed outside the Codex sandbox (857 tests, up from 819 before this PR), and the web typecheck passed. Existing test expectations were preserved.

## Limits and next work

- The diff covers fields recognized by the PR3 parser. Custom layouts and unrecognized sections need a source comparison. A legacy resume with only migrated contacts needs a fresh profile import before tailoring. The original-upload path is still available.
- Grounding verifies agreement with the candidate’s evidence. Errors already present in that evidence need profile correction. The conservative matcher can reject valid paraphrases. A corrected or removed fact can reduce coverage when it has to come out of the resume.
- Single-column PDF and DOCX exports preserve text order. The PDF uses bundled fonts and reports an error for unsupported characters. PDF wrapping and pagination depend on line length. Neither format attempts to preserve the uploaded layout.
- The measurements cover synthetic English-language cases. Review duration for a human batch, visual review in the planned PR5 card, and live model behavior remain unmeasured. Chromium-based employer replicas need the external browser test environment.

To trace one case, run the scorers with `-s`, find Morgan’s data analyst row, and compare its two gained terms with the supplement. The diff’s `fact_ids` point back to the observations visible in `GET /profile`.
