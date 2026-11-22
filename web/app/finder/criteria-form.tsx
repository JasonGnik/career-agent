import type { FormEvent } from 'react';
import type { FinderCriteria, FinderStatus } from '../types';
import { lines } from './progress';

const lists = [['target_roles', 'Target roles'], ['seed_titles', 'Seed titles'], ['locations', 'Locations'],
  ['must_have_keywords', 'Must-haves'], ['dealbreakers', 'Dealbreakers'], ['remote_regions', 'Remote hiring regions']] as const;

const listRows = (count: number) => Math.max(2, Math.min(6, count));

export function CriteriaForm({ criteria, status, busy, onFind, error }: {
  criteria: FinderCriteria; status: FinderStatus; busy: boolean; onFind: (criteria: FinderCriteria) => void; error: string;
}) {
  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const data = new FormData(e.currentTarget);
    const next = { ...criteria, remote_ok: data.has('remote_ok'), target_count: Number(data.get('target_count')) };
    for (const [key] of lists) next[key] = lines(data.get(key));
    for (const key of ['max_years_required', 'posted_within_days'] as const)
      next[key] = data.get(key) === '' ? null : Number(data.get(key));
    onFind(next);
  }
  function field([name, label]: typeof lists[number]) {
    return <label key={name}>{label}<textarea name={name} rows={listRows(criteria[name].length)}
      onInput={({currentTarget}) => { currentTarget.rows = listRows(currentTarget.value.split('\n').length); }}
      defaultValue={criteria[name].join('\n')}
      required={name === 'target_roles' || name === 'seed_titles'} /></label>;
  }
  return <form className="rv-card finder-form" onSubmit={submit}>
    <p className="rv-kicker">Finder</p><h1>Search criteria</h1>
    <p className="finder-muted finder-hint">Enter one role, location, or keyword per line.</p>
    <fieldset disabled={busy} className="finder-fields">
      {field(lists[0])}{field(lists[1])}
      {field(lists[2])}
      <div className="finder-remote-fields">{field(lists[5])}
        <label className="finder-remote"><input type="checkbox" name="remote_ok" defaultChecked={criteria.remote_ok} /> Include remote jobs</label>
      </div>
      {field(lists[3])}{field(lists[4])}
      <div className="finder-numbers">{([['max_years_required','Max years required'], ['target_count','Target jobs'],
        ['posted_within_days','Posted within days']] as const).map(([key,label]) =>
        <label key={key}>{label}<input name={key} type="number" min={key === 'target_count' ? 1 : 0}
          defaultValue={criteria[key] ?? ''} placeholder="Any" required={key === 'target_count'} /></label>)}</div>
    </fieldset>
    {(!status.live_enabled || status.message || error) && <p role="alert" className="rv-message">
      {error || (!status.live_enabled ? 'Live runs are off. Set CAREER_ALLOW_LIVE=1 in backend/.env and restart.' : status.message)}</p>}
    <div className="rv-actions finder-submit"><button className="rv-approve" type="submit" disabled={busy || !status.ready}>Find jobs</button></div>
    <p className="finder-muted finder-cap">Spend cap ${status.run_cap_usd} per run</p>
  </form>;
}
