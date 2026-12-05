---
name: verify-career-agent
description: Verify Career Agent's browser workspace after an app change. Start a disposable local stack, drive the mapped journeys in Chromium, and record the visible results and saved state.
---

# Verify Career Agent

Run from the repository root. Start with the affected journey and its entry points. Run all seven journeys for a full pass. Run packet approval before the interview or intake edits so the prepared packet still matches the profile. Use the [feature map](features/README.md) for the related functional specs and edge cases.

## Launch

Use Python 3.12, uv, Node 22, and Chromium. Install the locked dependencies and both Chromium builds. On Linux, add `--with-deps` to the Playwright installs if system libraries are missing.

```sh
(cd backend && uv sync --locked && uv run playwright install chromium)
(cd web && npm ci && npx playwright install chromium)
```

Use Bash for the launch commands. Run the stack in its own terminal and keep that terminal open. Choose two free loopback ports. Reserve ports 3000 and 8000 for the regular workspace. Keep `CAREER_ALLOW_SUBMIT` unset and omit `--live-submit`. Keep `/workspace/career-agent/live-jason-freehire` out of verification.

For Finder search, flashcard generation, and packet revision, configure provider access before launch. In the launch terminal export `CAREER_VERIFY_LIVE=1`, `CAREER_MODEL_PROVIDER=anthropic`, `CAREER_SEARCH_PROVIDER=tavily`, the configured model and its input and output rates, and agreed positive `CAREER_RUN_CAP_USD` and `CAREER_TOTAL_CAP_USD` values. Supply `ANTHROPIC_API_KEY` and, for Greenhouse or Ashby discovery, `TAVILY_API_KEY` through the shell environment. Use Freehire alone to exercise discovery without Tavily. See the [provider settings](../../../README.md#configure-anthropic-without-running-it). Use only synthetic candidate data for this run. The seed and server use the same configuration so startup keeps the prepared packet current. If provider access is unavailable, report which provider-backed steps could not pass.

```bash
set -e
unset CAREER_ALLOW_SUBMIT
work=$(mktemp -d /tmp/verify-career-agent.XXXXXX)
mkdir -p artifacts/verify-skill
evidence=$(mktemp -d "$PWD/artifacts/verify-skill/run.XXXXXX")
printf '%s\n' "$work" > "$evidence/work.path"
git rev-parse HEAD > "$evidence/revision.txt"
export CAREER_CONFIG_ENV_ONLY=1 CAREER_BROWSER_PROFILE=0
export CAREER_ALLOW_LIVE="${CAREER_VERIFY_LIVE:-0}"
(cd backend && uv run --locked python ../.cursor/skills/verify-career-agent/seed.py "$work")
export CAREER_DATA_DIR="$work/data"
web_port=3301
api_port=8301
python3 - "$web_port" "$api_port" <<'PY'
import socket
import sys
ports = [int(port) for port in sys.argv[1:]]
assert len(set(ports)) == 2 and not set(ports) & {0, 3000, 8000}
for port in ports:
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', port))
PY
python3 scripts/dev.py --web-port "$web_port" --api-port "$api_port" > "$evidence/stack.log" 2>&1
```

Stop if seeding or the port check fails. The seed script builds a synthetic workspace in `$work/seed` and copies it to `$work/data`. It includes an archived Intercom posting with sample form questions, offline Greenhouse and Workday forms, an iCIMS row, two evaluation jobs, a sample résumé, two packets, and historical outcomes. The stack uses the copy. Retain the seed for comparison.

## Doctor

From a second terminal, set `base=http://127.0.0.1:3301` and `api=http://127.0.0.1:8301` to match the launch. Check these before opening the browser and whenever a result looks wrong.

```sh
curl -fsS "$base/api/health"
curl -fsS "$api/health"
curl -fsS "$base/api/apply-deck" |
	python3 -c 'import json,sys; d=json.load(sys.stdin); assert d["submit_enabled"] is False; print([(c["finder_id"], c["job"]["company"]) for c in d["cards"]])'
curl -fsS "$base/api/finder/status"
```

Both health requests return `{"status":"ok","mode":"local-only"}`. On a fresh run the deck shows IDs 1 through 4 for Example Studio, Example Instruments, Intercom, and Manual Studio. Match the loopback listeners to the processes in your launch terminal using `ss -lptn` or `lsof -nP -iTCP -sTCP:LISTEN`. Check **Shared agent worker ready** and Next.js readiness in `stack.log`. Match `revision.txt` to `git rev-parse HEAD`. The workspace uses local access without a login. A provider-backed search also requires `ready: true` from Finder status.

## Drive

Open the loopback web URL in a fresh Chromium context. Use Playwright's role and label selectors. The shell command below opens an interactive Python session with the backend's Playwright installed. Close the browser when finished. Run the documented functional specs separately for simulated provider states or deliberately injected failures. Set `CAREER_API_ORIGIN` to the scratch API origin when running the specs or building for them. Playwright chooses a free web port for the functional specs.

```sh
cd backend
uv run python -i
```

```python
from playwright.sync_api import sync_playwright
pw = sync_playwright().start()
browser = pw.chromium.launch(headless=False)
context = browser.new_context(base_url="http://127.0.0.1:3301", service_workers="block")
page = context.new_page()
page.goto("/")
page.get_by_role("link", name="Application review", exact=True).click()
page.get_by_role("region", name="Job posting").wait_for()
```

Use `headless=True` on a machine without a display. Start a Playwright trace before the first action when driving a journey by script. Use the fixture titles as stable selectors for specific cards. Use the feature map for the full set of entry points.

| Feature | Browser actions and passing result |
| --- | --- |
| [Finder](features/finder.md) | From home, choose **Finder**, add a role with **+ Add role**, select a city or remote work, and choose **Find jobs**. Confirm **Finding jobs**, then a posting or an explicit empty result with its reason. Reopen criteria and confirm the saved selections. When postings are available, use **Y** then **S** and **Confirm skip**. Verify the cards advance and the decisions persist. From home, use **Find jobs**, **Find new jobs**, and **Open application review**. From the deck, also use **Find with saved criteria**. Verify both searches lead to application review and the worker prepares returned supported jobs. Report any result-dependent path you could not exercise. |
| [Job labeling](features/job-labeling.md) | Open **Label jobs** from home and press **Y** then **N** while focus is outside a field. Verify the card advances, **All caught up.** and the two-label count survive reload, and the pipeline gains no entries. Check `$CAREER_DATA_DIR/evals/labels.csv` for both labels. |
| [Career interview](features/career-interview.md) | Open **Start the interview**, enter `QA Engineer` in **Your answer**, and choose **Send answer**. Verify the reply and the location prompt in **Interview conversation**. Open **Import a document** and upload `$work/verification-resume.txt` through **Resume file**. Verify the import status and updated prompt. Answer `Chicago, IL` and verify the redirect to `/review` and zero pending questions after reload. |
| [Review flashcard](features/review-flashcard.md) | Open **Application review** from home, Finder results, and the prepared row's **Open review card**. Inspect the Intercom posting and its answers using the linked checklist. Edit a question and reload to verify the save. Use **Next card** and verify the first card stays in review. On the offline Example Studio card, attach `$work/verification-resume.pdf`, choose **Save edits**, and verify **No questions need your answer**. Use **Yes** and verify **Filled, not submitted** and a screenshot. Use **Skip with reason** on a separate scratch card and verify **Skipped** with the reason. Compare the submitted count to its seeded baseline. |
| [Application setup and follow-up](features/application-setup.md) | On `/apply` edit **Email** and **Cover letter template**, save both, and reload. Verify the saved values. Expand the Manual Studio iCIMS row. Verify **Open job posting** points to the fixture and copy **Proposed cover letter**. Read the clipboard and compare to the rendered letter. Exercise preparation via **Find with saved criteria**. Use **Yes** on the offline Example Instruments Workday card. Expect **Filled, not submitted** and the reason `Reached Workday Review in the offline fixture.` Use the linked functional specs for email verification and a question returned to the deck when the local wizard does not provide those scenarios. The submitted count stays at baseline. |
| [Packet review](features/packet-review.md) | Open **Review queue**. Use **Packet sections** to inspect **Job**, **Resume**, **Cover letter**, and **Form answers**. Open a sentence check and verify the source quote. Revise and observe the verdict and disabled approval while the check runs. Revert and verify the original text returns. Use **A** on the prepared packet before revising. With submission disabled, expect **DRY RUN — submit disabled**, one local approval for the displayed draft, and no submission attempt. Skip the preview packet and use **Revisit queue** to recover it. Open `/done` with pending packets and verify the redirect. The linked functional specs cover successful approval and the empty queue. |
| [Tracker](features/tracker.md) | Open **Tracker** after a dry run. Use **Applied**, **Interview**, **Offer**, and **Rejected** in **Filter applications**, then restore **All**. Expect only the matching historical company in each filter. Check **Applications over time** for separate dry runs and submissions, the working dry-run screenshot link in the pipeline, and the absence of the dry-run role from application history. |

## Evidence

Keep a report under `artifacts/verify-skill/` with one pass or fail per mapped feature. For a failure, name the action, the expected result, the actual result, and the smallest failing step. Record any partial coverage and which checks used simulated provider or employer responses.

Save before and after screenshots or a Playwright trace from the real browser. Save text from independently scrolling regions as well. Read the relevant persisted state after reload. Useful read-only sources include `/api/finder/runs/latest`, `/api/apply-deck`, `/api/apply-deck/activity`, and `/api/profile/interview/next`. For submission safety, compare submitted records and the `submission_attempt` records before and after decisions. For drafted text, inspect the scratch card's `answer_draft_run_id` and run events in the scratch database. Check for both draft and claim-check calls.

Drive mutations through the UI. The seed script provides preconditions. The offline employer forms replace the external employer boundary and the functional specs simulate API responses. Record those scopes with the result. Keep evidence local. Omit secrets, browser storage state, real profile data, and full provider payloads.

## Cleanup

Close Chromium and stop the launch in its terminal with Ctrl-C. `scripts/dev.py` stops the API, worker, and web process groups it started. Check that both loopback listeners are gone. In a shell with the launch's `work` and `evidence` values, remove the scratch copy and seed, then confirm the evidence still exists.

```sh
python3 - "$work" <<'PY'
from pathlib import Path
from shutil import rmtree
import sys

work = Path(sys.argv[1]).resolve()
assert work.parent == Path('/tmp').resolve() and work.name.startswith('verify-career-agent.')
assert (work / 'seed/deck-offline').is_dir()
rmtree(work)
PY
ls "$evidence"
```

Use the same cleanup after a failed run. Avoid killing unrelated processes by name.

## Helpers

Run `seed.py` from `backend/` with the command under Launch. It accepts an empty temporary directory and exits if the directory already contains data or submission is configured.
