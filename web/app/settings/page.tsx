'use client';

import Link from 'next/link';
import { ArrowUpRight } from 'lucide-react';
import { Transfer } from '../transfer';
import { LetterSettings } from './letter';
import { Gmail } from './gmail';
import { Monid } from './monid';
import { CommandBar } from '../shell';
import { ProviderForm, useSettings } from './provider';
import './settings.css';

export default function SettingsPage() {
  const { settings, setSettings, error } = useSettings();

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
