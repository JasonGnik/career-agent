'use client';

import { usePathname } from 'next/navigation';
import { createContext, useContext, useEffect, useState, type ReactNode } from 'react';

const screens = new Map([
  ['/interview', 'Interview'], ['/finder', 'Finder'], ['/apply', 'Review'], ['/tracker', 'Tracker'],
]);
const empty = Object.fromEntries(Array.from(screens.values(), label => [label, 0]));
type Counts = typeof empty;
const Usage = createContext<{
  counts: Counts | null;
  setCounts: (value: Counts | null) => void;
} | null>(null);

export function UsageProvider({ children }: { children: ReactNode }) {
  const [counts, setCounts] = useState<Counts | null>(null);
  const path = usePathname();
  const enabled = counts !== null;
  useEffect(() => {
    if (!enabled) return;
    const screen = screens.get(path);
    if (screen) setCounts(previous => previous === null ? null : { ...previous, [screen]: previous[screen] + 1 });
  }, [enabled, path]);
  return <Usage.Provider value={{ counts, setCounts }}>{children}</Usage.Provider>;
}

export function UsageSummary() {
  const { counts, setCounts } = useContext(Usage)!;
  const [notice, setNotice] = useState('');
  const summary = counts && Object.entries(counts).map(([label, count]) => label + ' ' + count).join('\n');
  return <section className="settings-panel" aria-label="Usage summary">
    <h2>Usage summary</h2>
    <p>Count visits to Interview, Finder, Review and Tracker in memory. Stop or reload to clear the counts. Nothing is sent. You choose whether to copy and share.</p>
    {summary && <pre>{summary}</pre>}
    <div className="settings-actions">
      {summary && <button type="button" onClick={async () => {
        try {
          await navigator.clipboard.writeText(summary);
          setNotice('Counts copied.');
        } catch {
          setNotice('Select the counts above and copy them manually.');
        }
      }}>Copy counts</button>}
      <button type="button" onClick={() => {
        setNotice('');
        setCounts(counts ? null : empty);
      }}>{counts ? 'Stop and clear' : 'Start counting'}</button>
    </div>
    {counts && notice && <p role="status">{notice}</p>}
  </section>;
}
