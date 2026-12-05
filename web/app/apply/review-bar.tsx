import Link from 'next/link';

export function ReviewBar({loaded, live, workdayDraft, position, pending}: {
  loaded: boolean; live: boolean; workdayDraft: boolean; position: number; pending: number
}) {
  return <header className="graphite-bar">
    <Link href="/" className="graphite-brand" aria-label="Career Agent home"><i aria-hidden="true"/>Career Agent</Link>
    <span className="g-label graphite-context">Review</span>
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
