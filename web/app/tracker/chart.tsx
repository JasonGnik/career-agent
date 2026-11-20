import type { TrackerRow, TrackerStatus } from './activity';
import { layoutSankey, type SankeyNode } from './sankey';

const legend: { status: TrackerStatus; label: string }[] = [
  { status: 'Applied', label: 'No response' },
  { status: 'Interview', label: 'Interview' },
  { status: 'Offer', label: 'Offer' },
  { status: 'Rejected', label: 'Rejected' },
  { status: 'Withdrawn', label: 'Withdrawn' },
];

function Node({ node }: { node: SankeyNode }) {
  const { id, x, y, width, height, count, label, color } = node;
  const cx = x + width / 2, cy = y + height / 2;
  const source = id === 'applied';
  const split = source || height >= 64;
  const thin = height < 16;
  const textColor = source || id === 'pending' || thin ? 'var(--color-ink)' : 'var(--color-bg)';
  return (
    <g>
      <rect x={x} y={y} width={width} height={height} rx={source ? 32 : Math.min(24, height / 2)} fill={color} />
      <text textAnchor="middle" fill={textColor}>
        {split ? <>
          <tspan x={cx} y={cy - (source ? 14 : 5)} fontSize={source ? 56 : 28}>{count}</tspan>
          <tspan x={cx} y={cy + (source ? 22 : 17)} fontSize={source ? 18 : 16}>{label}</tspan>
        </> :
          <tspan x={cx} y={thin ? Math.min(327, y + height + 13) : cy + 4} fontSize={height >= 48 ? 16 : 13}>
            {count} {label}
          </tspan>
        }
      </text>
    </g>
  );
}

export function TrackerChart({ rows }: { rows: TrackerRow[] }) {
  const { current, nodes, bands } = layoutSankey(rows);
  const offers = current.Offer;
  const title = `${rows.length} application${rows.length === 1 ? '' : 's'}`
    + (offers ? `, ${offers === 1 ? 'one offer' : `${offers} offers`}.` : '.');
  const description = bands.map(band => {
    const from = nodes.find(node => node.id === band.from)!.label;
    const to = nodes.find(node => node.id === band.to)!.label;
    return `${from} to ${to.toLowerCase()}, ${band.count}.`;
  }).join(' ');
  return (
    <section className="tracker-chart" aria-labelledby="tracker-chart-title">
      <div className="tracker-chart-heading">
        <div>
          <h2 id="tracker-chart-title">{title}</h2>
          <p>How this hunt branched.</p>
        </div>
        <ul className="tracker-legend" aria-label="Current outcomes">
          {legend.filter(item => current[item.status] > 0).map(item =>
            <li className={`tracker-${item.status.toLowerCase()}`} key={item.status}>
              {item.label} {current[item.status]}
            </li>
          )}
        </ul>
      </div>
      <div className="tracker-plot" tabIndex={0} aria-label="Application flow diagram" role="region">
        <svg viewBox={nodes.some(node => node.id === 'interviewed') ? '0 0 1120 330' : '0 0 650 330'}
          role="img" aria-labelledby="tracker-plot-title tracker-plot-description">
          <title id="tracker-plot-title">Application outcomes</title>
          <desc id="tracker-plot-description">{description}</desc>
          {bands.map(band => <path key={band.to} fill={band.color} d={band.path} />)}
          {nodes.map(node => <Node key={node.id} node={node} />)}
        </svg>
      </div>
    </section>
  );
}
