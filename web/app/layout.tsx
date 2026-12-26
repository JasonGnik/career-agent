import { LocalAccess } from './local-access';
import { AccountGate } from './account';
import { UsageProvider } from './usage';
import { BudgetProvider } from './costs/budget';
import { connection } from 'next/server';
import type { Metadata } from 'next';
import '@fontsource/ibm-plex-sans/latin-400.css';
import '@fontsource/ibm-plex-sans/latin-500.css';
import '@fontsource/ibm-plex-sans/latin-600.css';
import '@fontsource/ibm-plex-sans/latin-700.css';
import '@fontsource/ibm-plex-mono/latin-400.css';
import '@fontsource/ibm-plex-mono/latin-500.css';
import './tokens.css';
import './globals.css';
import './interview/facts.css';

export const metadata: Metadata = {
  title: 'Career Agent',
  description: 'Your career interview, application review queue, and tracker.',
  icons: {
    icon: [
      { url: '/favicon-16.png', sizes: '16x16', type: 'image/png' },
      { url: '/favicon-32.png', sizes: '32x32', type: 'image/png' },
    ],
    apple: { url: '/apple-touch-icon-180.png', sizes: '180x180' },
  },
};

export default async function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  if (process.env.NEXT_PUBLIC_CAREER_DESKTOP !== '1') await connection();
  const workspace = <UsageProvider><BudgetProvider>{children}</BudgetProvider></UsageProvider>;
  return <html lang="en"><body>{process.env.NEXT_PUBLIC_CAREER_ACCOUNTS ? <AccountGate>{workspace}</AccountGate> :
    process.env.NEXT_PUBLIC_CAREER_LOCAL ? <LocalAccess>{workspace}</LocalAccess> : workspace}</body></html>;
}
