'use client';

import { LoadState } from './load-state';
import { useEffect, useState } from 'react';
import Link from 'next/link';
import { ArrowRight } from 'lucide-react';
import { JobLink } from './finder/job-link';
import { api } from './api';
import { hasProvider, ProviderForm, useSettings } from './settings/provider';
import './settings/settings.css';
import { CommandBar } from './shell';

type Progress = { started: boolean; resume_step?: string };

export default function LandingPage() {
  const { settings, setSettings } = useSettings();
  const [setup, setSetup] = useState(false);
  const [progress, setProgress] = useState<Progress>();
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    api<Progress>('/profile/intake/status', { signal: controller.signal })
      .then(setProgress)
      .catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, []);
  if (!progress) return <>
    <CommandBar />
    <main className="landing"><LoadState subject="your progress" error={failed} /></main>
  </>;
  const resume = progress?.resume_step;
  const ready = progress?.started && !resume;
  const quickStart = process.env.NEXT_PUBLIC_CAREER_DESKTOP === '1' && !ready && !resume;
  const offerSetup = progress && !progress.started && !resume && settings && settings.live_enabled
    && !settings.read_only && !hasProvider(settings);
  if (setup && settings) {
    const connected = hasProvider(settings);
    return <>
      <CommandBar />
      <main className="landing">
        <div className="provider-setup">
          <ProviderForm setup settings={settings} onSettings={setSettings} />
          <div className="hero-actions">
            {connected && <Link className="primary-button" href={quickStart ? '/finder?setup=1' : '/interview'}>
              {quickStart ? 'Set up your search' : 'Start the interview'} <ArrowRight size={17} />
            </Link>}
            <button type="button" className="queue-link" onClick={() => setSetup(false)}>Back to home</button>
          </div>
        </div>
      </main>
    </>;
  }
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
            : offerSetup ? 'Connect AI to turn your résumé into a profile and draft applications. You can also start without AI.'
            : quickStart ? 'Add your résumé, choose a role and set your location to find jobs. You can finish the interview later.'
              : 'Start with your résumé. I’ll find matching jobs and prepare applications for you to review.'}</p>
          <div className="hero-actions">
              {offerSetup && <button className="primary-button" onClick={() => setSetup(true)}>Connect an AI provider <ArrowRight size={17}/></button>}
              {quickStart && <Link className={offerSetup ? 'queue-link' : 'primary-button'} href="/finder?setup=1">Set up your search <ArrowRight size={17}/></Link>}
              <Link className={quickStart || offerSetup ? 'queue-link' : 'primary-button'} href={ready ? '/finder?view=applications' : review ? '/interview#review' : '/interview'}>
                {ready ? 'Find jobs' : review ? 'Review profile' : resume ? 'Continue interview' : 'Start the interview'} <ArrowRight size={17}/>
              </Link>
              {progress.started && <Link className="queue-link" href="/apply">Review jobs</Link>}
          </div>
          <JobLink />
        </div>
      </main>
    </>
  );
}
