'use client';

import { useEffect, useState } from 'react';
import { api } from '../api';
import { CommandBar } from '../shell';
import SettingsPage from '../settings/page';
import { ApplicationControls, JobQuestions } from './application-tools';
import type { Intake } from './intake-fields';
import { Interview } from './questions';
import { Review } from './review';
import './intake.css';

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
    {error ? <p role="alert">{error} <button onClick={() => location.reload()}>Try again</button></p>
      : !data ? <p role="status">Loading your profile…</p>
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
  if (topic === undefined) return <CommandBar current="Interview" />;
  if (topic === 'provider') return <SettingsPage />;
  return <>
    <CommandBar current="Interview" />
    {topic === 'automation' ? <ApplicationControls />
      : topic === 'missing' || topic === 'individual' ? <JobQuestions key={topic} individual={topic === 'individual'} />
      : <IntakePage review={['review', 'target', 'contact', 'search', 'eligibility', 'remaining'].includes(topic)} />}
  </>;
}
