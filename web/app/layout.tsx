import { AccountGate } from './account';
import type { Metadata } from 'next';
import '@fontsource/ibm-plex-sans/latin-400.css';
import '@fontsource/ibm-plex-sans/latin-500.css';
import '@fontsource/ibm-plex-sans/latin-600.css';
import '@fontsource/ibm-plex-sans/latin-700.css';
import '@fontsource/ibm-plex-mono/latin-400.css';
import '@fontsource/ibm-plex-mono/latin-500.css';
import './tokens.css';
import './globals.css';
import './interview/dictate.css';

export const metadata: Metadata = {
  title: 'Career Agent',
  description: 'Your career interview, application review queue, and tracker.',
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <html lang="en"><body>{process.env.NEXT_PUBLIC_CAREER_ACCOUNTS ? <AccountGate>{children}</AccountGate> : children}</body></html>;
}
