import type { PostingLevel } from './types';

export function levelLabel(inference?: PostingLevel) {
  if (!inference || inference.level === 'Unknown') return inference?.evidence || 'Level unknown';
  return [inference.level, inference.evidence].filter(Boolean).join(' · ');
}
