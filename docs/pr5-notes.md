# PR5 · Reviewing an application packet

The home page starts the career interview. When saved packets exist, it also links to the review queue and shows the actual count. The tracker is available from home even with an empty queue. All five routes use the locked Paper colors, local Fredoka, Nunito Sans and IBM Plex Mono fonts, and a shared header. Pip is drawn in CSS.

## Interview

Pip reads the next questions from PR3. Enter sends the current answer and Shift+Enter starts a new line. The paperclip opens the resume and LinkedIn file pickers. After an answer or import, the chat asks the planner for its current questions. An empty response opens the queue. If the answer saves and fetching the next question fails, retrying that read keeps the saved turn.

The progress counter combines the questions answered on this visit with the planner’s pending questions. Clarification, imported facts and new follow-ups can change the total. Reloading starts a new chat view. PR3 retains the answers and document evidence.

## What appears in the queue

The new read-only `GET /review-packets` lists current PR4 packet heads for the local candidate. Each row contains the job ID, packet version and any outstanding submission-attempt status. A closed or submitted application drops out. A built packet can appear before its employer form has been prepared.

The web app joins this index to the jobs and prepared reviews in `GET /state`. It reads each packet from the existing job endpoint when its card opens. A failed packet read offers a retry or skip. Skip leaves the packet available for another pass. After the last approval the UI checks the index again so newly arrived packets appear before the completion screen. Edit opens the focused section for inspection. Changing a saved material still requires rebuilding the packet and preparing its new version.

### How the dots work

A single pure function reads the frozen packet. A yellow dot signals something to inspect. The card opens the section selected by PR4’s `review_focus`. The focus reason is available on that pill.

| Pill | When it turns yellow |
| --- | --- |
| Resume | A material or diff line has a grounding flag, a diff line lacks grounding, or at least three lines changed. Moves count. |
| Cover letter | The letter has a flag or a sentence has a flag or lacks grounding. |
| Form answers | The form or coverage is unavailable, a required group lacks a supported answer, coverage is incomplete, or a populated answer is flagged or below 0.8 confidence. A supported alternative satisfies its group. |
| Job | At least one expressed criterion misses. Unknown criteria retain their own label in the checklist. |

A section explicitly selected by the packet is always yellow. If a packet has warnings and no selected focus, the card checks resume grounding, letter grounding, answers, missed criteria and then substantial resume changes. A clean, prepared card stays collapsed and says “All clear, press A.” The form panel brings weak suggestions to the top. Its prepared-form disclosure shows the final observed controls and attachments. Resume and letter material can be traced to the packet’s source quotes.

### What approval does

Pressing **A** or clicking **Approve** calls PR1’s existing approval endpoint once with the application ID in the path and `job_id` and the prepared employer form’s `draft_version` in the body. The UI requires the packet head, displayed packet and prepared review to agree on the materials version. A standalone packet, stale draft or outstanding attempt cannot be approved from its preview.

**PR1 can send the application during that request.** It rechecks the employer form, records approval for that revision, and attempts submission. The card says what approval does. It advances after PR1 returns both `status: submitted` and `submitted: true`. Verification requests and uncertain results stay visible. The browser never calls a fill or submit endpoint. **E** opens the focused pill, **S** skips, the arrow keys select and open adjacent pills, and **Esc** collapses the section.

## Tracker

The table reads the current application state, dated events and the event’s origin. “Manual” means a user reported the outcome. “Employer” means the browser observed a confirmation. A source label links to its receipt when the event includes one. The table can display an explicit email or Gmail source. Preparing a form or approving a draft does not itself add to Applied.

The Sankey gives each recorded application the same thickness. At each split, the outgoing counts sum to the source count. Its first interview node counts everyone who reached an interview. The legend counts current outcomes. Offers without a recorded interview take a direct branch. Post-submission withdrawals also retain their own branch. Empty branches are omitted. Filters change the list below the chart.

“No response” in this view means a submission with no recorded later outcome. The older backend tracker summary separately measures submissions pending for at least fourteen days. This screen uses application activity. Gmail classification is a separate workflow and does not populate an automatic inbox feed here.

## Local checks and screenshots

For the real local workspace, start the backend, web app and worker with `python3 scripts/dev.py` from the repository root using the normal project setup. Use port 3000 for the web app so PR3 and PR1 accept the local write origin.

For the synthetic demo, use Node 22.13+ or 24. Run these commands from the repository root.

```sh
cd web
npm run typecheck
npm run test:unit
npm run build
npm run test:e2e
npm run test:screenshots
```

Playwright starts Next on an OS-assigned local port. Local runs use the development server and CI uses the production build. Tests intercept the API in the browser and use fictional jobs on example.test domains. No backend or credentials are needed. To step through the demo interactively, run `npm run test:e2e -- --debug -g "three explicit A presses"`. A fresh checkout needs `npm ci` and `npx playwright install chromium` in `web`.

The screenshot project writes seven full-page PNGs with a 1440 × 900 viewport to `web/tests/screenshots/`. Longer screens retain their full height. Their names match the locked exports in `web/tests/reference/`. The captures are gitignored. CI runs functional browser tests independently of the screenshot project.

The backend job continues to run `cd backend && uv run pytest -q`. The old backend test that searched deleted discovery JSX for select options was retired with those controls. The API tests still enforce the permitted discovery sources. Browser tests exercise the new navigation and approval controls.

## Differences from Paper and checks still needed

- A numeric score supplied on a packet or its fit assessment takes priority in the chip. The current backend evaluator produces a label and reasons, so the demo shows “Strong fit.” The Job section shows the separate count of criteria met. Each compact comparison opens the saved reason and posting evidence when available. Travel limits include the maximum percentage.
- The landing header links to the tracker in this local workspace. Interview prompts, queue counters, warnings and outcome sources reflect the records actually returned.
- A confirmed batch earns the SENT stamp. Opening an already empty queue shows CLEAR. Skipping the rest of a batch offers to revisit those packets.
- The queue displays saved PR4 packets. Building packets and preparing or rebuilding the associated employer forms remain existing backend workflows. PR1-only applications without a PR4 packet can still appear in tracker history after submission.
- Visual sign-off requires viewing the Chromium captures alongside the Paper exports. Browser verification runs outside the sandbox.

To follow one decision, open Evidence beside the highlighted rewrite and compare the source quotes. Expand the unchanged lines to inspect their original citations. Press Escape to return to the compact card.
