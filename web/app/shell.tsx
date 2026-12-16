import { AccountMenu } from './account';
import type { ReactNode } from 'react';
import Link from 'next/link';

export function Brand() {
  return <Link href="/" className="brand" aria-label="Career Agent home">
    <span className="brand-mark" aria-hidden="true" />Career Agent
  </Link>;
}

export function TopBar({ context }: { context: ReactNode }) {
  return (
    <header className="top-bar">
      <Brand />
      <div className="bar-context">{context}<AccountMenu /></div>
    </header>
  );
}

const destinations = {
  Interview: '/interview', 'Find jobs': '/finder?view=applications', Review: '/apply',
  Tracker: '/tracker', Settings: '/settings',
};

export function CommandBar({current, children}: {current?: keyof typeof destinations; children?: ReactNode}) {
  return <header className="command-bar">
    <Brand/>
    <nav aria-label="Primary">
      {Object.entries(destinations).map(([name, href]) =>
        <Link key={name} href={href} aria-current={name === current ? 'page' : undefined}>{name}</Link>)}
    </nav>
    {children}
    <AccountMenu />
  </header>;
}
