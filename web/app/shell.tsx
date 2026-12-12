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
      <div className="bar-context">{context}</div>
    </header>
  );
}
