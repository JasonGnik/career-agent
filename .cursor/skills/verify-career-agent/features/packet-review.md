# Packet review

The packet queue lets the candidate inspect the evidence behind a prepared draft, edit supported wording, and decide on each application.

## Sub-features

- `inspect` opens resume changes, cover letter, form answers, and search criteria.
- `feedback` checks and can revert edited wording.
- `decision` approves a prepared draft or saves a packet for later.
- `completion` shows the queue summary and links to Tracker.

## How to get to it (user POV)

- Choose **Review queue** from home when packets are available, or open `/review`.
- If the home page could not load the queue count, choose **Check review queue**.
- Use the review link after completing the career interview.
- Open `/done` to check the queue's completion state. If packets remain, the page returns you to the queue.

## Driving it with Playwright

Preconditions

- Use a disposable workspace with prepared drafts and a packet with a grounded cover sentence. The review tests supply that state.

- **Inspect and edit.** Run `npm run test:e2e -- tests/e2e/review.spec.ts`. Use the **Packet sections** group to open a section. Open a cover sentence to inspect its source quote, edit it, and wait for the verdict. Confirm approval is disabled during the check. Revert and confirm the original text returns.
- **Approve or skip.** On a prepared packet, press **A**. Confirm one approval request for the visible draft and that the next packet opens. Skip an unprepared packet, choose **Revisit queue**, and confirm it is still available.
- **Finish the queue.** Approve the final prepared fixture and confirm **Queue clear.**. Run `npm run test:e2e -- tests/e2e/navigation.spec.ts` to confirm the empty view and **Open the tracker** link on `/done`.

## Gotchas

- A packet can remain readable when its prepared form is missing or stale. Use a matching prepared form to exercise approval.
- The application flashcard lives at `/apply` and has its own verification journey.
