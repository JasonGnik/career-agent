export type Day = {date:string; submitted:number; dry_run_filled:number};
export function timeline(days:Day[]) {
  let dry = 0, sent = 0;
  return [...days].sort((a,b) => a.date.localeCompare(b.date)).map(day => {
    dry += day.dry_run_filled; sent += day.submitted;
    return {...day, dry, sent, time:Date.parse(day.date)};
  });
}
export function ApplicationTimeline({days}: {days:Day[]}) {
  const data = timeline(days);
  if (!data.length) return null;
  const first = data[0], last = data[data.length-1], max = Math.max(1,last.dry,last.sent);
  const x = (t:number) => first === last ? 360 : 50 + (t-first.time) / (last.time-first.time) * 620;
  const y = (n:number) => 142 - n/max*116;
  const barWidth = Math.min(7, 200/Math.max(1,(last.time-first.time)/86400000));
  const colors = {dry:'var(--color-muted)',sent:'var(--color-success)'};
  return <figure className="tracker-chart"><figcaption><h2>Applications over time</h2>
    <p>Daily bars and cumulative lines · {last.dry} dry runs · {last.sent} submitted</p></figcaption>
    <svg viewBox="0 0 720 178" role="img" aria-label="Applications over time, daily and cumulative dry runs and submissions">
      {[0,max].map(n => <g key={n}><line x1="44" x2="683" y1={y(n)} y2={y(n)} stroke="var(--color-border)"/>
        <text x="34" y={y(n)+4} textAnchor="end">{n}</text></g>)}
      {(['dry','sent'] as const).map(group => <g key={group} stroke={colors[group]} fill={colors[group]}>
        <polyline fill="none" strokeWidth="2.5" strokeDasharray={group === 'dry' ? '5 4' : undefined}
          points={data.map(p => x(p.time)+','+y(p[group])).join(' ')}/>
        {data.map(p => {const count = group === 'dry' ? p.dry_run_filled : p.submitted;
          return <g key={p.date}><title>{p.date} · {group === 'dry' ? 'Dry runs' : 'Submitted'} · {count} daily · {p[group]} cumulative</title>
            <rect x={x(p.time)+(group === 'dry' ? -barWidth : 0)} y={y(count)} width={barWidth} height={142-y(count)} opacity=".35"/>
            <circle cx={x(p.time)} cy={y(p[group])} r="3"/></g>;
        })}</g>)}
      <text x={x(first.time)} y="169" textAnchor="middle">{first.date}</text>
      {first !== last && <text x={x(last.time)} y="169" textAnchor="middle">{last.date}</text>}
    </svg><small>Dashed gray · dry runs　 Solid green · submitted</small></figure>;
}
