# Engineering agreement

- Build locally in this repository. Do not modify or copy Waku runtime state.
- Preserve separate agent harnesses, scoped memories, and per-agent evaluations.
- Users provide resumes and preferences; models select semantic and procedural memory without manual fact entry or confirmation. Preserve source links and uncertainty. This is a personal agent testing workspace. Keep memory and traces directly inspectable; prioritize small real searches before consumer UI, saved-job workflows, or application metrics.
- No real applications or messages without explicit user authorization.
- Do not run live model experiments without an agreed cap. Offline tests are the default.
- Never print keys, read unrelated credential files, or commit private runtime data.
- Keep source observations and model judgments distinguishable in the UI.
- Explain significant decisions and leave manageable learning tasks for the user.
- Verify meaningful behavioral changes with offline tests and user-facing changes in the browser.
- Document actual implementation separately from planned functionality. No claims of production readiness.
- License is undecided; do not publish until selected.

## Tavily development skills

- Tavily development skills are project-local in `.agents/skills/tavily-search` and `.agents/skills/tavily-sdk`. Use them only for Career Agent work. Do not install global copies or run `tvly init` to restore global skills.
- These Codex development skills are separate from the Opportunity Agent’s runtime procedures in `agents/opportunity/skills`.
