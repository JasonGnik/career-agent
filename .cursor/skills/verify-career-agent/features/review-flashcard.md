# Review flashcard

The flashcard shows the posting and the proposed application so the candidate can check the draft before deciding.

## Sub-features

- The posting brief shows the company or opportunity, duties, and qualifications when the posting provides them. Qualifications show separate Required and Nice to have groups when both are present.
- `posting-header` groups company, role, location, and pay above the brief.
- `answer-drafts` uses the configured model, saved letter template, posting, and résumé to draft open-ended answers when the card opens. Claim checks run before the draft appears. The candidate can review and edit the draft. If the evidence cannot support a draft, the card leaves the question open.
- `choice-proposals` preselects every ordinary choice and shows why the app selected it. Personal decisions such as background-check consent stay blank and show why the candidate must choose.
- `eligibility` uses confirmed work authorization and citizenship facts from the profile. Read conditional export-control follow-ups with the employer's instructions and the preceding answers. Some populated export answers remain visible for confirmation.
- `decision` saves edits, approves the draft, or skips the role. **Next card** advances without a decision.

## How to get to it (user POV)

- Choose **Application review** on the home page or open `/apply`.
- From **Find jobs** on the home page, run the search and choose **Open application review** on the results screen. The application search also links to **Application review** before the run.
- In **Application pipeline** on `/apply`, expand a prepared job and choose **Open review card**. Use **Next card** to inspect the next job in the stack.
- A Workday question that needs input can return at the end of the stack after the approved fill attempt.

## Driving it with Playwright

Use the disposable stack from the [verification skill](../SKILL.md). The seed contains an archived Intercom posting with a sample form, confirmed U.S. profile facts, and a separate offline card for dry-run approval. Enable the configured model for the open-ended draft check.

- **Open the deck.** Click the exact **Application review** link from home. Wait for the role heading in the **Job posting** region. Repeat from Finder and through **Open review card**. Use **Next card** and verify the role changes while the first card's pipeline status stays the same.
- **Check the brief.** On Intercom, compare the entire **Job posting** region with the `intercom_chicago_pay` capture in `backend/tests/fixtures/finder/label_snapshots.json`. Verify that the brief separates the opportunity, duties, and requirements. The 3–5 years of relevant experience belongs under **Required** and consumption-based SaaS belongs under **Nice to have**. Check that pay appears once in the header and that benefits and policies stay out of the brief. Verify omissions on a posting without a source section.
- **Check drafted text.** Wait for **Drafting answers from your profile and résumé…** to clear in **Proposed application**. Verify the Intercom motivation question shows an editable draft. Inspect its source details and compare its claims with the fixture résumé and posting. Read the associated scratch run events to confirm a draft call and a claim check. An unsupported draft must stay blank and explain why.
- **Check choices and eligibility.** Verify the Intercom familiarity choice is preselected with a reason. Check all other ordinary choices present on the card the same way. Verify background-check consent has an empty selection and an explicit review note. Inspect the saved draft exposed by `/api/apply-deck` to confirm unrestricted U.S. work authorization is **Yes** and hidden, the export status is **No**, and the conditional follow-up is **N/A**. The export choices may remain visible for confirmation.
- **Save and decide.** Change one reviewed answer, then click **Save edits**. Reopen the card and verify the explicit answer persists. On a fully answered card, confirm **No questions need your answer**. Use **Yes** on the offline Example Studio card and verify **Filled, not submitted**. Use **Skip with reason** on a separate card and verify **Skipped** and the reason. The submitted count must stay at baseline. Run `npm run test:e2e -- tests/e2e/apply-deck.spec.ts` for the simulated variants.

## Gotchas

- The sidebar scrolls independently on desktop. Capture its full text to check content below the fold.
- The archived text lacks some headings from the employer page. Record the input and rendered boundaries when the parser cannot recover a section.
- If the model fails or rejects the draft for lack of evidence, record the visible reason and the draft and check stages that ran.
- The Workday fixture and packet queue have separate approval flows. The flashcard in this check is at `/apply`.
