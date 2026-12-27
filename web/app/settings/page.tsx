'use client';

import Link from 'next/link';
import { ArrowUpRight } from 'lucide-react';
import { useEffect, useState } from 'react';
import { LoadState } from '../load-state';
import { ReportProblem } from '../account';
import { api } from '../api';
import { LetterPolicy } from '../letter-policy';
import { Transfer } from '../transfer';
import { Gmail } from './gmail';
import { UsageSummary } from '../usage';
import { Monid } from './monid';
import { CommandBar } from '../shell';
import { hasProvider, providers, ProviderForm, useSettings, type Settings } from './provider';
import './settings.css';

const sections = ['Applying', 'Connections', 'Advanced'] as const;

export default function SettingsPage() {
  const [section, select] = useState<typeof sections[number]>('Applying');
  useEffect(() => {
    function read() {
      const hash = location.hash;
      select(['#gmail', '#monid', '#connections'].includes(hash) ? 'Connections'
        : ['#models', '#provider', '#advanced'].includes(hash) ? 'Advanced' : 'Applying');
    }
    read();
    window.addEventListener('hashchange', read);
    return () => window.removeEventListener('hashchange', read);
  }, []);
  const { settings, setSettings, error } = useSettings();
  const [savingSubmit, setSavingSubmit] = useState(false);
  const [submitError, setSubmitError] = useState('');

  async function setSubmission(enabled: boolean) {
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
            {settings && (settings.submit_enabled ? 'Live applications' : 'Practice mode')}
          </strong>
        </header>
        {!settings ? <LoadState subject="settings" error={error} /> : <>
          <nav className="settings-nav" aria-label="Settings sections">
            {sections.map(name => <a key={name} href={'/settings#' + name.toLowerCase()}
              aria-current={name === section ? 'page' : undefined}>{name}</a>)}
          </nav>
          <div className="settings-columns" hidden={section !== 'Applying'}>
            <section className="settings-panel" id="submission" aria-label="Real applications">
              <h2>Real applications</h2>
              <p>{settings.submit_enabled
                ? 'Choosing Apply in Review sends your application to the employer.'
                : 'Practice fills the form without sending it.'}</p>
              {!settings.submit_switch_available ? <p>This setting is managed on this computer.</p>
                : settings.submit_enabled ? <div className="settings-actions">
                  <button disabled={savingSubmit} onClick={() => void setSubmission(false)}>Turn off real applications</button>
                </div> : <details>
                  <summary>Enable real applications</summary>
                  <p>Choosing Apply in Review will send your application to the employer. You can return to practice mode here.</p>
                  <div className="settings-actions">
                    <button disabled={savingSubmit} onClick={() => void setSubmission(true)}>Switch to live applications</button>
                  </div>
                </details>}
              {submitError && <p role="alert">{submitError}</p>}
              <Link href="/preferences">Search preferences <ArrowUpRight size={16} aria-hidden /></Link>
              <Link href="/interview#target">Daily cap and cover letter in Profile <ArrowUpRight size={16} aria-hidden /></Link>
            </section>
            <section className="settings-panel" id="cover-letters" aria-label="Cover letters">
              <h2>Cover letters</h2>
              <LetterPolicy />
            </section>
          </div>
          <div className="settings-columns" hidden={section !== 'Connections'}>
            <section className="settings-panel">
              <h2>AI provider</h2>
              {settings.model_provider && hasProvider(settings)
                ? <p>Currently using {providers[settings.model_provider]}</p>
                : <p>We recommend Anthropic for preparing applications and drafting answers.</p>}
              <a href="/settings#advanced">Manage provider and spending <ArrowUpRight size={16} aria-hidden /></a>
            </section>
            <Gmail settings={settings} />
            <Monid />
          </div>
          <div className="settings-columns" hidden={section !== 'Advanced'}>
            <ProviderForm settings={settings} onSettings={setSettings} />
            <UsageSummary />
            <Transfer />
            <ReportProblem />
          </div>
        </>}
      </main>
    </>
  );
}
