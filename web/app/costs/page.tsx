'use client';

import { useEffect, useState } from 'react';
import { ChevronDown, ChevronLeft, ChevronRight } from 'lucide-react';
import { api } from '../api';
import { LoadState } from '../load-state';
import { CommandBar } from '../shell';
import { DailyCap, dollars } from './budget';
import './costs.css';

type Usage = {
  application: string | null;
  ats: string | null;
  stage: string;
  model: string;
  provider: string;
  calls: number;
  input_tokens: number | null;
  cached_input_tokens: number | null;
  output_tokens: number | null;
  reasoning_output_tokens: number | null;
  reasoning_effort: string | null;
  settled_usd: number | null;
  billing: 'api' | 'subscription' | 'unknown';
  pending: number;
};

type Report = {start: string; end: string; today: string; submitted: number; interviews: number; rows: Usage[]};
type Period = 'all' | 'day' | 'week';

const count = (n: number) => n.toLocaleString('en-US');
const providers: Record<string, string> = {
  claude: 'Claude Code', codex: 'Codex', anthropic: 'Anthropic', gemini: 'Gemini', openai: 'OpenAI',
};
const dimensions = {
  Stage: (row: Usage) => row.stage,
  Application: (row: Usage) => row.application ?? 'No linked application',
  ATS: (row: Usage) => row.ats ?? 'No linked ATS',
  Model: (row: Usage) => [providers[row.provider] ?? row.provider, row.model, row.reasoning_effort].filter(Boolean).join(' · '),
};
type Dimension = keyof typeof dimensions;
const keys = Object.keys(dimensions) as Dimension[];

function totals(rows: Usage[]) {
  let calls = 0, subscriptions = 0, pending = 0;
  let usd: number | null = null;
  for (const row of rows) {
    calls += row.calls;
    pending += row.pending;
    if (row.billing === 'subscription') subscriptions += row.calls;
    else if (row.settled_usd !== null) usd = (usd ?? 0) + row.settled_usd;
  }
  function tokens(...keys: ('input_tokens' | 'output_tokens' | 'cached_input_tokens' | 'reasoning_output_tokens')[]) {
    let sum = 0, reported = 0;
    for (const row of rows) for (const key of keys) {
      const value = row[key];
      if (value == null) continue;
      sum += value;
      reported++;
    }
    if (!reported && rows.length) return '—';
    return count(sum) + (reported < rows.length * keys.length ? '+' : '');
  }
  return {
    calls, subscriptions, usd, pending,
    input: tokens('input_tokens'), output: tokens('output_tokens'),
    cached: tokens('cached_input_tokens'), reasoning: tokens('reasoning_output_tokens'),
    tokens: tokens('input_tokens', 'output_tokens'),
  };
}

function Summary({report}: {report: Report}) {
  const t = totals(report.rows);
  const settled = t.usd ?? (t.subscriptions === t.calls ? 0 : null);
  const per = (n: number) => n && settled !== null ? dollars(settled / n) : '—';
  const codex = totals(report.rows.filter(row => row.provider === 'codex'));
  return <>
    <dl className="cost-summary">
      <div><dt>Settled API cost</dt><dd>{settled === null ? '—' : dollars(settled)}</dd>
        <dd>{t.pending ? `${count(t.pending)} pending` : 'No pending charges'}</dd></div>
      <div><dt>Per application</dt><dd>{per(report.submitted)}</dd><dd>{count(report.submitted)} submitted</dd></div>
      <div><dt>Per interview</dt><dd>{per(report.interviews)}</dd>
        <dd>{count(report.interviews)} {report.interviews === 1 ? 'interview' : 'interviews'}</dd></div>
      <div><dt>Model calls</dt><dd>{count(t.calls)}</dd><dd>{count(t.subscriptions)} on subscription</dd></div>
    </dl>
    {codex.calls > 0 && <section className="cost-codex" aria-label="Codex usage in this app">
      <div><h2>Codex in this app</h2><small>Subscription · Plan share unavailable</small></div>
      <div>{count(codex.calls)} {codex.calls === 1 ? 'call' : 'calls'}<small>{codex.tokens} tokens</small></div>
      <div>{codex.input} input<small>{codex.cached} cached</small></div>
      <div>{codex.output} output<small>{codex.reasoning} reasoning</small></div>
    </section>}
    <p className="cost-note">Averages divide settled API costs by applications sent or first interviews in this period. Subscription fees are excluded.</p>
    {t.calls > 0 && <p className="cost-note">{t.tokens} tokens · {t.input} in · {t.output} out. A + marks partial counts. A dash means unavailable.</p>}
  </>;
}

function Figures({total: t, peak}: {total: ReturnType<typeof totals>; peak?: number}) {
  return <>
    <td>{count(t.calls)}{!!peak && <span className="cost-bar" style={{width: `${100 * t.calls / peak}%`}} />}</td>
    <td>{t.input}{t.cached !== '—' && <small>{t.cached} cached</small>}</td>
    <td>{t.output}{t.reasoning !== '—' && <small>{t.reasoning} reasoning</small>}</td>
    <td>{t.usd !== null ? dollars(t.usd) : !t.subscriptions && !t.pending ? '—' : null}
      {!!t.subscriptions && <small>Subscription{t.calls > t.subscriptions ? ` · ${count(t.subscriptions)}` : ''}</small>}
      {!!t.pending && <small>{count(t.pending)} pending</small>}</td>
  </>;
}

