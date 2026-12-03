import Link from 'next/link';
import { reviewable, type Deck } from './state';

export function ReviewBar({data, currentId, confirmedId, live}: {
  data: Deck | null; currentId?: number; confirmedId?: number; live: boolean
}) {
  const applications = (data?.cards ?? []).flatMap(card => {
    const decided = !reviewable(card) && (!!card.accepted_at ||
      ['filling', 'submitted', 'dry_run_filled', 'rejected_by_user'].includes(card.status));
    return decided || reviewable(card) ? [{id: card.finder_id, decided}] : [];
  });
  const completed = applications.filter(item => item.decided).length;
  // Keep individual segments legible in a long deck, with the current card in view.
  const active = applications.findIndex(item => item.id === currentId);
  const start = Math.max(0, Math.min(active - 5, applications.length - 12));
  return <header className="graphite-bar">
    <Link href="/" className="graphite-brand" aria-label="Career Agent home"><i aria-hidden="true"/>Career Agent</Link>
    <span className="g-label graphite-context">Review</span>
    {data && <span className="graphite-mode">{live ? 'Live submission enabled' : 'DRY RUN — submit disabled'}</span>}
    <div className="graphite-progress" role="meter" aria-label="Application review progress" aria-valuemin={0}
      aria-valuemax={applications.length || 1} aria-valuenow={completed}
      aria-valuetext={completed + ' of ' + applications.length + ' applications reviewed'}>
      <span className="g-label">Progress</span><span>{completed} / {applications.length}</span>
      <div className="graphite-segments" aria-hidden="true">{applications.slice(start, start + 12).map(item =>
        <i key={item.id} data-done={item.decided || undefined} data-fill={item.id === confirmedId || undefined}/>)}</div>
    </div>
  </header>;
}
