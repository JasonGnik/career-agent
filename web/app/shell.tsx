import { AccountMenu } from './account';
import { Menu } from 'lucide-react';
import { useId, type ReactNode } from 'react';
import Link from 'next/link';
import { searchPath } from './finder/search-path';

export function Brand() {
  return <Link href="/" prefetch={false} className="brand" aria-label="Career Agent home">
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
  Tracker: '/tracker', Costs: '/costs', Settings: '/settings',
};

export function CommandBar({current, children, searchId}: {current?: keyof typeof destinations; children?: ReactNode; searchId?: string}) {
  const menu = useId();
  const links = Object.entries(destinations).map(([name, href]) =>
    <Link key={name} prefetch={false} href={name === 'Find jobs' || name === 'Review' ? searchPath(href, searchId) : href}
      aria-current={name === current ? 'page' : undefined}>{name}</Link>);
  return <header className="command-bar">
    <Brand/>
    <nav aria-label="Primary">{links}</nav>
    {children}
    <AccountMenu />
    <button className="menu-trigger" popoverTarget={menu} aria-label="Navigation"><Menu size={20}/></button>
    <nav className="compact-nav" aria-label="Navigation" id={menu} popover="auto"
      onClick={event => event.currentTarget.hidePopover()}>{links}</nav>
  </header>;
}
