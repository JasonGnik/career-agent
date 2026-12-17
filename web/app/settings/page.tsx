'use client';

import Link from 'next/link';
import { ArrowUpRight } from 'lucide-react';
import { useState } from 'react';
import { api } from '../api';
import { Transfer } from '../transfer';
import { LetterSettings } from './letter';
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
    if (enabled && !window.confirm('Enable real applications on this Mac? Pressing Apply will send your application to the employer.')) return;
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
        <nav className="settings-links" aria-label="Settings sections">
          <a href="#models">Models &amp; spending</a>
          <a href="#letters">Cover letter</a>
          <a href="#gmail">Gmail</a>
          {settings?.submit_switch_available && <a href="#submission">Real applications</a>}
          <a href="#monid">Monid</a>
        </nav>
        <nav className="settings-related" aria-label="Related settings">
          <Link href="/interview#review">Profile answers <ArrowUpRight size={16} aria-hidden /></Link>
          <Link href="/preferences">Job preferences and feedback <ArrowUpRight size={16} aria-hidden /></Link>
          <Link href="/interview#automation">Daily apply cap and automation <ArrowUpRight size={16} aria-hidden /></Link>
        </nav>
        {error && <p role="alert">{error} <button onClick={() => location.reload()}>Try again</button></p>}
        {!settings && !error && <p role="status">Loading settings…</p>}
        {settings && <div className="settings-columns">
          <ProviderForm settings={settings} onSettings={setSettings} />
          <aside>
            {settings.submit_switch_available && <section className="settings-panel" id="submission" aria-label="Real applications">
              <h2>Real applications</h2>
              <p>Each application goes to the employer when you press Apply on its review card.</p>
              <div className="settings-actions">
                <button type="button" disabled={savingSubmit} onClick={() => void setSubmission(!settings.submit_enabled)}>
                  {settings.submit_enabled ? 'Turn off real applications' : 'Enable real applications'}
                </button>
              </div>
              {submitError && <p role="alert">{submitError}</p>}
            </section>}
            <LetterSettings />
            <Transfer />
            <Gmail settings={settings} />
            <Monid />
          </aside>
        </div>}
      </main>
    </>
  );
}
