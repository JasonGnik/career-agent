# Planner and application execution overhaul — November 15, 2026

Implemented locally and tested offline. No paid calls or real applications were
made during this overhaul. This is not universal ATS support or an MVP readiness claim.

## Completion contract

`backend/src/career_agent/planner.py` is a deterministic planner, not another paid
LLM. Models interpret jobs and questions; code enforces the submission target,
authorization, budget, ownership, and uncertainty rules. `journeys.py` persists its
decisions and invokes the existing discovery, writing and application harnesses.

New find-and-apply workflows target confirmed applications, not attempted jobs.
Blocked candidates can be replaced within three discovery rounds and twice the
requested candidate count. An uncertain submission reserves a slot until reconciled.
Missing personal answers, account requirements, and challenges do not block other
candidates. Exact saved-job workflows retain their exact scope and do not silently
start new searches. Old workflows are not automatically upgraded to broader scope.
The same browser-worker lease and approved API ledger still apply.

Confirmed receipts remain authoritative when the tracker later advances to interview,
offer, rejection, etc. A replacement never erases the blocked job or its evidence.

## Application tool contract

`backend/src/career_agent/application_tools.py` contains read-only inspection,
capability schemas, checked dispatch, field verification helpers, upload acceptance,
and post-action outcomes. `applying.py` wires these into the live runtime loop.

- `inspect_application`: accessible controls, missing fields, visible validation,
  pending uploads, challenge/account signals, platform metadata, state fingerprint.
- `fill_fields`: one verified profile field per call, with exact readback. It is
  intentionally not an atomic multi-field batch yet.
- `resolve_answers`: enter an evidence-backed answer for an observed question.
  The judgment model gets actual posting text or the saved description fallback.
- `attach_materials`: original resume or job-specific letter, wait/check upload state.
- `advance_step`: observed navigation plus post-action evidence. No-progress and
  validation are distinct from success; repeated unchanged actions are bounded.
- `report_blocker`: typed outcome and evidence for the planner.
- `submit_application`: fresh readiness, authorization and duplicate checks; a
  click without employer confirmation is uncertain, never automatically repeated.
- `ensure_account`: executor-only credential tool, described below.

Model calls must use a capability actually offered on that turn. The legacy generic
browser-action name cannot bypass restrictions. Full actions remain in traces while
only the recent action tail is sent to the navigation model. A successful browser
click is not reported as a successful step without state evidence.

Optional SMS-update refusal is a policy answer, not a user-confirmed personal fact.
Unknown relatives, contracts and other unestablished facts remain unknown.

## Account handling and its boundary

`application_accounts.py` generates unique random passwords and saves them using
an explicit macOS Keychain backend through keyring. No plaintext/null fallback.
Credentials are keyed by candidate, employer tenant and email. Shared-host page and
form-action tenants are checked before filling. Only references and state go in the
application database or traces. A registration attempt is persisted before dispatch;
an uncertain registration is not blindly repeated.

Supported: one unambiguous, same-destination email/password registration or login
form with an identified account button. Additional required fields/consents, missing
credentials, verification and unsupported forms become explicit handoffs. The
current tool does not automatically accept account terms, recover lost passwords,
follow email verification links, or handle cross-origin SSO. Redirecting account
flows that cannot retain the exact job/tenant binding fail closed. A passwordless
login page or a Create Account link still needs a platform-specific entry adapter.
OS Keychain may require local access permission during its first live use; tests use
an injected fake vault and have not proved real Keychain access on this machine.

This is a secure foundation, not verified Workday/iCIMS account coverage.

## Platform coverage and remaining gaps

`application_platforms.py` identifies Ashby, Greenhouse, LinkedIn, Workday, iCIMS,
Paycom, ADP, Rippling and custom sites and reports honest capability metadata. It
is a registry, not a claim that each platform has a complete adapter.

Native `type=submit` Next/Continue controls remain blocked until an adapter can
establish the intermediate-step contract without bypassing final-submit accounting.
Unfamiliar DOM widgets, cross-site authentication, and delayed/no submission receipts
still need targeted work. Automatic reconciliation/retry after uncertain submission
is not implemented. The planner will reserve those slots rather than over-apply.

## Offline evidence and next live milestone

Final validation: **713 backend tests passed**, frontend TypeScript check passed,
and the workflow UI passed a headless browser check with mocked API responses.
Independent QA found no remaining blocking findings in this offline scope.

Tests cover blocked candidate replacement, uncertainty capacity, duplicate identities,
crash checkpoints, tracker advancement, missing SMS choices, unchanged navigation,
field values silently replaced by page JS, pending/failed uploads, renamed/stale
controls, newsletter versus registration forms, credential isolation and replay.
Independent QA regressions live in `backend/tests/test_overhaul_qa.py`.

The Agents workflow now offers a three-job target, explains account authorization,
and displays confirmed/pending/blocked/uncertain progress. Browser verification used
mock API responses; no real workflow was launched.

Next: a controlled three-job live test using the existing budget, one browser worker,
original resume and adapted letter. Verify receipts and tracker updates, inspect
replacements and typed blockers, and report cost. Test an account-required platform
as an explicit capability check; do not promise its success based on synthetic tests.
Only expand to ten after reviewing those results.
