import { useId, useState, type ReactNode } from 'react';
import { ChevronLeft, ChevronRight, Ellipsis, List } from 'lucide-react';
import type { Card } from './state';

export type Filter = 'All' | 'Ready' | 'Needs you';

export function ReviewBar({position, cards, counts, selected, filter, jump, children}: {
  position: number; cards: Card[]; counts: Record<Filter, number>; selected: Filter;
  filter: (name: Filter) => void; jump: (index: number) => void; children?: ReactNode;
}) {
  const [expanded, setExpanded] = useState(false);
  const menu = useId();
  const rail = useId();
  const total = cards.length;
  return <div className="review-controls">
    <div className="graphite-filter" role="group" aria-label="Filter review cards">
      {(Object.keys(counts) as Filter[]).map(name => <button key={name} aria-pressed={selected === name}
        aria-label={name + ' (' + counts[name] + ')'}
        className={name === 'Needs you' && counts[name] > 0 ? 'missing-facts' : undefined}
        onClick={() => filter(name)}>{name}</button>)}
    </div>
    <div className="graphite-queue">
      <button data-command="Show review queue" aria-label="Show review queue" aria-expanded={expanded} aria-controls={rail}
        onClick={() => setExpanded(!expanded)}><List size={17}/></button>
      <button data-command="Previous card" aria-label="Previous card" aria-keyshortcuts="ArrowLeft" disabled={total < 2}
        onClick={() => jump((position + total - 2) % total)}><ChevronLeft size={18}/></button>
      <span aria-live="polite">{position} of {total}</span>
      <button data-command="Next card" aria-label="Next card" aria-keyshortcuts="ArrowRight" disabled={total < 2}
        onClick={() => jump(position % total)}><ChevronRight size={18}/></button>
      {children && <>
        <button aria-label="Queue options" popoverTarget={menu}><Ellipsis size={18}/></button>
        <div className="queue-options" id={menu} popover="auto">{children}</div>
      </>}
    </div>
    {expanded && <div className="queue-list" id={rail} role="group" aria-label="Review queue">
      {cards.map(({finder_id, job, status}, i) => {
        const score = job.overall ?? job.score;
        return <button key={finder_id} aria-current={i + 1 === position || undefined} onClick={() => jump(i)}>
          <strong>{job.company}</strong><span>{job.title}</span>
          <span>{score != null && Math.round(score) + '% · '}{status === 'ready' ? 'Ready' : 'Needs you'}</span>
        </button>;
      })}
    </div>}
  </div>;
}
