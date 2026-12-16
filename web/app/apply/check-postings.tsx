import { useState } from 'react';
import { api } from '../api';
import { searchPath } from '../finder/search-path';

export function CheckPostings({refresh, canRefresh, searching, searchId}: {
  refresh: () => Promise<void>; canRefresh?: () => boolean; searching?: boolean; searchId?: string;
}) {
  const [checking, setChecking] = useState(false);
  const [report, setReport] = useState('');
  async function checkQueue() {
    if (canRefresh && !canRefresh()) return;
    setChecking(true);
    try {
      const {counts} = await api<{counts:Record<string,number>}>(searchPath('/apply-deck/freshness', searchId), {method:'POST'});
      const labels: Record<string,string> = {
        needs_you: 'need answers', availability_only: 'checked for availability only',
        changed: 'with other form changes', unavailable: 'could not be checked',
      };
      setReport(Object.entries(counts).map(([key,n]) => n + ' ' + (labels[key] ?? key)).join(' · ') || 'No open postings to check.');
      await refresh();
    } catch {
      setReport('Could not check postings. Try again.');
    } finally {
      setChecking(false);
    }
  }
  return <>
    <button disabled={checking || searching} onClick={checkQueue}>Check open postings</button>
    <span role="status">{checking ? 'Checking public job boards…' : report}</span>
  </>;
}
