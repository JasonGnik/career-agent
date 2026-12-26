'use client';

import { useEffect, useState } from 'react';

export function LoadState({ subject, error, retry }: {
  subject: string; error?: string | boolean; retry?: () => void;
}) {
  const [offline, setOffline] = useState(false);
  useEffect(() => {
    if (!error) return;
    const disconnected = () => setOffline(true);
    const reconnect = () => {
      setOffline(false);
      if (retry) retry();
      else location.reload();
    };
    setOffline(!navigator.onLine);
    window.addEventListener('offline', disconnected);
    window.addEventListener('online', reconnect);
    return () => {
      window.removeEventListener('offline', disconnected);
      window.removeEventListener('online', reconnect);
    };
  }, [error, retry]);

  if (!error) return <div className="load-state skeleton" role="status" aria-label={`Loading ${subject}`}>
    <i/><i/><i/><i/>
  </div>;
  return <section className="load-state" role="alert">
    <h2>{offline ? 'You’re offline' : `Couldn’t load ${subject}`}</h2>
    <p>{offline ? 'You can still read open pages. We’ll retry when you reconnect.'
      : 'Career Agent couldn’t retrieve this information. Your saved work is unchanged.'}</p>
    <button className="primary-button" onClick={retry ?? (() => location.reload())}>Try again</button>
  </section>;
}
