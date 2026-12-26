'use client';

import Link from 'next/link';
import { CommandBar } from './shell';

export default function NotFound() {
  return <>
    <CommandBar />
    <main className="landing">
      <div className="hero-copy">
        <p>404</p>
        <h1>Page not found</h1>
        <Link className="primary-button" href="/">Back to Today</Link>
      </div>
    </main>
  </>;
}
