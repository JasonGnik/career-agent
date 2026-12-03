import Link from 'next/link';

export function ReviewBar({loaded, live}: {loaded: boolean; live: boolean}) {
  return <header className="graphite-bar">
    <Link href="/" className="graphite-brand" aria-label="Career Agent home"><i aria-hidden="true"/>Career Agent</Link>
    <span className="g-label graphite-context">Review</span>
    {loaded && <span className="graphite-mode">{live ? 'Live submission enabled' : 'DRY RUN — submit disabled'}</span>}
  </header>;
}
