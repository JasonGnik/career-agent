import type { Agent } from './types';

const guides: Record<string, { goal: string; steps: string[]; memory: string; finish: string }> = {
  opportunity: {
    goal: 'Turn your search settings into a batch of relevant, source-linked jobs. Your resume is not used to judge fit at this stage.',
    steps: ['Receive the roles, filters and requested job count.', 'Search for a batch of leads using the selected source: LinkedIn browser, Tavily or employer boards.', 'Read promising postings together, reusing cached evidence. Check closures, prior applications, filters and uncertainty.', 'Save supported matches and distinguish excluded jobs from candidates still needing review.'],
    memory: 'Loads recent explicit search feedback at the start; can retrieve other preferences, facts, active procedural lessons and dated outcomes. The baseline discovery skill loads on demand.',
    finish: 'Stops when the target is reached, a resource limit is reached, or the model stalls. Partial results are saved. It does not apply. A preparation batch can queue the optional research stages you selected after discovery.',
  },
  writing: {
    goal: 'Adapt your uploaded base cover letter for one job in a single pass, keeping the original resume unchanged.',
    steps: ['Snapshot the job, resume facts and closest reusable resume or letter base.', 'Use the job description to decide whether an edit adds value; no change is a valid outcome.', 'Ground candidate claims in your source material and keep any company evidence separate.', 'Save the draft, before-and-after changes, evidence and questions for your review. Nothing is submitted.'],
    memory: 'Saved material versions are durable inputs. The writer uses a task-specific snapshot, not every historical report. Your edits create new versions and leave previous run inputs unchanged.',
    finish: 'Returns a draft or an explicit incomplete outcome within its configured limits. It cannot apply, send messages or invent candidate qualifications.',
  },
  company: {
    goal: 'Explain one employer and the business context of a selected job, using inspected public sources.',
    steps: ['Receive a saved snapshot of the job and its observed employer link.', 'Search public sources with Tavily and read useful pages together, reusing shared evidence.', 'Select exact evidence excerpts for concise findings about the company, product and role.', 'Save a cited report with dates, unresolved questions and a separate run trace.'],
    memory: 'Can retrieve and retain company-agent facts and procedural lessons. Its dated outcomes have their own agent scope in the episodic database.',
    finish: 'Finishes after a useful report or a resource endpoint. One evidence correction is allowed; valid findings survive other rejected items. It cannot browse your LinkedIn session or contact anyone.',
  },
  recruiter: {
    goal: 'Find publicly supported recruiting contacts for one employer and role, while keeping vacancy ownership uncertain unless evidenced.',
    steps: ['Receive the selected job and, when available, the company report as background.', 'Search and read public job-poster, employer-team or professional-profile sources through Tavily.', 'Cite exact excerpts supporting each person’s name, professional title and employer relationship.', 'Save supported contacts or an honest no-contact result, with unresolved questions and source links.'],
    memory: 'Uses its own recruiter-agent facts, procedural lessons and episodes. Company evidence can be reused, but a previous report is not proof of a new claim.',
    finish: 'Finishes after a supported report or a resource endpoint, with at most one evidence correction. No emails are guessed, messages sent or applications submitted.',
  },
};

export function AgentGuide({ agent }: { agent: Agent }) {
  const guide = guides[agent.id];
  if (!agent.implemented || !guide) return null;
  return <section className="panel agent-guide" aria-label={`How ${agent.name} works`}>
    <h3>How {agent.name} works</h3>
    <p>{guide.goal}</p>
    <ol>{guide.steps.map(step => <li key={step}>{step}</li>)}</ol>
    <details><summary>Memory, model and stopping rules</summary>
      <p>{guide.memory}</p><p>{guide.finish}</p>
      <p className="muted">Current model: {agent.model}. The implemented agents currently share the model setting, with separate instructions, working context, memory scopes and traces. Retrieval and memory retention are optional tool choices; no scheduled consolidation runs.</p>
    </details>
  </section>;
}
