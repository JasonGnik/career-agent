import type { ReactNode } from 'react';
import Link from 'next/link';

export function TopBar({ context }: { context: ReactNode }) {
  return (
    <header className="top-bar">
      <Link href="/" className="brand" aria-label="Career Agent home">
        <span className="brand-mark" aria-hidden="true">
          <svg width="20" height="20" viewBox="0 0 20 20">
            <path d="M2.5 10.5 17 3.5 11.2 17 9.1 11.2Z" fill="currentColor" />
            <path d="m9.1 11.2 7.9-7.7" fill="none" stroke="var(--color-secondary)" strokeWidth="1.4" />
          </svg>
        </span>
        Career Agent
      </Link>
      <div className="bar-context">{context}</div>
    </header>
  );
}
