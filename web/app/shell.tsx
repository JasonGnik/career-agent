import { AccountMenu } from './account';
import { Palette } from './palette';
import { usePathname } from 'next/navigation';
import { Menu } from 'lucide-react';
import { useId, type ReactNode } from 'react';
import Link from 'next/link';
import { searchPath } from './finder/search-path';

export function Brand() {
  return <Link href="/" prefetch={false} className="brand" aria-label="Career Agent home">
    Career Agent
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
  Today: '/', Review: '/apply', 'Find jobs': '/finder?view=applications',
  Tracker: '/tracker', Costs: '/costs', Settings: '/settings', Profile: '/interview',
};

export function CommandBar({current, children, searchId}: {current?: keyof typeof destinations; children?: ReactNode; searchId?: string}) {
  const menu = useId();
  const path = usePathname();
  const routes = {...destinations, Review: searchPath(destinations.Review, searchId),
    'Find jobs': searchPath(destinations['Find jobs'], searchId)};
  const pages = {...routes, 'Review activity': '/apply/activity', Preferences: '/preferences'};
  const title = path === '/finder/label' ? 'Label jobs' : Object.entries(pages).find(([, url]) => url.split('?')[0] === path)?.[0] ?? 'Page not found';
  const links = Object.entries(routes).map(([name, href]) =>
    <Link key={name} prefetch={false} href={href}
      aria-current={name === current ? 'page' : undefined}>{name}</Link>);
  return <header className="command-bar">
    <Brand/>
    <title>{title + " · Career Agent"}</title>
    <nav aria-label="Primary">{links}</nav>
    <Palette routes={pages}/>
    {children}
    <AccountMenu />
    <button className="menu-trigger" popoverTarget={menu} aria-label="Navigation"><Menu size={20}/></button>
    <nav className="compact-nav" aria-label="Navigation" id={menu} popover="auto"
      onClick={event => event.currentTarget.hidePopover()}>{links}</nav>
  </header>;
}
