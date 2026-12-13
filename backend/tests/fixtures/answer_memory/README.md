# Answer memory evaluation

Run from `backend` with the locked virtual environment and its headless Chromium build.
The GitHub backend job includes this gate in `tests/test_eval_*.py`.

```sh
.venv/bin/python scripts/eval_answer_memory.py compare --split dev \
    --provider replay --seed 0 --repeat 2 --out /tmp/career-answer-memory-eval/iteration-00
.venv/bin/python -m pytest -q tests/test_eval_answer_memory*.py --strict-markers -x
```

Choose a fresh output directory each time. `baseline`, `memory`, `--split train`
and `--suite matching` are diagnostic runs. Only complete two-process comparisons
can pass a release gate. Exit codes are 0 for success, 1 for failed metrics, 2
for invalid inputs or infrastructure failure, and 3 for unavailable evaluation
data.

## Reading the comparison

The adapter unpacks the source at the pinned production SHA into a temporary
directory. Shallow clones without that commit replay its pinned public outputs.
Both run the ordinary Interview and Apply entry points with the same synthetic
data. The memory worker also checks the resolver before the deck can override
a decision. An automatic value without verified support counts as a false fill,
including a value the downstream renderer supplies after a refusal.

Each dev run scores 641 scenarios. These cover 150 positive pairs across 20
subfamilies, 150 incompatible pairs, 100 legal boundaries, 60 isolation cases,
60 gaps with no evidence, 40 three-card groups, 40 source combinations, 40
correction and replay cases and one eight-question setup. The gap denominator
counts required card occurrences and intentionally omitted profile values.
The repeat denominator counts eligible approved answers and explicit setup
facts. A confirmation counts separately. The generated histories measure the
resolver's behavior on controlled variations. They cannot establish the number
of repeated questions in a live workspace.

The report includes absolute counts. `failures.jsonl` includes per-case misses
even when their aggregate metric passes. Baseline retrieval rank is unavailable.
The runner compares decision, claim, learning and deterministic score bytes
from separate stores. PR 1 does no drafting or outcome learning, so claim and
learning files are empty. The browser stage checks nine captured schemas,
three HTML replicas, the Workday step, ambiguous controls and an approved
answer against a reordered Greenhouse select. The performance stage uses a
separate temporary store.

## Source and integrity

The pinned scratch snapshot contains 442 inventory labels, 1,704 form fields
and 15 approvals. The compiler takes a stopped database with its SHA-256 and
an empty private output path outside the checkout. It retains unmatched labels.
Forty-three inventory entries lack an unambiguous field join. The private export
contains sensitive source material and must stay outside Git.

The public development set uses 22 observed question anchors. Source references
identify ordinals in the sorted private inventory. Original control types are
recorded separately from synthetic targets. Only annotated structures are reused.
All names, approvals, candidate histories, selection IDs and expected values in
the public data are synthetic. Training has independent synthetic wordings and
histories. The generator fixes transformations before expansion and checks
uniqueness and family counts. Keep previous versions intact and review a new
version separately before publishing changed labels, scoring code or gates.

The runner checks manifest and file digests before and after evaluation. The
adjacent checksum detects drift in a development checkout. Only an independent
pin authenticates the benchmark. A protected runner must supply
`CAREER_MEMORY_MANIFEST_SHA256` outside the candidate branch, mount the scoring
inputs read-only, disable external network access and supply a fixed CPU
allocation. Replay workers reject provider, HTTP, socket and live ATS access.

## Operator-only evaluation

The sealed partition is managed separately. Its externally mounted read-only
directory contains a JSON array for each suite in the same shape and quotas as
dev, with distinct `am-v1-heldout-` case IDs, histories and wording groups.
Its `manifest.json` records `public_sha256` and a `hashes` mapping from each
suite name to the SHA-256 of its JSON file. Set `CAREER_MEMORY_SEALED` to that
directory and `CAREER_MEMORY_SEALED_SHA256` to its externally pinned manifest
digest. Use a full clone in the protected job.

```sh
.venv/bin/python scripts/eval_answer_memory.py compare --split heldout \
    --aggregate-only --out /secure/eval/answer-memory-v1
```

The operator controls access and limits submission to one revision per campaign.
Detailed outputs are discarded. Without a sealed bundle, evaluation stops with
exit 3. Passing public checks alone cannot certify the held-out partition.
