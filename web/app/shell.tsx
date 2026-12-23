import { OutreachToggle } from './recruiters/toggle';
import { AccountMenu } from './account';
import type { ReactNode } from 'react';
import Link from 'next/link';
import { searchPath } from './finder/search-path';

export function Brand() {
  return <Link href="/" className="brand" aria-label="Career Agent home">
    <img src="/wordmark-white.svg" alt="Career Agent" width="72" height="34" />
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

export function CommandBar({current, children, searchId}: {current?: keyof typeof destinations; children?: ReactNode; searchId?: string}) {
  return <header className="command-bar">
    <Brand/>
    <nav aria-label="Primary">
      {Object.entries(destinations).map(([name, href]) =>
        <Link key={name} href={name === 'Find jobs' || name === 'Review' ? searchPath(href, searchId) : href}
          aria-current={name === current ? 'page' : undefined}>{name}</Link>)}
    </nav>
    {(current === 'Review' || current === 'Find jobs') && <OutreachToggle />}
    {children}
    <AccountMenu />
  </header>;
}
