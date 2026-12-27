'use client';

import dynamic from 'next/dynamic';
import Link from 'next/link';
import { useEffect, useMemo, useState } from 'react';
import { api } from '../api';
import { useListPage } from '../list-page';
import { AddApplication } from './import';
import { CommandBar } from '../shell';
import type { AppState } from '../types';
import { trackerRows, type TrackerRow } from './activity';
import { ReceiptList, ReceiptPanel, type Summary } from './receipts';
import { OfferReview } from './offers';
import { ApplicationFollowups, type Followup } from './followups';
import { TrackedRecruiters, useRecruiterLookups, type RecruiterControls } from '../recruiters/contacts';
import '../recruiters/contacts.css';
import './tracker.css';

const filters = ['All', 'Applied', 'Interview', 'Offer', 'Rejected', 'Withdrawn', 'No reply'] as const;
const month = new Intl.DateTimeFormat('en-US', { month: 'long', year: 'numeric' });
const stage = (row: TrackerRow) => row.label === 'No reply' ? row.label : row.status;
const group = (row: TrackerRow) => row.date ? month.format(new Date(row.date)) : 'Undated';
const TrackerChart = dynamic(() => import('./chart').then(m => m.TrackerChart));
const formatDate = new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric' });

type TrackerState = AppState & { followups?: Followup[]; receipts?: Summary[]; application_tracker?: { no_response?: number; no_response_ids?: string[] }; gmail_connected?: boolean };
type SyncResult = { connected?: number; updated: number; skipped: number; unmatched: string[]; truncated: boolean };
type Mark = (row: TrackerRow, outcome: string) => void;

function Outcome({ row, mark, busy }: { row: TrackerRow; mark: Mark; busy: boolean }) {
  const choices = row.status === 'Applied' ? ['Interview', 'Offer', 'Rejected', 'Withdrawn']
    : row.status === 'Interview' ? ['Offer', 'Rejected', 'Withdrawn']
    : row.label === 'Offer' ? ['Accepted', 'Rejected', 'Withdrawn'] : [];
  const chip = `tracker-chip tracker-${stage(row).toLowerCase().replace(' ', '-')}`;
  return choices.length ? (
    <select className={chip} aria-label={`Status for ${row.company}, ${row.role}`}
      value="" disabled={busy} onChange={event => mark(row, event.target.value)}>
      <option value="" disabled>{row.label}</option>
      {choices.map(choice => <option key={choice} value={choice.toLowerCase()}>{choice}</option>)}
    </select>
  ) : <span className={chip}>{row.label}</span>;
}

function ApplicationList({ rows, grouped, mark, busy, recruiterControls, receipts, open }: {
  grouped: boolean; receipts: Summary[]; open: (item: Summary) => void;
  rows: TrackerRow[]; mark: Mark; busy: boolean; recruiterControls: RecruiterControls;
}) {
  return (
    <table className="tracker-table" aria-label="Applications">
      <colgroup><col className="company-col" /><col /><col className="date-col" /><col className="status-col" /><col className="source-col" /><col className="recruiter-col" /></colgroup>
      <thead>
        <tr>{['Company', 'Role', 'Last update', 'Status', 'Source', 'Recruiter'].map(label =>
          <th key={label} scope="col">{label}</th>)}</tr>
      </thead>
      {Object.entries(grouped ? Object.groupBy(rows, group) : { all: rows }).map(([name, items]) =>
        <tbody key={name}>
          {grouped && <tr className="tracker-month"><th scope="rowgroup" colSpan={6}>{name}</th></tr>}
          {items!.map(row => {
            const receipt = receipts.find(item => item.application_id === row.id);
            return <tr key={row.id} className={receipt ? 'has-receipt' : undefined}
              onClick={event => {
                if (receipt && !(event.target as Element).closest('button,select,a')) open(receipt);
              }}>
              <th scope="row">{receipt ? <button aria-haspopup="dialog" onClick={() => open(receipt)}>
                {row.company}<small>{receipt.flag_count ? 'Flagged' : 'View receipt'}</small>
              </button> : row.company}</th>
              <td className="tracker-role">{row.role}</td>
              <td className="tracker-date">
                {row.date ? <time dateTime={row.date} title={row.date}>{formatDate.format(new Date(row.date))}</time> : '—'}
              </td>
              <td className="tracker-status"><Outcome row={row} mark={mark} busy={busy} /></td>
              <td className="tracker-source">{row.sourceUrl
                ? <a href={row.sourceUrl} target="_blank" rel="noopener noreferrer" aria-label={`${row.source} evidence for ${row.company}`}>{row.source}</a>
                : row.source}</td>
              <td className="tracker-recruiter">
                {(row.status === 'Applied' || row.status === 'Interview') && recruiterControls({id: row.id, job: {company: row.company, title: row.role}}, false)}
              </td>
            </tr>;
          })}
        </tbody>)}
    </table>
  );
}

