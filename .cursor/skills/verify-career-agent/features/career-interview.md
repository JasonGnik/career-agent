# Career interview

The interview collects reusable candidate facts from answers, a resume, and a LinkedIn PDF.

## Sub-features

- `answer` records an answer and advances to the next prompt.
- `import` imports a career document and refreshes the questions.
- `finish` offers a path to review once the questions are complete.

## How to get to it (user POV)

- Choose **Start the interview** from home or open `/interview`.

## Driving it with Playwright

Preconditions

- Use a disposable profile with pending prompts and a sample resume or LinkedIn PDF. The test supplies both.

- **Answer a prompt.** Run `npm run test:e2e -- tests/e2e/interview.spec.ts`. Fill **Your answer** and click **Send answer**. Confirm the answer appears in **Interview conversation** and a new prompt follows. If loading the next question fails, retry and confirm the saved answer remains visible.
- **Import a document.** Open **Import a document** and select **Resume file** or **LinkedIn PDF file**. Confirm the visible import status names the chosen file and the conversation shows the updated prompt.
- **Finish.** Submit the final answer and confirm the browser opens **Application review** at `/apply`.

## Gotchas

- A completed profile needs a fresh workspace or pending prompts to exercise answer entry.
- Use sample documents for evidence. Screenshots of real transcripts can expose personal information.
