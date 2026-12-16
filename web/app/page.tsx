'use client';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import { ArrowRight } from 'lucide-react';
import { api } from './api';
import { CommandBar } from './shell';

type Progress = { started: boolean; resume_step?: string };

export default function LandingPage() {
  const [progress, setProgress] = useState<Progress>();
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    api<Progress>('/profile/intake/status', { signal: controller.signal })
      .then(setProgress)
      .catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, []);
  const resume = progress?.resume_step;
  const ready = progress?.started && !resume;
  const review = resume === 'review';
  return (
    <>
      <CommandBar />
      <main className="landing">
        <div className="hero-copy">
          <span className="flow-label">{ready ? 'Search plan' : resume ? 'Interview saved' : 'Career Agent'}</span>
          <h1>{ready ? 'Find your next role.' : resume ? 'Pick up where you left off.' : <>Applications,<br />without the slog.</>}</h1>
          <p>{ready ? 'Check your criteria and start a new search, or review the jobs you already found.'
            : resume ? 'Check your answers before you start searching. You can change them at any time.'
            : 'Start with your résumé. I’ll find matching jobs and prepare applications for you to review.'}</p>
          {failed ? <p role="alert">Couldn’t load your progress. <button onClick={() => location.reload()}>Try again</button></p>
            : !progress ? <p role="status">Checking your progress…</p> :
            <div className="hero-actions">
              <Link className="primary-button" href={ready ? '/finder?view=applications' : review ? '/interview#review' : '/interview'}>
                {ready ? 'See search plan' : review ? 'Review profile' : resume ? 'Continue interview' : 'Start the interview'} <ArrowRight size={17}/>
              </Link>
              {ready && <Link className="queue-link" href="/apply">Review jobs</Link>}
            </div>}
        </div>
      </main>
    </>
  );
}
