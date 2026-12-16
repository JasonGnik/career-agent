import { useEffect, useState, type FormEvent } from 'react';
import Link from 'next/link';
import { LetterImport } from '../letter-import';
import { api } from '../api';

type Row = {id: string; label: string; value: string; note?: string};
type Intake = {answers: Row[]; interview?: (Row & {group: string})[]; template: string};

function EditableAnswer({ row, multiline = false }: { row: Row; multiline?: boolean }) {
  const [value, setValue] = useState(row.value);
  const [saved, setSaved] = useState(row.value);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [note, setNote] = useState(row.note);
  const [failed, setFailed] = useState(false);
  const inputId = 'intake-' + row.id;
  async function save(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setMessage('');
    setFailed(false);
    try {
      const result = await api<{value: string}>('/apply-deck/intake', {
        method: 'POST', body: JSON.stringify({id: row.id, value}),
      });
      setValue(result.value);
      setSaved(result.value);
      if (row.id.startsWith('rule:')) setNote('');
      setMessage('Saved');
    } catch (error) {
      setFailed(true);
      setMessage(error instanceof Error ? error.message : 'Could not save.');
    } finally {
      setBusy(false);
    }
  }
  return <form className="apply-field intake-row" onSubmit={save}>
    <label htmlFor={inputId}>{row.label}</label>
    <div className="intake-controls">
      {multiline
        ? <textarea id={inputId} rows={9} value={value} disabled={busy} onChange={e => setValue(e.target.value)} />
        : row.id === 'confirm_policy_reading'
          ? <select id={inputId} value={value} disabled={busy} onChange={e => setValue(e.target.value)}>
              <option>Yes</option>
              <option>No</option>
            </select>
          : <input id={inputId} value={value} disabled={busy} onChange={e => setValue(e.target.value)} />}
      <button type="submit" className="finder-new" aria-label={'Save ' + row.label} hidden={value === saved} disabled={busy || value === saved}>Save</button>
    </div>
    {note && <small>{note}</small>}

    {message && (failed || saved === value) && <small role={failed ? 'alert' : 'status'}>{message}</small>}
  </form>;
}

export function ApplicationIntake() {
  const [data, setData] = useState<Intake|null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    api<Intake>('/apply-deck/intake', {signal: controller.signal}).then(setData).catch(cause => {
      if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : 'Could not load answers.');
    });
    return () => controller.abort();
  }, []);
  return <section className="apply-overview" aria-labelledby="application-answers">
    <h2 id="application-answers">Application answers</h2>
    <p>Policy preferences update pending cards. Answers you edited on a card take priority.</p>
    {error ? <p role="alert">{error}</p> : !data ? <p role="status">Loading application answers…</p> :
      <div className="answer-groups">
        {!!data.interview?.length && <details>
          <summary>Interview answers · {data.interview.length}</summary>
          <Link href="/interview#review">Edit interview answers</Link>
          {Object.entries(Object.groupBy(data.interview, row => row.group)).map(([group, rows]) =>
            <section key={group}><h3>{group}</h3>
              {group === 'Voluntary disclosures' && <p>These interview answers stay private. I’ll decline employer surveys where possible.</p>}
              <dl>{rows?.map(row => <div key={row.id}><dt>{row.label}</dt><dd>{row.value}</dd></div>)}</dl>
            </section>)}
        </details>}
        {Object.entries(Object.groupBy(data.answers, row => {
          if (/^(first_name|last_name|email|phone|location|street_address|postal_code|linkedin_url|website)/.test(row.id)) return 'Contact details';
          if (/^(rule:|bank:)/.test(row.id)) return 'Employer questions';
          return 'Pay and policies';
        })).map(([group, rows]) =>
          <details key={group} open={group === 'Contact details'}>
            <summary>{group}</summary>
            <div className="apply-fields">{rows?.map(row => <EditableAnswer key={row.id} row={row}/>)}</div>
          </details>)}
        <details open>
          <summary>Cover letter</summary>
          <LetterImport onSaved={template => setData({...data, template})}/>
          <div className="apply-fields">
            <EditableAnswer key={data.template} multiline row={{id: 'template', label: 'Cover letter template', value: data.template,
              note: 'Use {role}, {company}, {why_team} and {name} to insert details.'}}/>
          </div>
        </details>
      </div>}
  </section>;
}
