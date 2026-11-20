# Completion planner contract

Implemented November 15, 2026. Offline verification only for this overhaul.

`backend/src/career_agent/planner.py` is the pure control plane;
`journeys.py` persists and executes its decisions under the existing single-worker
lease. Models still discover jobs, write letters, and interpret application forms.
This planner does not add a model call merely to count submissions or enforce limits.

New journeys prepare a target number of applications. Review-ready drafts reserve slots until the user approves each application. A blocked candidate remains
inspectable and can be replaced. Discovery receives all owned/attempted job IDs;
returned candidates are also checked by normalized posting identities. Replacement
work is bounded to three discovery rounds and twice the requested target in total
candidates, subject to the existing API/browser limits. A discovery round with no
new candidates stops the workflow rather than repeating the same search forever.

Unconfirmed submission attempts reserve target slots. They are never blindly
replayed or replaced: otherwise a delayed receipt could cause the workflow to
exceed the requested preparation target. Persisted confirmed receipts are
reconciled before allocating further work. A confirmed receipt remains authoritative
even after the tracker advances to interview, offer, rejection, or withdrawal. Replacements are disabled for workflows
explicitly created from an exact saved discovery result and for legacy workflows
without the new planner policy. Legacy terminal `partial` journeys remain
non-resumable; creating a new authorized journey is explicit rather than silently
changing their scope.

The journey exposes `progress` (confirmed, uncertain, blocked, pending, open slots)
and `planner_decisions` with reasons and timestamps. Per-job checkpoints preserve
application `blocker_code` and `planner_action` for inspection. Reaching the target completes
the journey even if earlier candidates remain blocked. Questions for those earlier
candidates are retained as evidence, but do not require answering to finish the goal.

Replacement discovery is checkpointed before remote work; a crash never silently
starts a second discovery. An interrupted discovery requires reconciliation. Newly
created workflows prepare employer forms. Each submission needs a persisted human approval for that draft. Employer accounts and verification require user handoff.

Remaining limitations: this is a bounded deterministic planner, not a free-form
planning LLM. It does not automatically reconcile employer email receipts, decide
which strategy should replace an ineffective search, or relax hard preferences.
Those must not be inferred from a passing offline test. Live validation on three
jobs comes after application tools and QA pass.
