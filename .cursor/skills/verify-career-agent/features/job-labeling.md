# Job labeling

Label jobs records candidate judgments for a loaded evaluation batch.

## Sub-features

- `label` adds a Yes or No to the current job.
- `completion` reports the completed batch and preserves labels after reload.

## How to get to it (user POV)

- Choose **Label jobs** from home or application review, or open `/finder/label`.

## Driving it with Playwright

Preconditions

- Load at least two jobs into a disposable workspace with the Finder `label-load` command. Run `uv run python -m career_agent.finder label-load --help` from `backend/` for the batch inputs.

- **Record labels.** Use `page.goto('/finder/label')`. Press **Y** outside an input and wait for the next job heading. Press **N** and confirm that the counter advances again.
- **Verify completion.** Label the final job and reload. Confirm that **All caught up.** and the labeled count persist. Check that those jobs gained no new application pipeline entries.

## Gotchas

- **No labeling batch is loaded.** means the workspace lacks the data needed for this journey.
- Labels are evaluation data. Use the application deck for actual application decisions.
