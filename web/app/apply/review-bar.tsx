import { CommandBar } from '../shell';

export type Filter = 'All' | 'Ready' | 'Missing facts';

export function ReviewBar({position, total, counts, selected, filter, next, tools, searchId}: {
  position: number; total: number; counts: Record<Filter, number>; selected: Filter;
  filter: (name: Filter) => void; next?: () => void; tools: () => void; searchId?: string;
}) {
  return <CommandBar current="Review" searchId={searchId}>
    <div className="review-controls">
      <div className="graphite-queue" aria-live="polite">
        Queue
        <span aria-hidden="true">{Array.from({length: Math.min(total, 16)}, (_, i) =>
          <i key={i} className={i === Math.floor((position - 1) * Math.min(total, 16) / total) ? 'now' : ''}/>)}</span>
        <span>{position} of {total}</span>
        {next && <button aria-label="Next card" title="Next card" onClick={next}>Next →</button>}
      </div>
      <div className="graphite-filter" role="group" aria-label="Filter review cards">
        {(Object.keys(counts) as Filter[]).map(name => <button key={name} aria-pressed={selected === name}
          onClick={() => filter(name)}>{name} ({counts[name]})</button>)}
      </div>
      <button className="review-tools" aria-label="Review tools" title="Review tools" onClick={tools}>Review tools</button>
    </div>
  </CommandBar>;
}
