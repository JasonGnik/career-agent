import { useEffect, useState } from 'react';
import { api } from '../api';

type Receipt = {
  id: string;
  model: string;
  created_at: string;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number | null;
  partial: boolean;
};

function price(call: Receipt) {
  if (call.cost_usd === null) return 'Cost unavailable';
  const cost = call.cost_usd < 0.0001 ? '<$0.0001' : '$' + call.cost_usd.toFixed(4);
  return cost + (call.partial ? ' (partial)' : ' estimated');
}

export function CallCost() {
  const [calls, setCalls] = useState<Receipt[]>([]);
  const [warning, setWarning] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    api<Receipt[]>('/profile/voice/usage', { signal: controller.signal }).then(history => {
      setCalls(history);
      try {
        const failed = sessionStorage.getItem('incomplete-call-cost');
        if (failed && (!history.length || history[0].id === failed)) setWarning('Some call usage failed to save.');
      } catch {}
    }).catch(() => {
      if (!controller.signal.aborted) setWarning('Couldn’t load call costs.');
    });
    return () => controller.abort();
  }, []);
  return <>
    {warning && <small>{warning}</small>}
    {calls.length > 0 && <details className="call-cost">
      <summary>Last call · {price(calls[0])}</summary>
      {calls.map(call => <p key={call.id}>
        {new Date(call.created_at).toLocaleString()} · {call.model}
        <small>{call.input_tokens.toLocaleString()} input + {call.output_tokens.toLocaleString()} output tokens · {price(call)}</small>
      </p>)}
      <small>Paid rates for reported usage only. Free tiers and discounts may apply. Résumé uploads are separate.</small>
    </details>}
  </>;
}
