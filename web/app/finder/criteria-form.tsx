import { useState, type FormEvent } from 'react';
import { api } from '../api';
import type { FinderCriteria } from '../types';
import { lines, sources } from './progress';

const listFields = [
  ['target_roles', 'Target roles'], ['seed_titles', 'Seed titles'], ['locations', 'Locations'],
  ['must_have_keywords', 'Must-have keywords'], ['dealbreakers', 'Dealbreakers'],
] as const;

const numberFields = [
  ['target_count', 'Target jobs', 1], ['max_years_required', 'Maximum required years', 0],
  ['posted_within_days', 'Posted within days', 0], ['per_branch_search_budget', 'Searches per branch', 0],
  ['backlog_cap', 'Backlog cap', 1], ['recency_bonus', 'Recency bonus', 0],
  ['tavily_credit_usd', 'USD per Tavily credit', 0],
] as const;

export function CriteriaForm({ criteria, onSaved, onDirty }: {
  criteria: FinderCriteria; onSaved: (criteria: FinderCriteria) => void; onDirty: (dirty: boolean) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const next = { ...criteria, remote_ok: data.has('remote_ok'), enabled_routes: data.getAll('enabled_routes').map(String) };
    for (const [name] of listFields) next[name] = lines(data.get(name));
    for (const [name] of numberFields) {
      const raw = data.get(name);
      if ((name === 'posted_within_days' || name === 'max_years_required') && raw === '') next[name] = null;
      else next[name] = Number(raw);
    }
    if (!next.target_roles.length || !next.seed_titles.length || !next.enabled_routes.length) {
      setError('Enter a target role and seed title, and select at least one route.');
      return;
    }
    if (next.tavily_credit_usd <= 0) { setError('USD per Tavily credit must be greater than zero.'); return; }
    setBusy(true); setError(''); setMessage('');
    try {
      onSaved(await api<FinderCriteria>('/finder/criteria', { method: 'PUT', body: JSON.stringify(next) }));
      onDirty(false); setMessage('Criteria saved.');
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not save criteria.');
    } finally { setBusy(false); }
  }
  return <details className="finder-panel finder-criteria">
    <summary>Search criteria <span className="finder-muted finder-criteria-summary">
      {criteria.target_roles.join(', ')} · {criteria.target_count} jobs</span></summary>
    <form onSubmit={save} onChange={() => { onDirty(true); setMessage(''); setError(''); }}>
      <fieldset disabled={busy}>
        <legend className="sr-only">Search criteria</legend>
        <p className="finder-muted">Enter one title, location or keyword per line.</p>
        <div className="finder-fields">{listFields.map(([name, label]) =>
          <label key={name}>{label}<textarea name={name} rows={2} defaultValue={criteria[name].join('\n')}
            required={name === 'target_roles' || name === 'seed_titles'} /></label>)}</div>
        <label className="finder-check"><input type="checkbox" name="remote_ok" defaultChecked={criteria.remote_ok} />Include remote jobs</label>
        <div className="finder-fields finder-numbers">{numberFields.map(([name, label, min]) =>
          <label key={name}>{label}<input type="number" name={name} min={min}
            step={name === 'recency_bonus' || name === 'tavily_credit_usd' ? 'any' : '1'}
            required={name !== 'posted_within_days' && name !== 'max_years_required'}
            placeholder="No limit" defaultValue={criteria[name] ?? ''} /></label>)}</div>
        <fieldset className="finder-routes"><legend>Search routes</legend>{Object.entries(sources)
          .filter(([key]) => key !== 'mygreenhouse' || criteria.enabled_routes.includes(key)).map(([key, name]) =>
          <label key={key} className="finder-check"><input type="checkbox" name="enabled_routes" value={key}
            defaultChecked={criteria.enabled_routes.includes(key)} />{name}{key === 'mygreenhouse' && ' (disabled)'}</label>)}</fieldset>
        <button type="submit" className="finder-secondary">{busy ? 'Saving…' : 'Save criteria'}</button>
        {message && <span role="status" className="finder-notice">{message}</span>}
        {error && <p role="alert">{error}</p>}
      </fieldset>
    </form>
  </details>;
}
