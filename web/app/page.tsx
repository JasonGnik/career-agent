import Link from 'next/link';
import { TopBar } from './shell';

export default function LandingPage() {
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
            <Link className="primary-button" href="/finder?view=applications">Find jobs</Link>
            <Link className="queue-link" href="/interview">Start the interview</Link>
          </div>
        </div>
      </main>
    </>
  );
}
