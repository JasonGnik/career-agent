import type { TrackerRow, TrackerStatus } from './activity';

const stage = {
  applied: { label: 'Applied', color: 'var(--color-secondary)' },
  pending: { label: 'No response', color: '#C5C5BC' },
  rejected: { label: 'Rejected', color: 'var(--color-danger)' },
  directOffer: { label: 'Offer', color: 'var(--color-success)' },
  withdrawn: { label: 'Withdrawn', color: 'var(--color-muted)' },
  interviewed: { label: 'Interview', color: 'var(--color-accent)' },
  offer: { label: 'Offer', color: 'var(--color-success)' },
  interviewing: { label: 'In interview', color: 'var(--color-accent)' },
  rejectedAfter: { label: 'Rejected after', color: 'var(--color-danger)' },
  withdrawnAfter: { label: 'Withdrawn after', color: 'var(--color-muted)' },
};
type StageId = keyof typeof stage;
const firstOutcomes: StageId[] = ['pending', 'rejected', 'directOffer', 'withdrawn', 'interviewed'];
const interviewOutcomes: StageId[] = ['offer', 'interviewing', 'rejectedAfter', 'withdrawnAfter'];
type Outcome = Pick<TrackerRow, 'status' | 'interviewed'>;

function endStage({ status, interviewed }: Outcome): StageId {
  switch (status) {
    case 'Applied': return 'pending';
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

export function layoutSankey(rows: readonly Outcome[]) {
  const nodes: SankeyNode[] = [];
  const bands: SankeyBand[] = [];
  const counts: Partial<Record<StageId, number>> = {};
  const current: Record<TrackerStatus, number> = { Applied: 0, Interview: 0, Offer: 0, Rejected: 0, Withdrawn: 0 };
  if (!rows.length) return { nodes, bands, current };

  for (const row of rows) {
    const end = endStage(row);
    counts[end] = (counts[end] ?? 0) + 1;
    current[row.status]++;
  }
  counts.applied = rows.length;
  counts.interviewed = interviewOutcomes.reduce((total, key) => total + (counts[key] ?? 0), 0);

  const pixelsPerApplication = 208 / rows.length;
  const root = { id: 'applied', ...stage.applied, count: rows.length, height: 208, width: 170, x: 8, y: 58 } as const;
  nodes.push(root);

  function branch(source: SankeyNode, destinations: StageId[], x: number, width: number, gap: number) {
    const visible = destinations.filter(key => counts[key]);
    const groupHeight = source.height + gap * (visible.length - 1);
    // Center the branch on its source, then keep both ends within the SVG.
    let endY = Math.max(8, Math.min(322 - groupHeight, source.y - (groupHeight - source.height) / 2));
    let startY = source.y;
    const startX = source.x + source.width;
    const bendX = (startX + x) / 2;
    for (const id of visible) {
      const count = counts[id]!;
      const height = count * pixelsPerApplication;
      const node = { id, ...stage[id], count, x, y: endY, width, height };
      nodes.push(node);
      const startBottom = startY + height, endBottom = endY + height;
      const path = [
        `M ${startX} ${startY} C ${bendX} ${startY} ${bendX} ${endY} ${x} ${endY}`,
        `V ${endBottom} C ${bendX} ${endBottom} ${bendX} ${startBottom} ${startX} ${startBottom} Z`,
      ].join(' ');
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
