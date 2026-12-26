import { useEffect, useState } from 'react';
import Link from 'next/link';
import { ArrowRight } from 'lucide-react';
import { api } from './api';
import { reviewStack, type Deck } from './apply/state';
import { LoadState } from './load-state';

type History = { followups?: {due:boolean}[]; application_tracker: { current: Record<string, number>; no_response: number } };

export function Today() {
  const [stats, setStats] = useState<{deck: Deck; history: History}>();
  const [error, setError] = useState(false);
  const [attempt, retry] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const options = {signal: controller.signal};
    Promise.all([api<Deck>('/apply-deck', options), api<History>('/applications/history', options)])
      .then(([deck, history]) => setStats({deck, history}))
      .catch(() => { if (!controller.signal.aborted) setError(true); });
    return () => controller.abort();
  }, [attempt]);
  if (!stats) return <section className="today"><h1>Today</h1><LoadState subject="today’s activity" error={error}
    retry={() => {setError(false); retry(attempt + 1);}}/></section>;
  const {deck, history} = stats;
  const queue = reviewStack(deck.cards);
  const waiting = queue.filter(card => card.status !== 'ready').length;
  const due = history.followups?.filter(item => item.due).length;
  const {current, no_response} = history.application_tracker;
  return <section className="today">
    <h1>Today</h1>
    <Link href="/apply" className="today-row">
      <strong>{queue.length}</strong><span>{queue.length === 1 ? 'Job' : 'Jobs'} to review<small>{waiting ? waiting + (waiting === 1 ? ' needs your input' : ' need your input') :
        queue.length ? 'Ready to review' : 'You’re caught up'}</small></span><ArrowRight/>
    </Link>
    {deck.weekly && <Link href="/finder?view=applications" className="today-row">
      <strong>{deck.weekly.found}</strong><span>Matches this week<small>{deck.weekly.picked} picked for review</small></span><ArrowRight/>
    </Link>}
    <Link href="/tracker" className="today-row">
      <strong>{current.interview ?? 0}</strong><span>{current.interview === 1 ? 'Interview' : 'Interviews'}<small>{current.offer ?? 0} {current.offer === 1 ? "offer" : "offers"} · {no_response} unanswered{due !== undefined && ` · ${due} follow-up${due === 1 ? "" : "s"} due`}</small></span><ArrowRight/>
    </Link>
  </section>;
}
