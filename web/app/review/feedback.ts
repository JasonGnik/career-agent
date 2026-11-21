import type { ReviewPacket, TailoringClaim } from '../types';

export type FeedbackTarget = { document: 'resume' | 'cover'; index: number };
export type FeedbackScope = 'line' | 'document';
type Verdict = 'accepted' | 'unsupported' | 'reverted';
export type UnitChange = FeedbackTarget & {
  before: string | null; after: string | null; verdict: Verdict; reason: string;
  claims: TailoringClaim[]; fact_ids: string[]; cost_usd: number; proposed?: string;
  alternative?: { text: string; verdict: 'supported'; fact_ids: string[]; claims: TailoringClaim[] };
};
export type FeedbackEvent = {
  id: string; timestamp: string; base_version: string; previous_base_version?: string; previous_version: string; version: string;
  target: FeedbackTarget | null; instruction: string; scope: FeedbackScope | 'packet';
  verdict: Verdict; changes: UnitChange[]; cost_usd: number;
};
export type PacketHistory = {
  version: string; versions: { id: string; created_at: string }[]; events: FeedbackEvent[];
};
export type FeedbackResult = { packet: ReviewPacket; feedback: FeedbackEvent };

export function sameTarget(a: FeedbackTarget | null, b: FeedbackTarget) {
  return a?.document === b.document && a.index === b.index;
}

export function lineHistory(events: FeedbackEvent[], base: string, target: FeedbackTarget) {
  return events.filter(e => e.base_version === base).flatMap(event =>
    event.changes.filter(change => sameTarget(change, target)).map(change => ({ event, change })));
}
