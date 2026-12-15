'use client';

import { useEffect, useState } from 'react';
import { api } from './api';
import Link from 'next/link';
import { TopBar } from './shell';

export default function LandingPage() {
  const [firstVisit, setFirstVisit] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    api<{ started: boolean }>('/profile/intake/status', { signal: controller.signal })
      .then(status => setFirstVisit(!status.started))
      .catch(() => setFirstVisit(false));
    return () => controller.abort();
  }, []);
  const interview = { href: '/interview', label: 'Start the interview' };
  const finder = { href: '/finder?view=applications', label: 'Find jobs' };
  const [primary, secondary] = firstVisit ? [interview, finder] : [finder, interview];
  return (
    <>
      <TopBar context={<nav className="home-nav" aria-label="Workspace">
        <Link href="/finder">Finder</Link><Link href="/finder/label">Label jobs</Link><Link href="/apply">Application review</Link><Link href="/tracker">Tracker</Link><Link href="/settings">Settings</Link>
      </nav>} />
      <main className="landing">
        <div className="hero-copy">
          <h1>Applications,<br />without the slog.</h1>
          <p>Set your search criteria and choose how much to review before applying.</p>
          <div className="hero-actions">
            <Link className="primary-button" href={primary.href}>{primary.label}</Link>
            <Link className="queue-link" href={secondary.href}>{secondary.label}</Link>
          </div>
        </div>
      </main>
    </>
  );
}
