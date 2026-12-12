'use client';

import { useEffect, useState } from 'react';
import { api } from '../api';
import { CommandBar } from '../shell';
import { ApplicationPipeline } from '../apply/pipeline';
import type { Deck, PipelineItem } from '../apply/state';
import type { AppState } from '../types';
import { trackerRows, type TrackerRow, type TrackerStatus } from './activity';
import { ApplicationTimeline } from './timeline';
import { TrackerChart } from './chart';
import '../finder/finder.css';
import '../apply/style.css';
import './tracker.css';

const filters = ['All', 'Applied', 'Interview', 'Offer', 'Rejected', 'Withdrawn'] as const;
const formatDate = new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric' });

type TrackerState = AppState & { application_tracker?: { no_response?: number } };
type SyncResult = { updated: number; skipped: number; unmatched: string[]; truncated: boolean };
type Mark = (row: TrackerRow, outcome: string) => void;

function Outcome({ row, mark, busy }: { row: TrackerRow; mark: Mark; busy: boolean }) {
  const choices = row.status === 'Applied' ? ['Interview', 'Offer', 'Rejected', 'Withdrawn']
    : row.status === 'Interview' ? ['Offer', 'Rejected', 'Withdrawn']
    : row.label === 'Offer' ? ['Rejected', 'Withdrawn'] : [];
  const chip = `tracker-chip tracker-${row.status.toLowerCase()}`;
  return choices.length ? (
    <select className={chip} aria-label={`Status for ${row.company}, ${row.role}`}
      value="" disabled={busy} onChange={event => mark(row, event.target.value)}>
      <option value="" disabled>{row.label}</option>
      {choices.map(choice => <option key={choice} value={choice.toLowerCase()}>{choice}</option>)}
    </select>
  ) : <span className={chip}>{row.label}</span>;
}

function ApplicationList({ rows, mark, busy }: { rows: TrackerRow[]; mark: Mark; busy: boolean }) {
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
          <td className="tracker-status"><Outcome row={row} mark={mark} busy={busy} /></td>
          <td className="tracker-source">{row.sourceUrl
            ? <a href={row.sourceUrl} target="_blank" rel="noopener noreferrer" aria-label={`${row.source} evidence for ${row.company}`}>{row.source}</a>
            : row.source}</td>
        </tr>
      )}</tbody>
    </table>
  );
}

