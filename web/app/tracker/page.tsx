'use client';

import { useEffect, useState } from 'react';
import { api } from '../api';
import { TopBar } from '../shell';
import { ApplicationPipeline } from '../apply/pipeline';
import type { Deck, PipelineItem } from '../apply/state';
import type { AppState } from '../types';
import { trackerRows, type TrackerRow, type TrackerStatus } from './activity';
import { ApplicationTimeline, type Day } from './timeline';
import { TrackerChart } from './chart';
import '../finder/finder.css';
import '../apply/style.css';
import './tracker.css';

const filters = ['All', 'Applied', 'Interview', 'Offer', 'Rejected'] as const;
const formatDate = new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric' });

function ApplicationList({ rows }: { rows: TrackerRow[] }) {
  return (
    <table className="tracker-table" aria-label="Applications">
      <colgroup><col className="company-col" /><col /><col className="date-col" /><col className="status-col" /><col className="source-col" /></colgroup>
      <thead>
        <tr>{['Company', 'Role', 'Last update', 'Status', 'Source'].map(label =>
          <th key={label} scope="col"><span className="sr-only">{label}</span></th>)}</tr>
      </thead>
      <tbody>{rows.map(row =>
        <tr key={row.id}>
          <th scope="row">{row.company}</th>
          <td className="tracker-role">{row.role}</td>
          <td className="tracker-date">
            {row.date ? <time dateTime={row.date} title={row.date}>{formatDate.format(new Date(row.date))}</time> : '—'}
          </td>
          <td className="tracker-status"><span className={`tracker-chip tracker-${row.status.toLowerCase()}`}>{row.label}</span></td>
          <td className="tracker-source">{row.sourceUrl
            ? <a href={row.sourceUrl} target="_blank" rel="noopener noreferrer" aria-label={`${row.source} evidence for ${row.company}`}>{row.source}</a>
            : row.source}</td>
        </tr>
      )}</tbody>
    </table>
  );
}

export default function TrackerPage() {
  const [rows, setRows] = useState<TrackerRow[] | null>(null);
  const [days,setDays] = useState<Day[]>([]);
  const [pipeline, setPipeline] = useState<PipelineItem[]|null>(null);
  const [pipelineError, setPipelineError] = useState('');
  const [cost, setCost] = useState<number>();
  const [filter, setFilter] = useState<TrackerStatus | 'All'>('All');
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      let processing = false;
      try {
        const data = await api<Deck>('/apply-deck', {signal: controller.signal});
        if (controller.signal.aborted) return;
        const items = data.pipeline ?? data.cards;
        processing = items.some(item => item.status === 'filling' || item.status === 'preparing');
        setPipeline(items);
        setPipelineError('');
      } catch (cause) {
        if (controller.signal.aborted) return;
        setPipelineError(cause instanceof Error ? cause.message : 'Could not load the application pipeline.');
      }
      try {
        const state = await api<AppState>('/state', {signal: controller.signal});
        if (controller.signal.aborted) return;
        setError('');
        setRows(trackerRows(state.applications ?? []));
        setDays(state.application_tracker?.daily ?? []);
        if (state.applications?.some(a => a.cost_usd != null)) setCost(state.application_tracker?.cost_usd);
      } catch (cause) {
        if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : 'Could not load application activity.');
      }
      if (processing && !controller.signal.aborted) timer = setTimeout(load, 4000);
    }
    void load();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [attempt]);

  const visible = rows?.filter(row => filter === 'All' || row.status === filter) ?? [];
  return (
    <>
      <TopBar context="Application activity" />
      <main className="tracker-main" id="main-content">
        <div className="tracker-heading">
          <div><p className="tracker-eyebrow">Tracker</p><h1>What’s moving.</h1></div>
          {rows && rows.length > 0 && <div role="group" aria-label="Filter applications" className="tracker-filters">
            {filters.map(option => <button type="button" key={option} aria-pressed={filter === option}
              className={`tracker-chip tracker-${option.toLowerCase()}`} onClick={() => setFilter(option)}>
              {option === 'All' ? `All ${rows.length}` : option}
            </button>)}
          </div>}
        </div>
        <ApplicationTimeline days={days}/>
        {pipelineError && <p role="alert">{pipelineError}</p>}
        {pipeline && <ApplicationPipeline items={pipeline} cost={cost}/>}
        {error ? <div className="tracker-message" role="alert">
          <p>{error}</p>
          <button type="button" className="tracker-chip" onClick={() => { setError(''); setPipelineError(''); setAttempt(value => value + 1); }}>Try again</button>
        </div> : rows === null ? <p role="status">Loading application activity…</p> :
          rows.length === 0 && pipeline?.length ? null : rows.length === 0 ? <section className="tracker-message"><h2>No applications yet.</h2>
            <p>Your first recorded submission will appear here.</p></section> : <>
            <TrackerChart rows={rows} />
            <p className="sr-only" role="status">{visible.length} {visible.length === 1 ? 'application' : 'applications'} shown.</p>
            {visible.length > 0 ? <ApplicationList rows={visible} /> : <p className="tracker-no-results">No applications with this status.</p>}
          </>}
      </main>
    </>
  );
}
