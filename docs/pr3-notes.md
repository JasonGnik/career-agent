# PR 3 · Career interview and candidate profile

Open **Career profile** to upload a resume and the PDF from LinkedIn’s **Save to PDF** menu. Both imports and the interview run locally. Each fact shows its source, quote and confidence. Selecting a correction records a new fact and retains the previous evidence. The Applications review card shows each expressed criterion, its result, and the supporting posting detail when available.

## Fixture results

The import scorer compares exact field paths and values with independently specified JSON for four synthetic documents. It also checks that every quote occurs in the extracted source text. Precision is correct predictions divided by all predictions. Recall is correct predictions divided by all expected facts.

| Document | Correct / expected | Precision | Recall |
| --- | ---: | ---: | ---: |
| Resume PDF | 31/31 | 100% | 100% |
| Resume DOCX | 23/23 | 100% | 100% |
| Resume TXT | 23/23 | 100% | 100% |
| LinkedIn PDF | 23/23 | 100% | 100% |
| **Total** | **100/100** | **100%** | **100%** |

All 26 field families achieved 100% precision and recall on these fixtures. Running the scorer with `-s` prints the family counts, including contact fields, employment dates and education.

The ATS scorer uses the same nine captures, required-field groups and denominator as PR2. It imports the synthetic Avery Example resume and LinkedIn PDF, replays the interview transcript, and passes the resulting application profile and original resume to the drafter. For every populated control, including optional controls, it checks the answer against the stored fact values, source quotes and offered option labels. For an attachment it checks the uploaded filename, document ID and original file digest.

| ATS | PR2 fixture profile | Initial PR3 intake | Revised PR3 intake |
| --- | ---: | ---: | ---: |
| Ashby | 15/26 | 16/26 | 19/26 |
| Greenhouse | 17/44 | 23/44 | 27/44 |
| Lever | 14/26 | 14/26 | 14/26 |
| **All nine forms** | **46/96 (47.9%)** | **53/96 (55.2%)** | **60/96 (62.5%)** |

Seven more required fields have supported answers. Notion gained its sponsorship answer. OpenAI gained work authorization and sponsorship. Reddit and Stripe gained the current or most recent employer. Stripe also gained residence country through its offered “US” option. Airbnb gained the answer to its restrictive-agreement question because the synthetic candidate explicitly answered “No” to having either a non-compete or a non-solicitation agreement.

The scorer and application preparation use the same employer-posting location resolver. Notion and OpenAI list only US locations. Airbnb lists Spain, Reddit lists the Netherlands, and Ashby’s own posting lists several European countries. The US-scoped interview answers leave job-relative eligibility fields blank on those last three forms. All 36 remaining required questions are flagged for review.

## Evidence and decisions

- The parser reads text-based PDF with pypdf, DOCX body XML with the Python standard library, and UTF-8 text or Markdown. Files are limited to 5 MB, PDFs to 15 pages, expanded DOCX body XML to 2 MB and extracted text to 40,000 characters. Uploads enter storage as untrusted documents. The parser can emit only its defined fields. The LinkedIn export has a separate document kind, so it cannot become an application’s resume.
- A role’s company and title determine its key across documents. Each source keeps its own observation. Competing values become visible conflicts. A previously saved application value keeps its priority when an import disagrees. The SQLite `profile_facts` table holds scoped values, evidence and status history. Existing PR2 contacts with a matching extraction record and source quote recover their resume provenance.
- The gap planner uses supported facts at confidence 0.8 or higher. It recognizes quantified role bullets and evidence for listed skills. Unanswered questions, stories and follow-ups have stable IDs. Every interview answer retains the verbatim input. For example, `$140k` in the annual salary question becomes 140000 USD. A range or missing currency remains visible for clarification. Skipping an EEO question leaves the application answer blank. An explicit decline can match an offered decline choice for that topic.
- `profile_projection.project_application` produces the existing application profile shape. Preparation freezes it in the application revision. `profile_facts.candidate_profile` exposes grouped values, every fact row and conflicts. `truthfulness_lookup(store, scope, claim)` returns evidence for a fact key, exact string value, or supported full name and current-role keys. It returns `None` when the claim lacks support. PR4 can use these functions for tailoring.
- Employer questions that permit a previous employer use the current company first. For a past employer, the latest role’s earliest possible end date must fall after every competing role’s latest possible end date. An undated role, conflicting dates or an overlapping year/month keeps the answer blank. The draft cites the company and the dates used for ordering.
- A cited residence country can match one offered country alias. Duplicate matching labels require review. For job-relative legal questions, primary and alternate posting locations must all resolve to one country. The offline location vocabulary covers the captured postings. An unfamiliar site stays unresolved. Questions that refer to a country selected earlier on the form still require that actual selection.
- The interview asks about existing restrictive agreements. A broad “Yes” establishes that an agreement exists. Its effect at a named employer needs separate evidence. Attestations, signatures, acknowledgements, consent and opt-ins are left for personal completion on the employer form, including when a saved answer exists.