export default function TrackerPage() {
  const [history, setHistory] = useState<TrackerState>();
  const [phase, setPhase] = useState<'idle' | 'saving' | 'refreshing'>('idle');
  const saving = phase === 'saving';
  const busy = phase !== 'idle';
  const [notice, setNotice] = useState('');
  const [updateError, setUpdateError] = useState('');
  const [pipeline, setPipeline] = useState<PipelineItem[] | null>(null);
  const [pipelineError, setPipelineError] = useState('');
  const [filter, setFilter] = useState<TrackerStatus | 'All'>('All');
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);

  async function update(...[row, outcome]: [] | [TrackerRow, string]) {
    setPhase('saving');
    setUpdateError('');
    setNotice(row ? `Updating ${row.company}…` : 'Syncing Gmail…');
    try {
      if (row) {
        await api(`/applications/${encodeURIComponent(row.id)}/events`, {
          method: 'POST',
          body: JSON.stringify({ status: outcome, idempotency_key: crypto.randomUUID() }),
        });
        setNotice('');
      } else {
        const result = await api<SyncResult>('/applications/sync-gmail', { method: 'POST' });
        setNotice(`Gmail · ${result.updated} recorded · ${result.unmatched.length} unmatched · ${result.skipped} skipped`
          + (result.truncated ? ' · Only the latest results were checked.' : ''));
      }
    } catch (cause) {
      setNotice('');
      setUpdateError(cause instanceof Error ? cause.message : 'Could not update application activity.');
    } finally {
      setPhase('refreshing');
    }
  }

  useEffect(() => {
    if (saving) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      let processing = false;
      try {
        const state = await api<TrackerState>('/state', {signal: controller.signal});
        if (controller.signal.aborted) return;
        setError('');
        processing = !!state.applications?.some(a => a.status === 'filling' || a.status === 'preparing');
        setHistory({ applications: state.applications, application_tracker: state.application_tracker });
      } catch (cause) {
        if (controller.signal.aborted) return;
        setError(cause instanceof Error ? cause.message : 'Could not load application activity.');
      }
      setPhase('idle');
      try {
        const data = await api<Deck>('/apply-deck', {signal: controller.signal});
        if (controller.signal.aborted) return;
        const items = data.pipeline ?? data.cards;
        processing ||= items.some(item => item.status === 'filling' || item.status === 'preparing');
        setPipeline(items);
        setPipelineError('');
      } catch (cause) {
        if (controller.signal.aborted) return;
        setPipelineError(cause instanceof Error ? cause.message : 'Could not load the application pipeline.');
      }
      if (processing && !controller.signal.aborted) timer = setTimeout(load, 4000);
    }
    void load();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [attempt, saving]);

  const rows = history ? trackerRows(history.applications ?? []) : null;
  const summary = history?.application_tracker;
  const cost = history?.applications?.some(a => a.cost_usd != null) ? summary?.cost_usd : undefined;
  const visible = rows?.filter(row => filter === 'All' || row.status === filter) ?? [];
  return (
    <div className="tracker">
      <CommandBar current="Tracker" />
      <main className="tracker-main" id="main-content">
        <div className="tracker-heading">
          <div><p className="tracker-eyebrow">Tracker</p><h1>What’s moving.</h1></div>
          <div className="tracker-actions">
            <button type="button" className="tracker-chip" disabled={busy} onClick={() => void update()}>Sync Gmail</button>
            {rows && rows.length > 0 && <div role="group" aria-label="Filter applications" className="tracker-filters">
              {filters.map(option => <button type="button" key={option} aria-pressed={filter === option}
                className="tracker-chip" onClick={() => setFilter(option)}>
                {option === 'All' ? `All ${rows.length}` : option}
              </button>)}
            </div>}
          </div>
        </div>
        {notice && <p className="tracker-notice" role="status">{notice}</p>}
        {updateError && <p className="tracker-notice" role="alert">{updateError}</p>}
        {error ? <div className="tracker-message" role="alert">
          <p>{error}</p>
          <button type="button" className="tracker-chip" onClick={() => { setError(''); setPipelineError(''); setAttempt(value => value + 1); }}>Try again</button>
        </div> : rows === null ? <p role="status">Loading application activity…</p> :
          rows.length === 0 && pipeline?.length ? null : rows.length === 0 ? <section className="tracker-message"><h2>No applications yet.</h2>
            <p>Your first recorded submission will appear here.</p></section> : <>
            <TrackerChart rows={rows} noResponse={summary?.no_response ?? 0} />
            <p className="sr-only" role="status">{visible.length} {visible.length === 1 ? 'application' : 'applications'} shown.</p>
            {visible.length > 0 ? <ApplicationList rows={visible} mark={update} busy={busy} /> : <p className="tracker-no-results">No applications with this status.</p>}
          </>}
        <ApplicationTimeline days={summary?.daily ?? []}/>
        {pipelineError && <p role="alert">{pipelineError}</p>}
        {pipeline && <ApplicationPipeline items={pipeline} cost={cost}
          review={id => location.assign('/apply?card=' + id)}
          retry={async id => {
            try {
              await api('/apply-deck/' + id + '/retry', {method:'POST'});
              setAttempt(value => value + 1);
            } catch (cause) {
              setPipelineError(cause instanceof Error ? cause.message : 'Retry failed.');
            }
          }}/>}
      </main>
    </div>
  );
}
