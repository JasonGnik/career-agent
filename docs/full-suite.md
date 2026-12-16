# Verify the application journey

Start with the locked dependencies in the [verification guide](../.cursor/skills/verify-career-agent/SKILL.md).
Keep submission disabled. Use a disposable display and synthetic inputs. Keep all results under the ignored `artifacts/verify-skill/` directory.

## Local accounts

From `backend/`, run the following command.

```sh
xvfb-run -a uv run --locked python ../web/tests/personas.py
```

The script builds an isolated production frontend and starts a local accounts server on loopback ports 3673 and 8673. It creates six candidates on desktop and mobile. Each signs up, signs out, signs in, uploads a text résumé, completes the interview, confirms their profile and starts a search. The browser substitutes the search response and seeds two synthetic openings. Real workers prepare offline forms. Each candidate skips one job, fills the other, checks Tracker and changes their cover letter style.

Read each `result.json` with its screenshots and video. The timer includes evidence collection and ends the first-application measurement when Tracker shows a dry run. Clicks exclude typing and programmatic file selection. A gap over two seconds, an offscreen click or document overflow flags possible friction for review. These flags cannot measure human hesitation. A zero model charge is expected for this run.

## Seeded workspace

Launch the disposable stack in the verification guide. Then run the following command from the repository root using the guide's variables.

```sh
xvfb-run -a backend/.venv/bin/python scripts/verify_stack.py "$work" "$evidence" --web-port "$web_port"
```

With a keyless live launch, append `--search` to read Freehire. Results depend on the current listings. Only the offline employers receive dry-run decisions. Check `report.json` for saved outcomes and unchanged submission counts. Use a fresh seed for each run.

## Public forms

From `backend/`, run the following command with a public Greenhouse job URL.

```sh
uv run --locked python ../scripts/check_public_forms.py ../artifacts/verify-skill/public "$url"
```

The browser allows only reads while loading. It goes offline before filling. Check the required groups, failed controls and verified values separately. The contact-field assertion alone does not prove the entire form was complete.

## Cost and correctness

From `backend/`, run the offline checks and compare history endpoints on 200 synthetic records.

```sh
uv run --locked pytest -qs tests/test_eval_*.py
uv run --locked python scripts/benchmark_history.py
```

The next two commands spend money. They require an Anthropic key in the environment. Each command uses a fresh ledger with a $0.25 cap. Track cumulative spend separately across runs.

```sh
uv run --locked python scripts/eval_application.py --live
uv run --locked python scripts/eval_application.py --live --holdout
```

Each case checks deterministic location ranking and template substitutions and asks for two answers. One question has supporting evidence. The other asks about work absent from the record. Review the emitted drafts against their evidence and the synthetic posting. Count missing supported drafts and unsupported details separately. Use the final ledger total divided by the number of completed cases. The cost covers drafting and checks for those two questions. External discovery, generated letters and offline browser execution are separate workloads.
