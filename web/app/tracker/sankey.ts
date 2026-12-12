import type { TrackerRow, TrackerStatus } from './activity';

const stage = {
  applied: { label: 'Applied', color: 'var(--tracker-applied)' },
  recent: { label: 'Recently applied', color: 'var(--tracker-applied)' },
  pending: { label: 'No response', color: 'var(--tracker-no-response)' },
  rejected: { label: 'Rejected', color: 'var(--tracker-rejected)' },
  directOffer: { label: 'Offer', color: 'var(--tracker-offer)' },
  withdrawn: { label: 'Withdrawn', color: 'var(--tracker-withdrawn)' },
  interviewed: { label: 'Interview', color: 'var(--tracker-interview)' },
  offer: { label: 'Offer', color: 'var(--tracker-offer)' },
  interviewing: { label: 'In interview', color: 'var(--tracker-interview)' },
  rejectedAfter: { label: 'Rejected after', color: 'var(--tracker-rejected)' },
  withdrawnAfter: { label: 'Withdrawn after', color: 'var(--tracker-withdrawn)' },
};
type StageId = keyof typeof stage;
const firstOutcomes: StageId[] = ['recent', 'pending', 'rejected', 'directOffer', 'withdrawn', 'interviewed'];
const interviewOutcomes: StageId[] = ['offer', 'interviewing', 'rejectedAfter', 'withdrawnAfter'];
type Outcome = Pick<TrackerRow, 'status' | 'interviewed'>;

function endStage({ status, interviewed }: Outcome): StageId {
  switch (status) {
    case 'Applied': return 'recent';
    case 'Interview': return 'interviewing';
    case 'Rejected': return interviewed ? 'rejectedAfter' : 'rejected';
    case 'Withdrawn': return interviewed ? 'withdrawnAfter' : 'withdrawn';
    case 'Offer': return interviewed ? 'offer' : 'directOffer';
  }
}

export type SankeyNode = {
  id: StageId; label: string; color: string; count: number;
  x: number; y: number; width: number; height: number;
};
type SankeyBand = {
  from: StageId; to: StageId; count: number; height: number;
  startY: number; endY: number; path: string; color: string;
};

export function layoutSankey(rows: readonly Outcome[], noResponse = 0) {
  const nodes: SankeyNode[] = [];
  const bands: SankeyBand[] = [];
  const counts: Partial<Record<StageId, number>> = {};
  const current: Record<TrackerStatus | 'No response', number> = {
    Applied: 0, 'No response': 0, Interview: 0, Offer: 0, Rejected: 0, Withdrawn: 0,
  };
  if (!rows.length) return { nodes, bands, current };

  for (const row of rows) {
    const end = endStage(row);
    counts[end] = (counts[end] ?? 0) + 1;
    current[row.status]++;
  }
  current['No response'] = Math.min(noResponse, current.Applied);
  current.Applied -= current['No response'];
  counts.recent = current.Applied;
  counts.pending = current['No response'];
  counts.interviewed = interviewOutcomes.reduce((total, key) => total + (counts[key] ?? 0), 0);

  const pixelsPerApplication = 208 / rows.length;
  const root = { id: 'applied', ...stage.applied, count: rows.length, height: 208, width: 170, x: 8, y: 58 } as const;
  nodes.push(root);

  function branch(source: SankeyNode, destinations: StageId[], x: number, width: number, gap: number) {
    const visible = destinations.filter(key => counts[key]);
    const groupHeight = source.height + gap * (visible.length - 1);
    // Center the branch on its source, then keep both ends within the SVG.
    let endY = Math.max(4, Math.min(322 - groupHeight, source.y - (groupHeight - source.height) / 2));
    let startY = source.y;
    const startX = source.x + source.width;
    for (const id of visible) {
      const count = counts[id]!;
      const height = count * pixelsPerApplication;
      const node = { id, ...stage[id], count, x, y: endY, width, height };
      nodes.push(node);
      const startBottom = startY + height, endBottom = endY + height;
      const path = `M ${startX} ${startY} L ${x} ${endY} V ${endBottom} L ${startX} ${startBottom} Z`;
      bands.push({ from: source.id, to: id, count, height, startY, endY, path, color: node.color });
      startY = startBottom;
      endY = endBottom + gap;
    }
  }
  branch(root, firstOutcomes, 430, 210, 22);
  const interviewed = nodes.find(node => node.id === 'interviewed');
  if (interviewed) branch(interviewed, interviewOutcomes, 860, 250, 20);
  return { nodes, bands, current };
}
