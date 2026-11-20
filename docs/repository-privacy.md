# Repository and local data boundary

This repository contains implementation, dependency locks, synthetic tests, and
engineering documentation. Credentials belong in a local ignored `.env`; the checked-in
`.env.example` intentionally contains empty credential values.

Uploads, generated application materials, databases, Google OAuth tokens, browser
sessions, application answers and traces remain in ignored `.data/`. Screenshots
and personal live-run journals are also excluded. Never force-add these artifacts.
Regression fixtures use synthetic contact information.

The first GitHub commit is a clean source snapshot. Earlier local development commits
are retained locally and are not ancestors of the published branch, because older
commits included screenshots that may contain private runtime information.

License remains undecided. The GitHub repository remains private.
