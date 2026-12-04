'use client';

import Link from 'next/link';
import { useEffect, useState } from 'react';
import { api } from './api';
import type { PacketHead } from './types';
import { Pip } from './pip';
import { TopBar } from './shell';

export default function LandingPage() {
  const [count, setCount] = useState<number | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    api<PacketHead[]>('/review-packets', { signal: controller.signal })
      .then(heads => setCount(heads.length))
      .catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, []);

  return (
    <>
      <TopBar context={<nav className="home-nav" aria-label="Workspace">
        <Link href="/finder">Finder</Link><Link href="/finder/label">Label jobs</Link><Link href="/apply">Application review</Link><Link href="/tracker">Tracker</Link>
      </nav>} />
      <main className="landing">
        <div className="hero-copy">
          <h1>Applications,<br />without the slog.</h1>
          <p>Set your search criteria, then review each application before sending it.</p>
          <div className="hero-actions">
            <Link className="sticker-button" href="/finder?view=applications">Find jobs</Link>
            <Link className="queue-link" href="/interview">Start the interview</Link>
            {count !== null && count > 0 && <Link className="queue-link" href="/review">Review queue ({count})</Link>}
            {failed && <Link className="queue-link" href="/review">Check review queue</Link>}
          </div>
        </div>
        <div className="hero-art" aria-hidden="true">
          <div className="hero-mint" />
          <Pip />
          <span className="sticker time-sticker">15 min</span>
          <span className="sticker approval-sticker">Approved</span>
          <span className="sticker star-sticker">★</span>
          {count !== null && count > 0 && <span className="sticker ready-sticker">{count} ready</span>}
        </div>
      </main>
    </>
  );
}
