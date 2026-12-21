import type { ReactNode } from 'react';
import { CommandBar } from '../shell';

export type Filter = 'All' | 'Ready' | 'Needs you';

export function ReviewBar({position, total, counts, selected, filter, next, searchId, children}: {
  position: number; total: number; counts: Record<Filter, number>; selected: Filter;
  filter: (name: Filter) => void; next?: () => void; searchId?: string; children: ReactNode;
}) {
  return <CommandBar current="Review" searchId={searchId}>
    <div className="review-controls">
      <div className="graphite-queue" aria-live="polite">
        Review queue
        <span aria-hidden="true">{Array.from({length: Math.min(total, 16)}, (_, i) =>
          <i key={i} className={i === Math.floor((position - 1) * Math.min(total, 16) / total) ? 'now' : ''}/>)}</span>
        <span>{position} of {total}</span>
        {next && <button aria-label="Next card" title="Next card" onClick={next}>Next →</button>}
      </div>
      <div className="graphite-filter" role="group" aria-label="Filter review cards">
        {(Object.keys(counts) as Filter[]).map(name => <button key={name} aria-pressed={selected === name}
          className={name === 'Needs you' && counts[name] > 0 ? 'missing-facts' : undefined}
          onClick={() => filter(name)}>{name} ({counts[name]})</button>)}
      </div>
      {children}
    </div>
  </CommandBar>;
}
