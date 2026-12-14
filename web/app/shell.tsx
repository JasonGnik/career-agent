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
  Apply: '/apply', Tracker: '/tracker', 'Search criteria': '/finder?view=applications',
  Interview: '/interview', Settings: '/settings',
};

export function CommandBar({current, children}: {current: keyof typeof destinations; children?: ReactNode}) {
  return <header className="command-bar">
    <Brand/>
    <span className="command-context">{current === 'Apply' ? 'Apply · Review' : current}</span>
    <nav aria-label="Primary">
      {Object.entries(destinations).map(([name, href]) =>
        <Link key={name} href={href} aria-current={name === current ? 'page' : undefined}>{name}</Link>)}
    </nav>
    {children}
    <AccountMenu />
  </header>;
}
