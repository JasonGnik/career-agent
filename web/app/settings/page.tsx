'use client';

import Link from 'next/link';
import { ArrowUpRight } from 'lucide-react';
import { Transfer } from '../transfer';
import { Gmail } from './gmail';
import { CoverLetters } from './cover-letters';
import { CommandBar } from '../shell';
import { ProviderForm, useSettings } from './provider';
import './settings.css';

export default function SettingsPage() {
  const { settings, setSettings, error } = useSettings();

  return (
    <>
      <CommandBar current="Settings">
        {settings && <strong className="settings-submit" data-live={settings.submit_enabled}>
          {settings.submit_enabled ? 'Live · Submission enabled' : 'Dry-run · Submission disabled'}
        </strong>}
      </CommandBar>
      <main className="settings-page">
        <h1>Settings</h1>
        {!settings && <p role={error ? 'alert' : 'status'}>{error || 'Loading settings…'}</p>}
        {settings && <div className="settings-columns">
          <ProviderForm settings={settings} onSettings={setSettings} />
          <aside>
            <CoverLetters />
            <Transfer />
            <Gmail settings={settings} />
            <Link href="/preferences">Job preferences and feedback <ArrowUpRight size={17} aria-hidden /></Link>
            <Link href="/interview#automation">Daily apply cap and automation <ArrowUpRight size={17} aria-hidden /></Link>
          </aside>
        </div>}
      </main>
    </>
  );
}
