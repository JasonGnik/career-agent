export type Day = { date: string; submitted: number; dry_run_filled: number };

export function timeline(days: Day[]) {
  let sent = 0;
  return days.filter(day => day.submitted > 0).sort((a, b) => a.date.localeCompare(b.date)).map(({ date, submitted }) => {
    sent += submitted;
    return { date, submitted, sent, time: Date.parse(date) };
  });
}

export function ApplicationTimeline({ days }: { days: Day[] }) {
  const data = timeline(days);
  if (!data.length) return null;
  const first = data[0], last = data[data.length - 1], max = last.sent;
  const x = (t: number) => first === last ? 360 : 50 + (t - first.time) / (last.time - first.time) * 620;
  const y = (n: number) => 142 - n / max * 116;
  const barWidth = Math.min(7, 200 / Math.max(1, (last.time - first.time) / 86400000));
  return <figure className="tracker-chart"><figcaption><h2>Applications over time</h2>
    <p>Daily bars and cumulative line · {last.sent} submitted</p></figcaption>
    <svg viewBox="0 0 720 178" role="img" aria-label="Applications over time, daily and cumulative submissions">
      {[0, max].map(n => <g key={n}><line x1="44" x2="683" y1={y(n)} y2={y(n)} stroke="var(--color-border)"/>
        <text x="34" y={y(n) + 4} textAnchor="end">{n}</text></g>)}
      <g stroke="var(--color-success)" fill="var(--color-success)">
        <polyline fill="none" strokeWidth="2.5" points={data.map(p => x(p.time) + ',' + y(p.sent)).join(' ')}/>
        {data.map(p => <g key={p.date}>
          <title>{p.date} · Submitted · {p.submitted} daily · {p.sent} cumulative</title>
          <rect x={x(p.time) - barWidth / 2} y={y(p.submitted)} width={barWidth} height={142 - y(p.submitted)} opacity=".35"/>
          <circle cx={x(p.time)} cy={y(p.sent)} r="3"/>
        </g>)}
      </g>
      <text x={x(first.time)} y="169" textAnchor="middle">{first.date}</text>
      {first !== last && <text x={x(last.time)} y="169" textAnchor="middle">{last.date}</text>}
    </svg></figure>;
}
