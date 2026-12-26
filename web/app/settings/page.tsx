'use client';

import Link from 'next/link';
import { ArrowUpRight } from 'lucide-react';
import { useState } from 'react';
import { ReportProblem } from '../account';
import { api } from '../api';
import { LetterPolicy } from '../letter-policy';
import { Transfer } from '../transfer';
import { Gmail } from './gmail';
import { Monid } from './monid';
import { CommandBar } from '../shell';
import { ProviderForm, useSettings, type Settings } from './provider';
import './settings.css';

export default function SettingsPage() {
  const { settings, setSettings, error } = useSettings();
  const [savingSubmit, setSavingSubmit] = useState(false);
  const [submitError, setSubmitError] = useState('');

  async function setSubmission(enabled: boolean) {
    if (enabled && !window.confirm('Enable real applications on this computer? Pressing Apply will send your application to the employer.')) return;
    setSavingSubmit(true);
    setSubmitError('');
    try {
      setSettings(await api<Settings>('/settings/submission', { method: 'PUT', body: JSON.stringify({ enabled }) }));
    } catch (cause) {
      setSubmitError(cause instanceof Error ? cause.message : 'Could not change submission settings.');
    } finally {
      setSavingSubmit(false);
    }
  }

  return (
    <>
      <CommandBar current="Settings" />
      <main className="settings-page">
        <header>
          <h1>Settings</h1>
          <strong className="settings-submit" data-live={settings?.submit_enabled}>
            {settings && (settings.submit_enabled ? 'Live · Submission enabled' : 'Dry-run · Submission disabled')}
          </strong>
        </header>
        {error && <p role="alert">{error} <button onClick={() => location.reload()}>Try again</button></p>}
        {!settings && !error && <p role="status">Loading settings…</p>}
        {settings && <div className="settings-columns">
          <ProviderForm settings={settings} onSettings={setSettings} />
          <aside>
            <section className="settings-panel" id="submission" aria-label="Real applications">
              <h2>Real applications</h2>
              <p>{settings.submit_switch_available
                ? 'When enabled, Yes — Apply sends your application to the employer.'
                : 'Your environment controls real applications.'}</p>
              <div className="settings-actions">
                <button type="button" disabled={savingSubmit || !settings.submit_switch_available} onClick={() => void setSubmission(!settings.submit_enabled)}>
                  {settings.submit_enabled ? 'Turn off real applications' : 'Enable real applications'}
                </button>
              </div>
              {submitError && <p role="alert">{submitError}</p>}
              <Link href="/interview#target">Daily cap and cover letter in Profile <ArrowUpRight size={16} aria-hidden /></Link>
            </section>
            <section className="settings-panel" id="cover-letters" aria-label="Cover letters">
              <h2>Cover letters</h2>
              <LetterPolicy />
            </section>
            <Gmail settings={settings} />
            <Monid />
            <Transfer />
            <ReportProblem />
          </aside>
        </div>}
      </main>
    </>
  );
}
