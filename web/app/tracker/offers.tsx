import { useState } from 'react';
import type { Application } from '../types';

export function counterDraft(job: Application['job'], input: string, currency: string, period: string) {
  const value = input.trim();
  if (!/^(?:\d{1,9}|\d{1,3}(?:,\d{3}){1,2})(?:\.\d{1,2})?$/.test(value)) return '';
  const amount = Number(value.replaceAll(',', ''));
  if (!amount) return '';
  const pay = currency + ' ' + amount.toLocaleString('en-US', {maximumFractionDigits: 2});
  const terms = period === 'annual' ? `an annual base salary of ${pay}` : `a base rate of ${pay} per hour`;
  return `Thank you for offering me the ${job.title} position at ${job.company}. Would you consider ${terms}? I’d be happy to discuss it.`;
}

function Counter({job}: {job: Application['job']}) {
  const [amount, setAmount] = useState('');
  const [currency, setCurrency] = useState('USD');
  const [period, setPeriod] = useState('annual');
  const [copy, setCopy] = useState('');
  const draft = counterDraft(job, amount, currency, period);
  return <details className="tracker-followup">
    <summary><strong>{job.company} · {job.title}</strong></summary>
    <p>{job.salary ? `Posted pay · ${job.salary}` : 'No pay listed in the saved posting.'}
      {job.url && <> · <a href={job.url} target="_blank" rel="noopener noreferrer">View posting</a></>}</p>
    <div className="offer-terms" onChange={() => setCopy('')}>
      <label>Your counter<input inputMode="decimal" value={amount} placeholder="Base pay" onChange={e => setAmount(e.target.value)} /></label>
      <label>Currency<select value={currency} onChange={e => setCurrency(e.target.value)}>
        {['USD', 'CAD', 'EUR', 'GBP', 'AUD', 'INR'].map(code => <option key={code}>{code}</option>)}
      </select></label>
      <label>Pay period<select value={period} onChange={e => setPeriod(e.target.value)}>
        <option value="annual">Per year</option><option value="hourly">Per hour</option>
      </select></label>
    </div>
    {amount && !draft && <p role="alert">Enter a positive amount with up to two decimal places.</p>}
    {draft && <div className="tracker-followup-draft">
      <textarea aria-label="Counter draft" rows={3} value={draft} readOnly />
      <button type="button" onClick={async () => {
        try { await navigator.clipboard.writeText(draft); setCopy('Copied'); }
        catch { setCopy('Select the text to copy it manually.'); }
      }}>{copy === 'Copied' ? copy : 'Copy counter'}</button>
      {copy && copy !== 'Copied' && <p role="alert">{copy}</p>}
    </div>}
  </details>;
}

export function OfferReview({applications}: {applications: Application[]}) {
  const offers = applications.filter(item => item.status === 'offer');
  if (!offers.length) return null;
  return <section className="tracker-followups" aria-label="Review offers">
    <h2>Review offers</h2>
    <p>Check the posting and enter the base pay you want. Copy the draft and send it yourself.</p>
    {offers.map(item => <Counter key={item.id} job={item.job} />)}
  </section>;
}
