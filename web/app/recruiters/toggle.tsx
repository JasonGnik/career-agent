'use client';

import Link from 'next/link';
import { useEffect, useId, useState } from 'react';
import { api } from '../api';
import './toggle.css';

export const preferencesPath = '/recruiters/preferences';

export type LookupPreferences = {
  enabled: boolean;
  connected: boolean;
  available: boolean;
  shared_background: boolean;
  verify_work_email: boolean;
  search_limit: number;
  searches_used: number;
};

export function saveOutreach(preferences: LookupPreferences) {
  const { enabled, shared_background, verify_work_email } = preferences;
  return api<LookupPreferences>(preferencesPath, {
    method: 'PUT', body: JSON.stringify({ enabled, shared_background, verify_work_email }),
  });
}

export function OutreachToggle() {
  const [prefs, setPrefs] = useState<LookupPreferences>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const hint = useId();
  useEffect(() => {
    const controller = new AbortController();
    api<LookupPreferences>(preferencesPath, {signal: controller.signal})
      .then(setPrefs)
      .catch(() => { if (!controller.signal.aborted) setError('Could not load outreach settings.'); });
    return () => controller.abort();
  }, []);

  if (!prefs?.available) return null;
  const { connected, enabled, search_limit, searches_used } = prefs;

  function refreshCount() {
    if (!connected) return;
    api<LookupPreferences>(preferencesPath).then(({searches_used}) => {
      setPrefs(current => current && {...current, searches_used});
    }).catch(() => setError('Could not update the search count.'));
  }

  async function toggle() {
    if (!prefs || !connected || busy) return;
    setBusy(true);
    setError('');
    try {
      setPrefs(await saveOutreach({...prefs, enabled: !enabled}));
    } catch {
      setError('Could not save outreach settings. Try again.');
    } finally {
      setBusy(false);
    }
  }

  return <div className="outreach-switch" onPointerEnter={refreshCount}>
    <button type="button" role="switch" aria-checked={enabled} aria-disabled={!connected || busy}
      aria-describedby={hint} onFocus={refreshCount} onClick={toggle}>Auto recruiter outreach</button>
    <div id={hint} className="outreach-tip">
      {error ? <p role="alert">{error}</p> : connected ? <>
        <p>Automatically look for a recruiter when you choose Yes. You can also use Find recruiter for one job. Nothing is sent.</p>
        <p>{searches_used} of {search_limit} free Monid searches used today. Resets at 00:00 UTC.</p>
      </> : <p>Connect Monid in <Link href="/settings#monid">Settings</Link> or set MONID_API_KEY to draft messages in Tracker.</p>}
    </div>
  </div>;
}
