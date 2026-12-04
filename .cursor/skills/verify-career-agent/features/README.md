# Career Agent feature map

The map covers the browser workspace. Run the linked Playwright journeys from `web/` after `npm ci` and `npx playwright install chromium`. The functional project starts its own Next.js server on an available port and supplies fixture responses at the API boundary.

For verification with real stored jobs, open the workspace in a separate browser session. The standard local stack starts with `python3 scripts/dev.py` from the repository root after `uv sync` in `backend/`. Check `/api/health` on the frontend origin and confirm the intended workspace loads before proceeding. Use a disposable workspace for searches, saves, and decisions. Keep real-card evidence in the ignored `artifacts/` directory.

## Features

- [Finder](finder.md) saves search criteria, finds jobs, and opens results or application review.
- [Job labeling](job-labeling.md) records Yes and No labels on a loaded batch.
- [Career interview](career-interview.md) collects profile answers and imports career documents.
- [Review flashcard](review-flashcard.md) shows posting context and the questions that still need an answer.
- [Application setup and follow-up](application-setup.md) saves reusable inputs and tracks preparation, verification, and manual work.
- [Packet review](packet-review.md) inspects and edits application packets and records decisions.
- [Tracker](tracker.md) shows application history, filters, and outcomes.
