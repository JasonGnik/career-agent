import Link from 'next/link';

export function ReviewBar({loaded, live, workdayDraft, position, total, questions, questionsOnly, filter}: {
  loaded: boolean; live: boolean; workdayDraft: boolean; position: number; total: number; questions: number;
  questionsOnly: boolean; filter: (only: boolean) => void
}) {
  const pending = questionsOnly ? questions : total;
  return <header className="graphite-bar">
    <Link href="/" className="graphite-brand" aria-label="Career Agent home"><i aria-hidden="true"/>Career Agent</Link>
    {loaded && <div className="graphite-filter" role="group" aria-label="Filter review cards">
      <button aria-pressed={!questionsOnly} onClick={() => filter(false)}>All ({total})</button>
      <button aria-pressed={questionsOnly} onClick={() => filter(true)}>Open questions ({questions})</button>
    </div>}
    {loaded && <span className="graphite-queue" aria-live="polite">
      {position ? `${position} of ${pending} to review` : `${pending} left to review`}
    </span>}
    {loaded && <span className="graphite-mode">{live ? 'Live submission enabled' : workdayDraft ? 'Workday draft only' : 'DRY RUN — submit disabled'}</span>}
    <nav className="graphite-nav" aria-label="Application workflow">
      <Link href="/finder?view=applications">Search criteria</Link>
      <Link href="/tracker">Tracker</Link>
    </nav>
  </header>;
}
