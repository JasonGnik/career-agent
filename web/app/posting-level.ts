import type { PostingLevel } from './types';

export function levelLabel(inference?: PostingLevel) {
  if (!inference || inference.level === 'Unknown') return 'Level unknown';
  return [inference.level, inference.evidence].filter(Boolean).join(' · ');
}
