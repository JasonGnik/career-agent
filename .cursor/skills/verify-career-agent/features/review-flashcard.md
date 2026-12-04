# Review flashcard

The flashcard gives the candidate enough posting context to decide on a prepared application and answer questions that still need their input.

## Sub-features

- `posting-brief` shows three sections from the job description: company or opportunity background, what the candidate will do, and required skills and experience.
- `posting-header` groups company, role, location, and pay above the brief.
- `unknown-questions` shows unanswered questions and proposals that still need confirmation. Saved facts and prior answers fill known questions, which stay hidden.
- `decision` saves answers, approves the draft, or skips the role. **Next card** advances without a decision.

## How to get to it (user POV)

- Choose **Application review** on the home page or open `/apply`.
- From **Find jobs** on the home page, run the search and choose **Open application review** on the results screen. The application search also links to **Application review** before the run.
- In **Application pipeline** on `/apply`, expand a prepared job and choose **Open review card**. Use **Next card** to inspect the next job in the stack.
- A Workday question that needs input can return at the end of the stack after the approved fill attempt.

## Driving it with Playwright

Preconditions

- Use a workspace with a prepared Intercom card and at least one other prepared posting. Pick a card with both known form answers and questions that still need input.
- Use a disposable card with submission disabled for decisions. Read-only proof on a shared deck needs only navigation and scrolling.

- **Open the deck.** Use `page.getByRole('link', {name: 'Application review', exact: true}).click()` from home. Wait for a role heading within the **Job posting** region. Repeat from the Finder results and through **Open review card**. Exercise **Next card** and check that the role changes without advancing the pipeline status.
- **Capture the sidebar.** Use `page.getByRole('region', {name: 'Job posting'})`. Record the company and role, then save the region's `innerText()` or screenshots with the region scrolled through its end. Capture the same cards before and after a change. Confirm that the brief contains exactly the three source sections when the posting provides all three. On Intercom, compare the opening opportunity section, the duties, and the required skills against the employer text.
- **Check exclusions.** Pay appears once alongside company, role, and location. Assert that benefits, policies, bonus skills, and unrelated posting text are absent. If a posting lacks a category, verify that the card leaves it out instead of filling it with unrelated text.
- **Check the questions.** Inspect the **Proposed application** region. Verify that each question still needing input appears, and that fields filled from candidate facts and prior answers are absent. Check a fully answered card for **No questions need your answer**. On a disposable card, fill an unknown question, choose **Save edits**, and reopen the card to confirm the saved answer no longer needs input.
- **Check decisions.** Run `npm run test:e2e -- tests/e2e/apply-deck.spec.ts`. In the dry-run journey, **Yes** advances the deck and the pipeline shows **Filled, not submitted** with **Submitted (0)**. **No** with a reason moves the job to **Skipped**.

## Gotchas

- The sidebar scrolls independently on desktop. A viewport screenshot can miss extra text below the fold.
- A value proposed for personal confirmation can still require an answer. Use a confirmed saved fact and a confirmed prior answer to test the hidden fields.
- The packet queue at `/review` has a different card and approval flow. The flashcard in this check is at `/apply`.
