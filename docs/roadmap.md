# Roadmap

Updated November 9, 2026 after the compact discovery test. The current priority is
applying with a base resume before further writing improvements. Historical test
findings remain in [the harness review](harness-review-2026-11-09.md).

1. Finish small discovery improvements and evaluate varied search titles. The
   v0.11 test reached five results in three model turns, but ranking stretch roles
   above suitable roles remains a quality concern. Do not equate the target count
   with five application-ready matches.
2. Build application execution for one employer application system, using a base
   resume, together with the application tracker. Form inspection and reviewable filling are implemented for Greenhouse but await a live form test. Next add confirmation detection and authorized submission.
3. Test and improve resume and cover-letter writing using saved job descriptions.
   Company and recruiter research are optional enrichment, not mandatory work for
   every discovery result. Expand application-system coverage after the first
   complete flow works reliably.
4. Add interview preparation after a confirmed interview. Consider email imports
   later; manual outcome updates are enough for the first tracker.

## What exists

Opportunity, Company Research, Recruiter Research and writing-draft harnesses;
application review UI; batch campaigns; local traces/evals; a sequential browser
worker; public search; scoped memory; SQLite state; and a shared budget ledger.
The application deck uses the saved résumé and cover letter template. The tracker records application outcomes. A standalone Greenhouse adapter can inspect and fill forms. Supported employer forms can be submitted after individual human approval. Submission attempts and employer receipts are recorded.
A five-result discovery test does not validate 20 jobs/day or 100 applications/week.

## Application milestone

- Prefer the employer posting when available and preserve the relationship to its
  LinkedIn posting. Start with one supported application system.
- Record the exact base resume version. Collect contact details and required
  answers such as work authorization, sponsorship, start date and salary only as
  needed. Ask for missing answers rather than inventing them.
- The browser worker prepares a form for application review. Sign-in and verification
  require a user handoff. Submission requires the saved human approval for the exact draft.
- The executor reserves one attempt before clicking and records employer confirmation.
  An ambiguous timeout goes to receipt reconciliation.
- Keep an event history for preparing, needs input, submitted, interview, rejected,
  offer and accepted. Count first interviews per application separately from rounds.
- Show cumulative lines over time and clear totals for submitted applications,
  interviews, offers, acceptances and rejections. Define no response as still
  pending after a stated age, never as an inferred rejection. Compare conversion
  rates by application cohort so recent applications do not distort the figures.

## Memory and operations

Keep the current local storage and traces for this milestone. Resume facts, job
postings, document versions and application events can be loaded by explicit IDs;
there is no demonstrated need for vector retrieval or additional memory services.
Store concise reusable research with source links, refresh only when needed, and
keep it out of model context unless relevant. An optional trace exporter can be
considered before a new memory platform if local run comparison becomes painful.
Supabase hosting does not require adopting RAG; a future database migration and
memory retrieval are separate decisions.

Use targeted regression tests and small live checks within the remaining approved
budget. Queued writing experiments stay paused while discovery is reviewed. No
application or outreach has been sent. Public deployment remains out of scope.
