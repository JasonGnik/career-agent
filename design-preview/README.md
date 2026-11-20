# Astryx design study

Local, interactive previews for Career Agent. This is a separate Vite app using
Astryx 0.7.11 (`Button`, `Badge`, `Card`, `TextInput`, `Dialog`, and `Theme`) with
custom layout and theme CSS. It does not import the backend, read credentials,
load a resume, start agent runs, or submit applications. Roles, facts, traces and
costs are illustrative. Preview settings reset on reload.

```sh
cd /Users/jasonking/Projects/career-agent/design-preview
npm ci
npm run dev
```

Open http://127.0.0.1:3001. Switch directions using the top bar:

- `?style=workspace`: Fieldwork — sage, spacious opportunity cards.
- `?style=console`: Control room — compact table with adjacent run trace.
- `?style=pipeline`: Studio — lavender workflow and future-stage board.

Try filtering roles, inspecting an opportunity, changing preview search settings,
and opening Harness, Memory or LLM Ops. Native Astryx dialogs support Escape and
modal focus. Future agents and sample metrics are explicitly labeled.

`npm run build` checks TypeScript and builds the static preview. The current Vite
build reports upstream `use client` directives (this entire app is client-side)
and a bundle size warning; these do not fail the build. Before merging a chosen
style into the main Next app, review component loading and CSS isolation.

Source files: `src.tsx` (content and interactions), `styles.css` (three layouts),
`package.json` and `package-lock.json` (pinned dependencies). Screenshots live in
`../docs/screenshots/astryx/`.

Validation: TypeScript and production build passed; browser checks covered all
three directions, filtering, detail dialog + Escape, preview settings, harness,
memory, and LLM Ops. Checked the desktop and default narrower in-app layout.
No job-search experiment was run during this UI study.

## What the real first pass does

1. Snapshot the resume, preferences, and scoped memory. Load system and search skill.
2. Retrieve relevant prior memory, then let the model choose search queries.
3. Call Tavily; extract individual job records from returned source evidence.
4. Apply structured filters and return source-linked fit assessments with unknowns.
5. Save the run episode, any model-selected supported memory, reference-validation
   results, trace events, tokens and estimated costs.

Use a small target (three assessments) for the first real test. Zero or fewer
results is acceptable when evidence is inadequate. Limits are currently eight
outer model turns and three search tool calls; discovery also makes extraction
model calls. The test ends at discovery/assessment. Source-reference validation
is not proof of job relevance, availability, or factual grounding; review manually.

Not built: cross-board canonical job matching, applied-job exclusion, batch handoff
queue, company/recruiter agents, writing agent, Chromium interaction and application
submission. Desired later flow: discover batch → match/deduplicate canonical
postings and exclude prior applications → company and recruiter research → tailor
materials → supported application route → record the confirmed outcome. Finding
someone in recruiting does not establish that they own the specific vacancy.

Reference: https://github.com/meta/astryx/tree/main/packages/core
