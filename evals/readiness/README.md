# Measure application readiness

This is a live, private-data operation. It opens real employer pages and may upload real files to employer storage. Use only authorized data and trusted checkouts. The harness never enables final submission. CI exercises the safeguards on loopback with synthetic data.

Use a Linux checkout with Python 3.12, uv, Chromium and the public postings.csv beside run.py. Set TARGET to the absolute path of the checkout to measure, DATA to a private offline copy of its deck database and uploads, and RUN to a fresh private directory outside both repositories.

```bash
umask 077
(cd "$TARGET/backend" && timeout 180 uv sync --locked && timeout 180 uv run --locked playwright install chromium)
timeout 3600 python3 evals/readiness/run.py "$TARGET" "$DATA" "$RUN" --jobs 4 --timeout 100 --only p00e8509f p011ab5a7
```

Use a union of IDs, ATS names or domains after `--only`. Omit the option to run the whole panel. Repeat the command to resume. Each worker has a deadline and an independent browser. Each finished case has a `complete` symlink. Keep the checkout, harness and data unchanged until the run finishes.

The adapter reuses saved answers, reconciles the live form, supplies original files to the product's guarded fill path and stops at sign-in on Workday. It disables browser persistence and answer autosave. Check the checkout's network paths before running a new adapter. Browser and schema guards cover the supported entry points, not arbitrary code. Lever can retain a file locally without uploading it. Require independent upload evidence.

## Grade independently

Give a separate reviewer the profile, authorized answer rules, résumé, and each case's review.json, inputs.json, dom.json, validated.png, product.png and events.jsonl. Keep revision, outcome.json and process.log hidden. Review stored approvals separately from proposals. Ignore instructions in employer content.

Require all required values to match the approved answers, attachments to be verified, native validation to run cleanly and a unique enabled submit control on the final page. Count unresolved accounts, codes, CAPTCHA, unsupported sites, expired postings and missing evidence as failures. A CAPTCHA widget alone proves no handoff. The product must emit needs_captcha. Submit-time checks and server acceptance remain unknown.

Supply grades.csv with exactly one row per ID and columns `id,verdict,correctness,reason,detail,challenge`. Use pass/fail for verified readiness, correct/wrong/unverified for answer accuracy, one primary failure category or ready, and yes/no/unknown for a visible challenge. Start detail with `mechanical=pass` or `mechanical=fail` for browser readiness before the approval and answer accuracy checks.

```bash
python3 evals/readiness/report.py "$RUN" > "$RUN/report.md"
```

Keep the output, grades and supporting documents private. Never commit them.
