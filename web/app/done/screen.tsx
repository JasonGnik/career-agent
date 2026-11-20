import Link from 'next/link';
import { Pip } from '../pip';
import { TopBar } from '../shell';

export function DoneScreen({ count = 0 }: { count?: number }) {
  return (
    <>
      <TopBar context={count ? `${count} of ${count}` : 'Review complete'} />
      <main className="done">
        <div className="done-art" aria-hidden="true">
          <Pip />
          <span className="ink-stamp">{count ? 'SENT' : 'CLEAR'}</span>
          <span className="confetti"><i /><i /><i /><i /><i /><i /><i /></span>
        </div>
        <div className="done-copy">
          <h1>Queue clear.</h1>
          <p>{count
            ? `Submission confirmed for ${count === 1 ? 'one application' : count + ' applications'}. Follow the next steps in your tracker.`
            : 'There are no packets waiting for review. You can follow your applications in the tracker.'}</p>
        </div>
        <Link className="sticker-button" href="/tracker">Open the tracker</Link>
      </main>
    </>
  );
}
