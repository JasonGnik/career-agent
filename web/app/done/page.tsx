'use client';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { api } from '../api';
import { TopBar } from '../shell';
import type { PacketHead } from '../types';
import { DoneScreen } from './screen';

export default function DonePage() {
  const router = useRouter();
  const [state, setState] = useState<'loading' | 'empty' | 'error'>('loading');
  useEffect(() => {
    const controller = new AbortController();
    api<PacketHead[]>('/review-packets', { signal: controller.signal })
      .then(heads => { if (heads.length) router.replace('/review'); else setState('empty'); })
      .catch(() => { if (!controller.signal.aborted) setState('error'); });
    return () => controller.abort();
  }, [router]);
  if (state === 'empty') return <DoneScreen />;
  return <><TopBar context="Review" /><main className="page-message" role="status">
    {state === 'error' ? <p>Couldn’t check the queue. <Link href="/review">Try again</Link></p> : 'Checking the queue…'}
  </main></>;
}
