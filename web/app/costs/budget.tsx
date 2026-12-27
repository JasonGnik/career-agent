'use client';

import { createContext, useContext, useEffect, useState, type ReactNode } from 'react';
import { PauseCircle, X } from 'lucide-react';
import Link from 'next/link';
import { api } from '../api';
import './budget.css';

type Budget = {
  today: string;
  cap_usd: number | null;
  settled_usd: number;
  held_usd: number;
  paused: boolean;
};

export function dollars(value: number) {
  return value.toLocaleString('en-US', {style: 'currency', currency: 'USD', maximumFractionDigits: 10});
}

const BudgetContext = createContext<{
  budget?: Budget;
  error: boolean;
  update: (next: Budget) => void;
} | null>(null);

export function BudgetProvider({children}: {children: ReactNode}) {
  const [budget, setBudget] = useState<Budget>();
  const [error, setError] = useState(false);
  const [dismissed, dismiss] = useState('');
  const [revision, refresh] = useState(0);

  function update(next: Budget) {
    setError(false);
    setBudget(next);
    if (!next.paused) dismiss('');
  }

  useEffect(() => {
    const controller = new AbortController();
    const {signal} = controller;
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      try {
        const result = await api<Budget>('/costs/budget', {signal});
        if (!signal.aborted) update(result);
      } catch {
        if (!signal.aborted) setError(true);
      }
      if (!signal.aborted) timer = setTimeout(load, 15_000);
    }
    void load();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [revision]);

  const alarm = budget?.paused ? `${budget.today}/${budget.cap_usd}` : '';
  return <BudgetContext.Provider value={{budget, error, update(next) {update(next); refresh(v => v + 1);}}}>
    {alarm && alarm !== dismissed && <div className="budget-banner" role="alert">
      <PauseCircle size={19} aria-hidden />
      <span>Daily cap reached. Model calls paused. <Link href="/costs#budget">Manage cap</Link></span>
      <button aria-label="Dismiss daily cap alert" onClick={() => dismiss(alarm)}><X size={18} /></button>
    </div>}
    {children}
  </BudgetContext.Provider>;
}

export function DailyCap({reportFailed}: {reportFailed: boolean}) {
  const {budget, error, update} = useContext(BudgetContext)!;
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState('');
  if (error) return reportFailed ? null : <p role="alert">Couldn’t check the daily cap. Retrying…</p>;
  if (!budget) return <p role="status">Checking the daily cap…</p>;
  const {settled_usd, held_usd, cap_usd, paused} = budget;

  async function save(cap: number | null) {
    setMessage('');
    setSaving(true);
    try {
      update(await api<Budget>('/costs/budget', {method: 'PUT', body: JSON.stringify({cap_usd: cap})}));
      setMessage(cap === null ? 'Cap removed.' : 'Cap saved.');
    } catch (cause) {
      setMessage(cause instanceof Error ? cause.message : 'Couldn’t save the daily cap.');
    } finally {
      setSaving(false);
    }
  }

  return <section className="cost-budget" aria-labelledby="budget-title" id="budget">
    <div>
      <h2 id="budget-title">Daily cap{paused && ' · Model calls paused'}</h2>
      <p>Today · {dollars(settled_usd)} settled{held_usd > 0 && ` + ${dollars(held_usd)} held`}
        {cap_usd === null ? ' · No cap' : ` of ${dollars(cap_usd)}`} · Resets at local midnight</p>
      {cap_usd !== null && <progress aria-label="Daily cap used including holds" max={cap_usd || 1}
        value={paused ? cap_usd || 1 : settled_usd + held_usd} />}
    </div>
    <form onSubmit={event => {
      event.preventDefault();
      void save(Number(new FormData(event.currentTarget).get('cap')));
    }}>
      <label>$ <input key={cap_usd} aria-label="Daily cap in USD" name="cap" type="number" min="0" step="any"
        required disabled={saving} placeholder="No cap" defaultValue={cap_usd ?? ''} onChange={() => setMessage('')} /></label>
      <button type="submit" disabled={saving}>Save cap</button>
      {cap_usd !== null && <button type="button" disabled={saving} onClick={() => void save(null)}>Remove</button>}
      {message && <p role="status">{message}</p>}
    </form>
  </section>;
}
