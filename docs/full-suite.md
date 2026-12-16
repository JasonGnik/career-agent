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

## Focused drafting replay

Run these checks from `backend/` without provider access. Supply the private fixture directory and a recording directory containing a completed results file and its event database. Keep both outside the checkout.

```sh
timeout 30 uv run --locked python scripts/eval_application.py --offline --repeat 5
timeout 30 uv run --locked python scripts/eval_application.py --offline --holdout
timeout 60 uv run --locked python scripts/replay_reviews.py "$fixtures" "$recording"
```

The first two commands exercise ranking, letter substitution and two questions per application. They fail if a supported example lacks a citation, an unsupported answer appears, or a provider call is needed. Inspect each draft against its source and duty. Six roles repeat five times, followed by four additional cases. These ten distinct inputs do not estimate cost across a distribution of employers.

| Measure | Round 1 at 75f8535 | Round 2 |
| --- | ---: | ---: |
| Estimated model cost per application | $0.000981 | $0 |
| Model calls for 34 applications | 113 | 0 |
| Cited drafts for 34 supported questions | 26 | 34 |
| Drafts with unsupported details | 4/26 | 0/34 |
| Unsupported questions withheld | 34/34 | 34/34 |
| Private label agreement, counting incomplete as misses | 108/130 | 108/130 |
| Fabrications accepted among completed reviews | 0/57 | 0/57 |
| Repeated matching review requests sent to replay | 153 | 0 |

Round 1 costs come from recorded provider charges. Round 2 used deterministic examples and abstentions even on the first pass. The model fallback still incurs charges for unfamiliar questions. The separate cache test in `tests/test_profile_prose.py` uses a simulated writer to verify batching and reuse across employers.

The private labels evaluate claim checking. They cannot grade the new prose. The historical checker scored 123/130. For a comparable baseline, run the same replay script against both code revisions using the fourth held-out recording. It matches the tool, stage, proposed line, evidence and claim context. Historical prompts, models and derived quantity hints differ. The script adapts the old rationale field and counts missing replies as unavailable. Both revisions completed 111 reviews and agreed with 108 labels. Nineteen were incomplete, including eight fabrications. All 130 outcomes stayed identical. The cold run matched 153 requests and lacked 47 replies. Those 47 requests remain unresolved on repeat.

See the [Workday posting results](workday-check.md) for the public authentication boundary and separate local wizard check.
