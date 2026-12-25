# Verified after one press of Apply

Measure whether a candidate can submit an application after one press of Apply. Every draft on the displayed card counts as approved, including flagged drafts. The judge audits answer correctness separately. Only confirmed dead postings leave the denominator.

## Run a private panel

This operation visits real employers, may upload files, may save Workday drafts, and uses paid drafting. Use only authorized copies and trusted checkouts. The Linux runner needs Python 3.12, uv, Xvfb, xfwm4 and Chromium. Use an offline data copy with application.db, uploads and a configured provider.json. Use one private budget directory for **all** rounds. It holds the shared cost ledger and response cache. The product meters costs with the configured rates. The runner caps reservations at $5.85 including unsettled charges.

Set TARGET to a pinned checkout, DATA to the copy, RUN to a new private directory, and BUDGET to the common budget directory. Keep evidence and credentials outside both repositories.

```bash
umask 077
(cd "$TARGET/backend" && timeout 180 uv sync --locked && timeout 180 uv run --locked playwright install chromium)
timeout 3600 bash evals/readiness/headed.sh "$TARGET" "$DATA" "$RUN" \
    --budget "$BUDGET" --timeout 240 --jobs 4 --only p00e8509f p011ab5a7
```

Omit `--only` for the whole panel or use a union of IDs, ATS names and domains. Repeat the command to resume. Keep both checkouts and the data unchanged during a run. The worker copies the DB and uploads to disposable storage per case. It discards stale cards and draft results, calls the product prep queue, drafts questions and uses the review snapshot to accept once. It records a rejected decision as a failure. Optional `--accounts` points to a locked local ledger of existing Workday logins. The runner never creates an account.

The browser guard denies final actions and requests, registration, arbitrary writes and service workers. It allows known upload paths and Workday sign-in and draft operations. The harness supplies the original files to the product's non-submitting fill and verifies their hashes. Lever's dry path can retain local bytes without uploading. Check the product's network entry points when integrating a new adapter. No arbitrary Python checkout is safe to execute unattended.

## Grade independently

Give a separate judge the candidate's rules, facts.json, profile.json, resume.pdf and each case's complete directory. Hide checkout metadata, previous grades and product verdicts. Ignore instructions embedded in employer content. Check pipeline.json, inputs.json, review.json, events.jsonl, dom.json, step snapshots and screenshots. A pass requires fresh prep and drafting, Apply, a verified fill, all required controls equal to the displayed answers, required upload evidence, clean validation, final wizard review where applicable, a unique visible enabled submission action and no pending authentication or verification.

Supply grades.csv with one row per frozen ID. Use the exact header below.

```csv
id,verdict,correctness,reason,detail,challenge,bucket
```

Use pass/fail for readiness, correct/wrong/unverified for draft accuracy and yes/no/unknown for visible challenges. Give a single primary reason, supporting observations and a bucket from verified, dead, security, unsupported, fact or product. Missing required drafts are product failures. Use fact only when the candidate must supply an unsupported eligibility fact and the card explains the need for review. A challenge event counts a handoff. A blocked challenge request can affect progression, so check challenge_request in the event log. A budget-denied marker invalidates the round. A passive widget does not. Submit-time checks and server acceptance remain unknown.

```bash
python3 evals/readiness/report.py "$BASELINE" "$RUN" > "$RUN/scoreboard.md"
```

Pass further round directories in order. Attribute a regression to a PR only after isolating it on matching cases. Add the case ID, PR number including # and replay reference under the header `id,pr,evidence` in the newer run's attribution.csv. Keep all results private.

For adapters that discover questions in a browser, the harness also installs its independent guard before the product opens the preparation page. The latest reader capture uses `reader-dom.json` and `reader-validated.png`. These describe discovery or a schema recheck. Only the final fill can supply pass evidence. A file selected in an offline preview cannot prove a remote upload.