export default function TrackerPage() {
  const [history, setHistory] = useState<TrackerState>();
  const { lookups, refreshLookups, findRecruiter, recruiterControls, recruiterDialog, busy: finding } = useRecruiterLookups(history?.gmail_connected);
  const [selected, select] = useState<Summary>();
  const receipts = history?.receipts ?? [];
  const [phase, setPhase] = useState<'idle' | 'saving' | 'refreshing'>('idle');
  const saving = phase === 'saving';
  const busy = phase !== 'idle';
  const [notice, setNotice] = useState('');
  const [updateError, setUpdateError] = useState('');
  const [filter, setFilter] = useState<typeof filters[number]>('All');
  const [query, setQuery] = useState('');
  const [sort, setSort] = useState('recent');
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
        setNotice(`${row.company} · ${outcome} recorded`);
      } else {
        const result = await api<SyncResult>('/applications/sync-gmail', { method: 'POST' });
        refreshLookups();
        setNotice(`Gmail · ${result.updated} recorded · ${result.unmatched.length} unmatched · ${result.skipped} skipped`
          + (result.connected ? ` · ${result.connected} new ${result.connected === 1 ? 'connection' : 'connections'}` : '')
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
    const { signal } = controller;
    let interval = 750;
    async function load() {
      try {
        const state = await api<TrackerState>('/applications/history', {signal});
        if (signal.aborted) return;
        setError('');
        setHistory(state);
        const active = state.applications?.some(a => a.status === 'filling' || a.status === 'preparing');
        if (active || state.gmail_connected) {
          timer = setTimeout(load, active ? interval : 15_000);
          interval = Math.min(4000, interval * 2);
        }
      } catch (cause) {
        if (!signal.aborted) setError(cause instanceof Error ? cause.message : 'Could not load application activity.');
      } finally {
        if (!signal.aborted) setPhase('idle');
      }
    }
    void load();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [attempt, saving]);

  const rows = useMemo(() => history ? trackerRows(history.applications ?? [], history.application_tracker?.no_response_ids) : null, [history]);
  const search = query.trim().toLocaleLowerCase();
  const visible = rows?.filter(row =>
    (filter === 'All' || stage(row) === filter)
    && (row.company + ' ' + row.role).toLocaleLowerCase().includes(search)) ?? [];
  if (sort === 'oldest') visible.reverse();
  if (sort === 'company') visible.sort((a, b) => a.company.localeCompare(b.company));
  const {page, pager, reset} = useListPage(visible);
  function clearFilters() {
    reset();
    setFilter('All');
    setQuery('');
  }
  return (
    <div className="tracker">
      {recruiterDialog}
      {selected && <ReceiptPanel item={selected} close={() => select(undefined)} refresh={() => setAttempt(v => v + 1)} />}
      <CommandBar current="Tracker" />
      <main className="tracker-main" id="main-content">
        <div className="tracker-heading">
          <h1>Tracker</h1>
          {history?.gmail_connected && (!!rows?.length || lookups.some(row => row.contacts.length)) &&
            <button className="tracker-chip" disabled={busy} onClick={() => void update()}>Sync Gmail</button>}
          {filter === 'All' && !!receipts.length && <a className="tracker-chip" href="#receipts">Receipts {receipts.length} ↓</a>}
          <AddApplication added={count => {
            setNotice(count ? `${count} ${count === 1 ? 'application' : 'applications'} added.` : 'Already in Tracker. No new applications added.');
            setAttempt(value => value + 1);
            clearFilters();
          }} />
        </div>
        {notice && <p className="tracker-notice" role="status">{notice}</p>}
        {updateError && <p className="tracker-notice" role="alert">{updateError}</p>}
        {!error && history && filter === 'Offer' && <OfferReview applications={history.applications} />}
        {!error && !!history?.followups?.length &&
          <ApplicationFollowups items={history.followups} refresh={() => setAttempt(value => value + 1)} />}
        {error ? <div className="tracker-message" role="alert">
          <p>{error}</p>
          <button type="button" className="tracker-chip" onClick={() => { setError(''); setAttempt(value => value + 1); }}>Try again</button>
        </div> : rows === null ? <p role="status">Loading application activity…</p> :
          rows.length === 0 && !receipts.length ? <section className="tracker-message"><h2>No applications yet.</h2>
            <p>Your first recorded submission will appear here.</p>
            <Link className="primary-button" href="/finder?view=applications">Find jobs</Link></section> : <>
            {!!rows.length && <>
              {rows.length >= 10 && <TrackerChart rows={rows} noResponse={history?.application_tracker?.no_response ?? 0} />}
              <div className="tracker-toolbar">
                <div role="group" aria-label="Filter applications" className="tracker-filters">
                  {filters.map(option => {
                    const count = rows.filter(row => stage(row) === option).length;
                    if ((option === 'No reply' || option === 'Withdrawn') && !count && filter !== option) return null;
                    return <button type="button" key={option} aria-pressed={filter === option}
                      className="tracker-chip" onClick={() => {setFilter(option); reset();}}>
                      {option === 'All' ? `All ${rows.length}` : option}
                      {option !== 'All' && <span aria-hidden>{count}</span>}
                    </button>;
                  })}
                </div>
                <input type="search" aria-label="Search applications" placeholder="Search company or role"
                  value={query} onChange={e => {setQuery(e.target.value); reset();}} />
                <select aria-label="Sort applications" value={sort} onChange={e => {setSort(e.target.value); reset();}}>
                  <option value="recent">Newest first</option>
                  <option value="oldest">Oldest first</option>
                  <option value="company">Company A–Z</option>
                  <option value="month" aria-label="Group by month">Group by month</option>
                </select>
                {pager}
              </div>
              <p className="sr-only" role="status">{visible.length} {visible.length === 1 ? 'application' : 'applications'} shown.</p>
              {visible.length > 0 ? <ApplicationList receipts={receipts} open={select} rows={page} grouped={sort === 'month'}
                mark={update} busy={busy || finding} recruiterControls={recruiterControls} /> : <p className="tracker-no-results">No matching applications.{' '}
              <button className="tracker-chip" onClick={clearFilters}>Clear filters</button></p>}
            </>}
            {filter === 'All' && !!receipts.length && <ReceiptList items={receipts} open={select} />}
          </>}
        <TrackedRecruiters lookups={lookups} findRecruiter={findRecruiter} busy={finding} />
      </main>
    </div>
  );
}
