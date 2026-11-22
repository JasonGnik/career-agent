import type { CSSProperties, ReactNode } from 'react';
import { ArrowDown, ArrowRight, Check, Circle, CirclePause, CircleStop, CircleX, GitFork, Inbox, ListFilter, ListOrdered, Radar } from 'lucide-react';
import type { FinderRun } from '../types';
import { displayState, sources, type Branch, type NodeState, type Progress } from './progress';

const stateIcons = { pending: Circle, active: Radar, waiting: CirclePause, done: Check, stopped: CircleStop, failed: CircleX };

function NodeStatus({ node }: { node: NodeState }) {
  const Icon = stateIcons[node.state];
  return <span className="flow-status"><Icon size={13} aria-hidden="true" />
    {node.state === 'waiting' ? 'Share met' : node.state}</span>;
}

function Stage({ name, icon, node, children }: { name: string; icon: ReactNode; node: NodeState; children: ReactNode }) {
  return <section className="flow-stage" data-state={node.state} aria-label={name}>
    <div className="flow-node-heading"><h3>{icon}{name}</h3><NodeStatus node={node} /></div>
    {children}
    {node.reason && <p className="flow-reason">{node.reason.replaceAll('_', ' ')}</p>}
  </section>;
}

// Coordinates are percentages of the equal-width lanes. SVG scales the paths with the grid.
function Junction({ lanes, merge = false }: { lanes: number; merge?: boolean }) {
  const centers = Array.from({ length: lanes }, (_, i) => 100 * (i + .5) / lanes);
  const trunk = merge ? 25 : 75;
  const from = merge ? 32 : 0;
  const to = 32 - from;
  const ends = [...centers, trunk];
  return <svg className="flow-junction" viewBox="0 0 100 32" preserveAspectRatio="none" aria-hidden="true">
    <path d={`M${trunk} ${from} V16 M${Math.min(...ends)} 16 H${Math.max(...ends)}`} />
    {centers.map(x => <path key={x} d={`M${x} 16 V${to}`} />)}
  </svg>;
}

function BranchNode({ branch, run }: { branch: Branch; run: FinderRun }) {
  const node = displayState(branch.node, run);
  const n = branch.counts;
  return <li><article className="flow-branch" data-state={node.state}
    aria-label={branch.title + ' · ' + (sources[branch.route] || branch.route)}>
    <div className="flow-node-heading"><h4>{branch.title}</h4><NodeStatus node={node} /></div>
    <dl>{[['Found', n.jobs_found], ['Dupes', n.dedupe_skips], ['Filtered', n.filter_rejects],
      ['Judged', n.judged], ['Saved', n.good_saved]].map(([label, count]) =>
      <div key={label}><dt>{label}</dt><dd>{count}</dd></div>)}</dl>
    {node.reason && <p className="flow-reason">{node.reason.replaceAll('_', ' ')}</p>}
  </article></li>;
}

export function RunGraph({ run, progress }: { run: FinderRun; progress: Progress }) {
  const routes = run.routes.filter(route => !progress.disabled[route]);
  const branches = Object.values(progress.branches);
  const rewrite = displayState(progress.rewrite, run);
  return <div className="flow-map" role="group" aria-label="Finder run graph">
    <div className="flow-pair">
      <Stage name="Criteria" node={{ state: 'done' }} icon={<ListFilter />}>
        <p>{run.target_roles?.join(', ')}{run.target_roles?.length ? ' · ' : ''}Target {run.target_count} jobs</p>
      </Stage>
      <span className="flow-pair-wire" aria-hidden="true"><ArrowRight /><ArrowDown /></span>
      <Stage name="Query rewrite" node={rewrite} icon={<GitFork />}>
        {progress.titles.length > 0 && <>
          <p className="flow-subtitle">{progress.fallback ? 'Seed titles used as fallback' : 'Generated titles'}</p>
          <ul className="finder-titles">{progress.titles.map(title => <li key={title}>{title}</li>)}</ul>
        </>}
      </Stage>
    </div>
    <Junction lanes={routes.length || 1} />
    <div className="flow-lanes" style={{ '--lane-count': routes.length || 1 } as CSSProperties}>
      {routes.map(route => {
        const nodes = branches.filter(b => b.route === route);
        return <section className="flow-lane" key={route} aria-label={(sources[route] || route) + ' branches'}>
          <header><h3>{sources[route] || route}</h3><span>{nodes.length} {nodes.length === 1 ? 'branch' : 'branches'}</span></header>
          {nodes.length ? <div className="flow-lane-scroll" tabIndex={0} aria-label={`Browse ${sources[route] || route} branches`}>
            <ol>{nodes.map(b => <BranchNode key={b.title} branch={b} run={run} />)}</ol>
          </div> : <p className="flow-no-branches">{rewrite.state === 'pending' || rewrite.state === 'active'
            ? 'Waiting for titles' : 'No branches created'}</p>}
        </section>;
      })}
      {!routes.length && <p className="flow-no-branches">No enabled search routes</p>}
    </div>
    <Junction lanes={routes.length || 1} merge />
    <div className="flow-pair">
      <Stage name="Rank" node={displayState(progress.rank, run)} icon={<ListOrdered />}>
        {progress.rankedCount !== null && <p><strong>{progress.rankedCount}</strong> jobs ranked</p>}
      </Stage>
      <span className="flow-pair-wire" aria-hidden="true"><ArrowRight /><ArrowDown /></span>
      <Stage name="Backlog" node={displayState(progress.backlog, run)} icon={<Inbox />}>
        <a href="#finder-backlog">View ranked jobs <ArrowDown size={13} aria-hidden="true" /></a>
      </Stage>
    </div>
  </div>;
}

export function ActivityTicker({ progress }: { progress: Progress }) {
  return <aside className="flow-activity" aria-label="Run activity">
    <h3>Activity</h3>
    {progress.activity.length ? <ol tabIndex={0} aria-label="Job decisions, newest first">{progress.activity.map(item =>
      <li key={item.id} data-kind={item.kind}>
        <span className="flow-activity-source">{sources[item.route] || item.route} / {item.variant}</span>
        <strong>{item.action}</strong> <span>{item.company} — {item.jobTitle}</span>
      </li>)}</ol> : <p>Job decisions appear here as openings are found.</p>}
  </aside>;
}
