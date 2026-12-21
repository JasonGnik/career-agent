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
  const quickStart = process.env.NEXT_PUBLIC_CAREER_DESKTOP === '1' && !ready && !resume;
  const review = resume === 'review';
  return (
    <>
      <CommandBar />
      <main className="landing">
        <div className="hero-copy">
          <h1>{ready ? 'Find your next role.' : review ? 'Your profile is ready to review.' : resume ? 'Continue your interview.' : 'Create your job search profile.'}</h1>
          <p>{ready ? 'Search using your saved preferences or review jobs you already found.'
            : review ? 'Check your answers and confirm your profile to use it in your next search.'
            : resume ? 'Your answers are saved. Continue with the next question.'
            : quickStart ? 'Add your résumé, choose a role and set your location to find jobs. You can finish the interview later.'
              : 'Start with your résumé. I’ll find matching jobs and prepare applications for you to review.'}</p>
          {failed ? <p role="alert">Couldn’t load your progress. <button onClick={() => location.reload()}>Try again</button></p>
            : !progress ? <p role="status">Checking your progress…</p> :
            <div className="hero-actions">
              {quickStart && <Link className="primary-button" href="/finder?setup=1">Set up your search <ArrowRight size={17}/></Link>}
              <Link className={quickStart ? 'queue-link' : 'primary-button'} href={ready ? '/finder?view=applications' : review ? '/interview#review' : '/interview'}>
                {ready ? 'Find jobs' : review ? 'Review profile' : resume ? 'Continue interview' : 'Start the interview'} <ArrowRight size={17}/>
              </Link>
              {progress.started && <Link className="queue-link" href="/apply">Review jobs</Link>}
            </div>}
        </div>
      </main>
    </>
  );
}