- The criteria matcher counts each expressed constraint once. Unknowns stay in the denominator. A posting that requires 30% travel misses a 25% limit. An absent travel percentage stays unknown. The salary comparison requires an annual maximum in the candidate’s currency. A search floor and a salary expectation sent to an employer are separate answers.
- The import and interview model settings resolve through `CAREER_PROFILE_IMPORT_MODEL` and `CAREER_INTERVIEW_MODEL`, with the opportunity model as fallback. Both implemented steps are deterministic. No profile operation calls a provider.

## Local API

| Request | Input or result |
| --- | --- |
| `POST /profile/import/resume`, `POST /profile/import/linkedin` | Multipart `file`. Identical uploads reuse their document and facts. |
| `GET /profile` | Facts, conflicts, grouped values and the application projection. |
| `PATCH /profile/facts/{id}` | `{"answer":"corrected value"}` records a correction and supersedes prior values for the same field. |
| `DELETE /profile/facts/{id}` | Records removal of that field from the current profile and preserves its history. |
| `GET /profile/interview/next?limit=5` | Pending questions with prompts and clarification flags. |
| `POST /profile/interview/answers` | `{"question_id":"criteria.travel_limit","answer":"no more than 25% travel"}`. |
| `GET /profile/criteria` | Structured criteria with adequate evidence. |
| `POST /profile/criteria/match` | Supply `{"job_id":"..."}` or a `job` object. The result contains `items`, `met` and `total`. |

The existing local-origin write guard and server-owned candidate scope apply to these routes.

## Checks and limitations

From `backend`, run the following offline checks. The first command prints the import and ATS measurements.

```sh
uv run pytest -qs -p no:cacheprovider tests/test_profile_import.py tests/test_profile_ats.py
uv run pytest -q -p no:cacheprovider tests/test_profile_facts.py tests/test_profile_api.py tests/test_career_interview.py tests/test_criteria.py tests/test_ats_locations.py tests/test_ats_consent.py
```

The revised scorer asserts the exact per-ATS counts and verifies candidate provenance for every populated control. The unchanged PR2 tests still assert the original per-board counts. The full backend suite, including the Chromium-dependent ATS filler tests, passed outside the Codex sandbox (819 tests), and the web typecheck passed. The Career profile page was also checked in a local browser by uploading the synthetic resume and LinkedIn PDF.

The four fixtures cover a small set of English-language layouts. Scans need a text export. Complex columns, atypical headings and role changes can require corrections. Separate stints at the same company under the same title share a role key and can produce a date conflict. Confidence numbers express parser rules and explicit answers. They have no statistical calibration. Exact-key and value lookup leaves paraphrases for a later evidence check. A paid model step, OCR and the PR4 writing integration are follow-ups.

To inspect an example end to end, compare the two quotes for the Signal Designer role, then find the transcript answer that reduces a release check from eight hours to five. The import fixtures and the scripted interview are in [the synthetic candidate fixture directory](../backend/tests/fixtures/profile/).
