'use client';

import { LoadState } from '../load-state';
import Link from 'next/link';
import { useEffect, useState } from 'react';
import { api } from '../api';
import { CommandBar } from '../shell';
import '../settings/settings.css';
import './preferences.css';

type Preferences = {
  signals: {
    id: number; company: string; title: string; feedback: 'yes' | 'no';
    note: string; features: string[]; recorded_at: string; enabled: boolean;
  }[];
};

const endpoint = '/finder/preferences';

export default function PreferencesPage() {
  const [data, setData] = useState<Preferences>();
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let active = true;
    api<Preferences>(endpoint).then(response => {
      if (active) setData(response);
    }).catch(err => { if (active) setError(err.message); });
    return () => { active = false; };
  }, []);

  async function update(path: string, body: object) {
    setBusy(true);
    setError('');
    try {
      setData(await api<Preferences>(endpoint + path, { method: 'PUT', body: JSON.stringify(body) }));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not update preferences.');
    } finally {
      setBusy(false);
    }
  }

  return <>
    <CommandBar current="Settings" />
    <main data-career-screen className="settings-page job-preferences">
      <Link href="/settings">Back to settings</Link>
      <h1>Job preferences</h1>
      {data && error && <p role="alert">{error}</p>}
      {!data && <LoadState subject="job preferences" error={error} />}
      {data && <>
        <section className="settings-panel">
          <h2>Ranking feedback</h2>
          <p>Yes raises similar jobs and No lowers them by up to eight points in total. Individual votes lose half their weight every 60 days. Stated role preferences last until turned off.</p>
          <p>“Too senior” lowers jobs at that level or higher. For an unknown level, it only affects matching titles.</p>
          <p>Turn off a vote to stop using it in ranking. A job you rejected stays rejected.</p>
          {!data.signals.length && <p>Your first Yes or No will appear here.</p>}
          {data.signals.map(signal => <article key={signal.id}>
            <div>
              <h3>{signal.title} · {signal.company}</h3>
              <p>{signal.feedback === 'yes' ? 'Yes' : 'No'} · {signal.recorded_at.slice(0, 10)} · {signal.features.join(', ')}</p>
              {signal.note && <p>{signal.note}</p>}
            </div>
            <label>
              <input data-career-choice={signal.id} type="checkbox" checked={signal.enabled} disabled={busy}
                aria-label={`Use feedback for ${signal.title} at ${signal.company}`}
                onChange={event => update('/signals/' + signal.id, { enabled: event.target.checked })} />
              {signal.enabled ? 'In use' : 'Off'}
            </label>
          </article>)}
        </section>
      </>}
    </main>
  </>;
}
