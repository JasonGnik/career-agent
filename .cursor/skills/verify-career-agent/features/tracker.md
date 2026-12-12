# Tracker

Tracker shows recorded applications and their progress, including dry runs and confirmed submissions.

## Sub-features

- `history` lists applications and filters by outcome.
- `activity` charts dry runs and submissions separately.
- `follow-up` shows pipeline status and links to available application evidence.

## How to get to it (user POV)

- Choose **Tracker** from home or application review.
- Open `/tracker` directly.

## Driving it with Playwright

Preconditions

- Use a workspace with recorded outcomes, a dry run, and a confirmed submission. The two tests supply those records.

- **Filter history.** Run `npm run test:e2e -- tests/e2e/navigation.spec.ts -g 'tracker filters'`. From home choose **Tracker**, then click **Applied**, **Interview**, **Offer**, and **Rejected** in **Filter applications**. Confirm the **Applications** table updates for each filter. Select **All 8** to restore the fixture's full table.
- **Record an outcome.** In a disposable workspace with a recent submission, confirm the chart counts it as Applied. Only the backend's aged pending count belongs under No response. Choose Interview in the row's status control. Check the Manual source, Interview filter, legend, and diagram before reloading. Reload and verify the event persists. Exercise Offer, Rejected, and Withdrawn on separate rows. Closed rows have no status control.
- **Sync Gmail.** Replace `GoogleTools.service` with a fake Gmail client before starting the scratch API. Supply a recent interview invitation or rejection naming one submitted company and role, plus an ambiguous message. Choose Sync Gmail. Check the Gmail source, outcome, and unmatched count. Sync again and verify zero new events. Check the saved message ID and confirm the mail body was never stored. Never connect a real mailbox for this check.
- **Check activity.** Run `npm run test:e2e -- tests/e2e/apply-deck.spec.ts -g 'tracker separates'`. Confirm **Applications over time** reports one dry run and one submitted application. Check the pipeline screenshot link and confirm only the actual submission appears in the fixture's application history table.

## Gotchas

- A workspace with no application history can still have pipeline entries.
- Use rendered records and evidence links for proof. A dry-run fill is distinct from an employer receipt.
