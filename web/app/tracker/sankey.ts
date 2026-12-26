import type { TrackerRow, TrackerStatus } from './activity';

const stage = {
  applied: { label: 'Applied', color: '#f5f5f5', band: '#ececec' },
  recent: { label: 'Recently applied', color: '#b8b8b8', band: '#939393' },
  pending: { label: 'No reply', color: '#8e8e8e', band: '#6a6a6a' },
  rejected: { label: 'Rejected', color: 'url(#rejected)', band: 'url(#rejected)' },
  directOffer: { label: 'Offer', color: '#f5f5f5', band: '#ececec' },
  withdrawn: { label: 'Withdrawn', color: '#dedede', band: '#bcbcbc' },
  interviewed: { label: 'Interview', color: '#cfcfcf', band: '#b5b5b5' },
  offer: { label: 'Offer', color: '#f5f5f5', band: '#ececec' },
  interviewing: { label: 'Ongoing', color: '#a8a8a8', band: '#9a9a9a' },
  rejectedAfter: { label: 'Rejected after', color: 'url(#rejected)', band: 'url(#rejected)' },
  withdrawnAfter: { label: 'Withdrawn after', color: '#dedede', band: '#bcbcbc' },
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

export function layoutSankey(rows: readonly Outcome[], noResponse = 0, compact = false) {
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
  const root = { id: 'applied', ...stage.applied, count: rows.length, height: 208, width: compact ? 84 : 170, x: 8, y: 58 } as const;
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
      const mid = (startX + x) / 2;
      const path = `M ${startX} ${startY} C ${mid} ${startY} ${mid} ${endY} ${x} ${endY}`
        + ` V ${endBottom} C ${mid} ${endBottom} ${mid} ${startBottom} ${startX} ${startBottom} Z`;
      bands.push({ from: source.id, to: id, count, height, startY, endY, path, color: stage[id].band });
      startY = startBottom;
      endY = endBottom + gap;
    }
  }
  branch(root, firstOutcomes, compact ? 124 : 430, compact ? 150 : 210, 22);
  const interviewed = nodes.find(node => node.id === 'interviewed');
  if (interviewed && counts.interviewing !== interviewed.count) branch(interviewed, interviewOutcomes, compact ? 306 : 860, compact ? 150 : 250, 20);
  return { nodes, bands, current };
}
