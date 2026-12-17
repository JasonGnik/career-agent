import { useEffect, useState } from 'react';
import type { TrackerRow } from './activity';
import { layoutSankey, type SankeyNode } from './sankey';

function Node({ node }: { node: SankeyNode }) {
  const { id, x, y, width, height, count, label, color } = node;
  const cx = x + width / 2, cy = y + height / 2;
  const source = id === 'applied';
  const split = source || height >= 64;
  const thin = height < 12;
  const rejected = id === 'rejected' || id === 'rejectedAfter';
  return (
    <g>
      <rect x={x} y={y} width={width} height={height} fill={color} stroke={rejected ? '#9a9a9a' : undefined} />
      <text textAnchor="middle" fill={thin || rejected ? 'var(--color-ink)' : 'var(--color-on-primary)'}>
        {split ? <>
          <tspan x={cx} y={cy - (source ? 14 : 8)} fontSize={source ? (width < 100 ? 34 : 56) : 28}>{count}</tspan>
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
  const [compact, setCompact] = useState(false);
  useEffect(() => {
    const screen = window.matchMedia('(max-width: 900px)');
    const resize = () => setCompact(screen.matches);
    resize();
    screen.addEventListener('change', resize);
    return () => screen.removeEventListener('change', resize);
  }, []);
  const { current, nodes, bands } = layoutSankey(rows, noResponse, compact);
  const width = nodes.at(-1)!.x + nodes.at(-1)!.width + 10;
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
          {Object.entries(current).filter(([, count]) => count > 0).map(([label, count]) =>
            <li className={`tracker-${label.toLowerCase().replace(' ', '-')}`} key={label}>
              {label} {count}
            </li>
          )}
        </ul>
      </div>
      <div className="tracker-plot">
        <svg viewBox={`0 0 ${width} 330`}
          role="img" aria-labelledby="tracker-plot-title tracker-plot-description">
          <title id="tracker-plot-title">Application outcomes</title>
          <desc id="tracker-plot-description">{description}</desc>
          <defs>
            <pattern id="rejected" width="8" height="8" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
              <rect width="8" height="8" fill="#3f3f3f" />
              <path d="M0 0V8" stroke="#bdbdbd" strokeWidth="2" />
            </pattern>
          </defs>
          {bands.map(band => <path key={band.to} fill={band.color} d={band.path} />)}
          {nodes.map(node => <Node key={node.id} node={node} />)}
        </svg>
      </div>
    </section>
  );
}