function Breakdown({report}: {report?: Report}) {
  const [dimension, groupBy] = useState<Dimension>('Stage');
  const [codexOnly, filter] = useState(false);
  const [expanded, expand] = useState<string>();
  if (!report) return null;
  const rows = codexOnly ? report.rows.filter(row => row.provider === 'codex') : report.rows;
  const groups = new Map<string, Usage[]>();
  for (const row of rows) {
    const key = dimensions[dimension](row);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key)!.push(row);
  }
  const ordered = Array.from(groups, ([name, items]) => ({name, items, total: totals(items)}))
    .sort((a, b) => b.total.calls - a.total.calls);
  if (!report.rows.length) return <p className="cost-empty">No model activity in this period.</p>;

  return <section aria-label="Breakdown">
    <div className="cost-header">
      <div className="cost-controls">
        <h2>Breakdown</h2>
        <button aria-pressed={codexOnly} onClick={() => {filter(!codexOnly); expand(undefined);}}>Codex only</button>
      </div>
      <div role="group" aria-label="Group by">{keys.map(key =>
        <button key={key} aria-pressed={key === dimension} onClick={() => {groupBy(key); expand(undefined);}}>{key}</button>)}</div>
    </div>
    {!rows.length ? <p className="cost-empty">No Codex calls in this period.</p> : <div className="cost-scroll">
      <table aria-label={`Usage by ${dimension}`}>
        <thead><tr><th>{dimension}</th><th>Calls</th><th>Input tokens</th><th>Output tokens</th><th>Settled USD</th></tr></thead>
        {ordered.map(({name, items, total}) => {
          const open = expanded === name;
          const models = [...new Set(items.map(dimensions.Model))];
          return <tbody key={name}>
            <tr>
              <th scope="row"><button aria-expanded={open} onClick={() => expand(open ? undefined : name)}>
                <ChevronDown size={16} aria-hidden />
                <span>{name}
                  {dimension !== 'Model' && <small>{models[0]}{models.length > 1 && ` +${models.length - 1} more`}</small>}
                </span>
              </button></th>
              <Figures total={total} peak={ordered[0].total.calls} />
            </tr>
            {open && items.map((item, index) => <tr key={index} className="cost-detail">
              <th scope="row">{dimension === 'Model' ? item.stage : dimensions.Model(item)}
                <small>{keys.filter(key => key !== dimension && key !== 'Model' &&
                  !(key === 'Stage' && dimension === 'Model')).map(key => dimensions[key](item)).join(' · ')}</small>
              </th>
              <Figures total={totals([item])} />
            </tr>)}
          </tbody>;
        })}
      </table>
    </div>}
  </section>;
}

export default function CostsPage() {
  const [period, select] = useState<Period>('all');
  const [date, choose] = useState('');
  const [report, setReport] = useState<Report>();
  const [error, setError] = useState('');
  const [revision, refresh] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    const {signal} = controller;
    let timer: ReturnType<typeof setTimeout>;
    setReport(undefined);
    setError('');
    async function load() {
      try {
        const result = await api<Report>(`/costs?period=${period}${date ? '&date=' + date : ''}`, {signal});
        if (signal.aborted) return;
        setReport(result);
        if (period === 'day' && (!date || result.start === result.today)) timer = setTimeout(load, 15_000);
      } catch (cause) {
        if (!signal.aborted) setError(cause instanceof Error ? cause.message : 'Couldn’t load model usage.');
      }
    }
    void load();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [period, date, revision]);

  function step(days: number) {
    if (!report) return;
    const next = new Date(report.start);
    next.setUTCDate(next.getUTCDate() + days * (period === 'day' ? 1 : 7));
    choose(next.toISOString().slice(0, 10));
  }

  return <>
    <CommandBar current="Costs" />
    <main className="costs" id="main-content">
      <div className="cost-header">
        <h1>Costs</h1>
        <div className="cost-controls">
          <div role="group" aria-label="Period">
            <button aria-pressed={period === 'all'} onClick={() => {select('all'); choose('');}}>All time</button>
            <button aria-pressed={period === 'day'} onClick={() => select('day')}>Day</button>
            <button aria-pressed={period === 'week'} onClick={() => select('week')}>Week</button>
          </div>
          {period !== 'all' && <><div role="group" aria-label="Date">
            <button aria-label={`Previous ${period}`} disabled={!report} onClick={() => step(-1)}><ChevronLeft size={16} /></button>
            <input type="date" aria-label="Report date" value={date || report?.start || ''} onChange={e => choose(e.target.value)} />
            <button aria-label={`Next ${period}`} disabled={!report} onClick={() => step(1)}><ChevronRight size={16} /></button>
          </div>
          <button onClick={() => choose('')}>Today</button></>}
        </div>
      </div>
      {report && period === 'week' && <p className="cost-week">{report.start} through {report.end}</p>}
      {error || !report ? <LoadState subject="costs" error={error} retry={() => refresh(v => v + 1)} />
        : <Summary report={report} />}
      <DailyCap reportFailed={!!error} />
      {!error && <Breakdown report={report} />}
    </main>
  </>;
}
