'use client';

import { LoadState } from '../load-state';
import { useEffect, useState } from 'react';
import { api } from '../api';
import { CommandBar } from '../shell';
import dynamic from 'next/dynamic';
import type { Intake } from './intake-fields';
import './intake.css';

function loading({ error }: { error?: Error | null }) {
  return <LoadState subject="your profile" error={!!error} />;
}

const SettingsPage = dynamic(() => import('../settings/page'), { loading });
const Interview = dynamic(() => import('./questions').then(m => m.Interview), { loading });
const Review = dynamic(() => import('./review').then(m => m.Review), { loading });
const ApplicationControls = dynamic(() => import('./application-tools').then(m => m.ApplicationControls), { loading });
const JobQuestions = dynamic(() => import('./application-tools').then(m => m.JobQuestions), { loading });

function IntakePage({ review }: { review: boolean }) {
  const [data, setData] = useState<Intake>();
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    api<Intake>('/profile/intake', { signal: controller.signal }).then(next => {
      if (!location.hash && (next.confirmed || next.tap_step === 'review')) location.hash = 'review';
      setData(next);
    }).catch(reason => {
      if (!controller.signal.aborted) setError(reason.message);
    });
    return () => controller.abort();
  }, []);
  return <main className="intake" data-career-screen>
    {!data ? <LoadState subject="your profile" error={error} />
      : review ? <Review data={data} update={setData} />
      : <Interview data={data} update={setData} />}
  </main>;
}

export default function InterviewPage() {
  const [topic, setTopic] = useState<string>();
  useEffect(() => {
    const readTopic = () => {
      setTopic(location.hash.slice(1));
      window.scrollTo(0, 0);
    };
    readTopic();
    window.addEventListener('hashchange', readTopic);
    return () => window.removeEventListener('hashchange', readTopic);
  }, []);
  if (topic === undefined) return <><CommandBar current="Profile" /><main><LoadState subject="your profile" /></main></>;
  if (topic === 'provider') return <SettingsPage />;
  return <>
    <CommandBar current="Profile" />
    {topic === 'automation' ? <ApplicationControls />
      : topic === 'missing' || topic === 'individual' ? <JobQuestions key={topic} individual={topic === 'individual'} />
      : <IntakePage review={['review', 'target', 'contact', 'search', 'eligibility', 'remaining'].includes(topic)} />}
  </>;
}
