'use client';

import { useEffect, useState } from 'react';
import { useRouter } from 'next/navigation';
import { api } from '../../api';
import { searchPath } from '../../finder/search-path';
import { TrackedRecruiters, useRecruiterLookups } from '../../recruiters/contacts';
import { CommandBar } from '../../shell';
import { ApplicationPipeline } from '../pipeline';
import type { Deck, PipelineItem } from '../state';
import '../../finder/finder.css';
import '../../recruiters/contacts.css';
import '../style.css';
import './activity.css';

export default function ReviewActivity() {
  const router = useRouter();
  const { lookups, findRecruiter, recruiterControls, recruiterDialog, busy } = useRecruiterLookups();
  const [items, setItems] = useState<PipelineItem[]>();
  const [error, setError] = useState('');
  const [revision, reload] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    let timer: ReturnType<typeof setTimeout>;
    let interval = 750;
    async function load() {
      try {
        const deck = await api<Deck>('/apply-deck?all_searches=true', { signal });
        if (signal.aborted) return;
        const next = deck.pipeline ?? deck.cards;
        setItems(next);
        setError('');
        if (next.some(item => ['filling', 'preparing', 'captcha_pending', 'awaiting_verification'].includes(item.status) || item.draft_pending)) {
          timer = setTimeout(load, interval);
          interval = Math.min(4000, interval * 2);
        }
      } catch (cause) {
        if (!signal.aborted) setError(cause instanceof Error ? cause.message : 'Could not load review activity.');
      }
    }
    void load();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [revision]);

  return <>
    <CommandBar current="Review" />
    <main className="review-activity">
      <h1>Review activity</h1>
      {error ? <p role="alert">{error}{' '}
        <button onClick={() => reload(value => value + 1)}>Reload</button></p>
        : !items && <p role="status">Loading review activity…</p>}
      {items && <ApplicationPipeline items={items} recruiterControls={recruiterControls}
        review={(id, searchId) => router.push(searchPath('/apply?card=' + id, searchId))}
        retry={async id => {
          try {
            await api('/apply-deck/' + id + '/retry', { method: 'POST' });
            reload(value => value + 1);
          } catch (cause) {
            setError(cause instanceof Error ? cause.message : 'Retry failed.');
          }
        }} />}
      {recruiterDialog}
      <TrackedRecruiters lookups={lookups} findRecruiter={findRecruiter} busy={busy} />
    </main>
  </>;
}
