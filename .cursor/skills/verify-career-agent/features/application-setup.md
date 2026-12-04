# Application setup and follow-up

The application deck keeps reusable form answers and cover letter wording, and shows jobs that need preparation or manual follow-up.

## Sub-features

- `intake` edits the saved candidate inputs and cover letter template.
- `pipeline` tracks jobs from preparation through review, follow-up, and submission.
- `manual` opens the employer posting and shows proposed materials to copy.

## How to get to it (user POV)

- Open **Application review** from home or Finder and scroll below the flashcard on `/apply`.
- Open **Tracker** for a second view of the application pipeline.

## Driving it with Playwright

Preconditions

- Use a disposable workspace with saved intake and a manual application. The test supplies these records.

- **Save intake and copy materials.** Run `npm run test:e2e -- tests/e2e/apply-deck.spec.ts -g 'edit intake'`. Change **Email** and **Cover letter template** and save each. Reload and verify both saved values. Expand the iCIMS row and copy **Proposed cover letter**. Verify **Copied** and **Submitted (0)**.
- **Check Workday follow-up.** Run `npm run test:e2e -- tests/e2e/apply-deck.spec.ts -g 'Workday'`. Check that email verification remains in manual follow-up and creates no new submission. Check that a question returned from a fill appears after the remaining review cards.
- **Check preparation.** Run `npm run test:e2e -- tests/e2e/apply-deck.spec.ts -g 'find with saved criteria'`. Confirm the pipeline shows preparation before the newly prepared roles appear in the review deck.

## Gotchas

- Preparation and filling finish asynchronously. Wait for the named pipeline status.
- **Filled, not submitted** means the dry run filled the form. Count a submission only when the pipeline has a submitted record.
