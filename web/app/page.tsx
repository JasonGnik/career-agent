'use client';

import { useEffect, useState } from 'react';
import { api } from './api';
import Link from 'next/link';
import { TopBar } from './shell';

export default function LandingPage() {
  const [firstVisit, setFirstVisit] = useState(true);
  useEffect(() => {
    const controller = new AbortController();
    api<{ started: boolean }>('/profile/intake/status', { signal: controller.signal })
      .then(status => setFirstVisit(!status.started))
      .catch(() => setFirstVisit(false));
    return () => controller.abort();
  }, []);
  const interview = { href: '/interview', label: 'Start the interview' };
  const finder = { href: '/finder?view=applications', label: 'See search plan' };
  const primary = firstVisit ? interview : finder;
  return (
    <>
      <TopBar context={<nav className="home-nav" aria-label="Workspace">
        <Link href={finder.href}>Plan</Link><Link href="/apply">Application review</Link><Link href="/tracker">Tracker</Link><Link href="/settings">Settings</Link>
      </nav>} />
      <main className="landing">
        <div className="hero-copy">
          <h1>Applications,<br />without the slog.</h1>
          <p>Start with your résumé. I’ll find matching jobs and prepare applications for you to review.</p>
          <div className="hero-actions">
            <Link className="primary-button" href={primary.href}>{primary.label}</Link>
            {!firstVisit && <Link className="queue-link" href={interview.href}>Update interview</Link>}
          </div>
        </div>
      </main>
    </>
  );
}
