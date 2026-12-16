import type { TrackerRow } from './activity';
import { layoutSankey, type SankeyNode } from './sankey';

function Node({ node }: { node: SankeyNode }) {
  const { id, x, y, width, height, count, label, color } = node;
  const cx = x + width / 2, cy = y + height / 2;
  const source = id === 'applied';
  const split = source || height >= 64;
  const thin = height < 12;
  return (
    <g>
      <rect x={x} y={y} width={width} height={height} fill={color} />
      <text textAnchor="middle" fill={thin ? 'var(--color-ink)' : 'var(--color-on-primary)'}>
        {split ? <>
          <tspan x={cx} y={cy - (source ? 14 : 8)} fontSize={source ? 56 : 28}>{count}</tspan>
          <tspan x={cx} y={cy + (source ? 22 : 16)} fontSize={source ? 18 : 16}>{label}</tspan>
        </> :
          <tspan x={cx} y={thin ? y + height + 13 : cy} dominantBaseline={thin ? 'auto' : 'central'}
            fontSize={height >= 48 ? 16 : !thin && height < 16 ? 11 : 13}>
            {count} {label}
          </tspan>
        }
      </text>
    </g>
  );
}

export function TrackerChart({ rows, noResponse }: { rows: TrackerRow[]; noResponse: number }) {
  const { current, nodes, bands } = layoutSankey(rows, noResponse);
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
          <p>Outcomes across all recorded applications.</p>
        </div>
        <ul className="tracker-legend" aria-label="Current outcomes">
          {Object.entries(current).filter(([, count]) => count > 0).map(([label, count]) =>
            <li className={`tracker-${label.toLowerCase().replace(' ', '-')}`} key={label}>
              {label} {count}
            </li>
          )}
        </ul>
      </div>
      <div className="tracker-plot" tabIndex={0} aria-label="Application flow diagram" role="region">
        <svg viewBox={nodes.some(node => node.id === 'interviewed') ? '0 0 1120 340' : '0 0 650 340'}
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
