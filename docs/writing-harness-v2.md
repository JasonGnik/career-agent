# Structured writing harness

New requests use writing v0.3. By default, the uploaded resume is the base and
the writer drafts a tailored letter. The writer receives the full frozen resume
and posting, selected company evidence when supplied, and annotated examples.
An optional user letter supplies a voice reference. The reviewer compares
proposed edits against the original and checks that the letter adds a relevant
example or insight. The new renderer produces a cover letter PDF only.

Set `tailor_resume: true` on `POST /writing` or pass `--tailor-resume` to the
operator script to get up to three evidence-backed wording proposals. The report
shows each replacement and reason. Applying those edits to an editable resume
and exporting in its original format remains a separate step.

The operator test is `uv run --project backend python scripts/test_writing.py JOB_ID`.
It acquires the worker lock, runs only the selected job, honors the remaining
shared experiment allowance, and restores the queue pause.

## Previous structured resume workflow

The following describes v0.2, which remains available for existing saved runs.

## Execution

1. Freeze uploaded resume/selected variant, optional cover-letter base, saved job description, and supplied company evidence using the existing snapshot mechanism.
2. Load `agents/writing/structured-system.md` and the writing skill. Initial context uses source-bound evidence excerpts without duplicating full source text; the reviewer receives original source text. memory retrieval is skipped explicitly in traces. This version does not automatically retain new procedural lessons.
3. Ask the writer for structured sections, entries, bullets and cover-letter paragraphs with source-bound citations. It can reorder and shorten content instead of being limited to six string replacements.
4. Validate schemas, citation existence/type, numerical provenance and retained email. One validation correction is available. These are mechanical checks, not semantic proof.
5. Review in a fresh model context with original evidence, job and draft. The reviewer checks factual entailment and relevance, specificity, clarity, credibility, economy and document purpose. Issues identify location, evidence and remedy. This is an independent context, not an independently trained model. It can miss errors.
6. Revise once only for factual/major editorial failures, then review again. Unresolved issues stop artifact generation and retain the draft/review for diagnosis.
7. Render text-selectable PDFs with ReportLab. Save structured source, extracted text and manifest under `.data/materials/<job-id-hash>/<writing-run-id>/`. The manifest records job, source snapshot hash, PDF paths/hashes/page counts and editorial findings. Existing directories cannot be overwritten.
8. User review remains required. Visual inspection is separate from model review. This milestone does not upload or authorize submission of generated files.

`CAREER_WRITING_MODEL` optionally overrides the discovery model; blank retains current configuration. Unknown model pricing is still blocked under the shared live budget. Writer/reviewer use the same configured model. Haiku is the default; a Sonnet 4.6 experiment uses verified $3/$15 per million input/output token rates (https://platform.claude.com/docs/en/models/sonnet-4-6/overview). The provider takes the greater of configured rates and these verified floors. Structured calls explicitly request the output tool; on the current Haiku model, extended thinking is disabled to reserve output space for documents. Drafts have a 6,000-token ceiling and reviews 2,500 tokens and usage is reserved before sending. Maximum five model calls (validation retry, two reviews and one editorial revision), usually two calls if the first draft passes.

## Relevant files

- `backend/src/career_agent/writing_structured.py`: bounded execution and traces.
- `backend/src/career_agent/writing_documents.py`: schemas, mechanical validation, renderer, manifests.
- `agents/writing/structured-system.md`: drafting instructions.
- `agents/writing/review-system.md`: factual and editorial review instructions.
- `backend/tests/test_writing_structured.py`: immutable artifacts, unsupported metrics, bounded review failure.

## Limits

The renderer rebuilds layout rather than editing the original PDF. Numeric matching cannot determine whether a metric was attributed to the right project; the reviewer and human review must inspect that. Applicant name, career history and dates are model-reviewed rather than fully enforced by deterministic parsers. Page count and text extraction are recorded, but do not prove good layout. Application-agent selection/upload of these versioned documents remains the next test.
