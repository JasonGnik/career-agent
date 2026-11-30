import type { AppState, ApplicationReview, Job, PacketHead, ReviewPacket } from './types';

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (typeof init.body === 'string') headers.set('Content-Type', 'application/json');
  const response = await fetch(`/api${path}`, { ...init, headers, cache: 'no-store' });
  if (!response.ok) {
    const error = await response.json().catch(() => null);
    const detail = error?.detail;
    if (typeof detail === 'string') throw new Error(detail);
    const issue = Array.isArray(detail) ? detail[0] : null;
    if (Array.isArray(issue?.loc) && typeof issue.msg === 'string') {
      throw new Error([issue.loc.filter((part: unknown) => part !== 'body').join(' · '), issue.msg].filter(Boolean).join(' — '));
    }
    throw new Error(`Local API request failed (${response.status}).`);
  }
  return response.json() as Promise<T>;
}

export type QueueItem = {
  packet: ReviewPacket;
  review: ApplicationReview | null;
  job: Job | null;
  attemptStatus: string | null;
};

export function matchReview(head: PacketHead, packet: Pick<ReviewPacket, 'job_id' | 'draft_version'>, form: ApplicationReview | null) {
  if (!form?.draft_version || !form.application_id || head.attempt_status) return null;
  const sameJob = head.job_id === packet.job_id && form.job_id === packet.job_id;
  const sameMaterials = head.packet_version === packet.draft_version && form.packet_version === packet.draft_version;
  return sameJob && sameMaterials ? form : null;
}

export type QueueEntry = {
  head: PacketHead;
  job: Job | null;
  form: ApplicationReview | null;
};

export async function loadReviewQueue(signal: AbortSignal): Promise<QueueEntry[]> {
  const heads = await api<PacketHead[]>('/review-packets', { signal });
  if (!heads.length) return [];
  const state = await api<AppState>('/state', { signal });
  const jobs = new Map(state.jobs.map(job => [job.id, job]));
  const forms = new Map(state.application_reviews.map(review => [review.job_id, review]));
  return heads.map(head => ({
    head, job: jobs.get(head.job_id) ?? null, form: forms.get(head.job_id) ?? null,
  })).filter(entry => entry.job?.fit_tier === 'fit' || entry.job?.fit_tier === 'stretch');
}

export async function loadQueueItem(entry: QueueEntry, signal: AbortSignal): Promise<QueueItem> {
  const { head, form, job } = entry;
  const packet = await api<ReviewPacket>(`/jobs/${encodeURIComponent(head.job_id)}/review-packet`, { signal });
  if (packet.job_id !== head.job_id) throw new Error('The packet belongs to a different job. Reload the queue.');
  if (packet.draft_version !== head.packet_version) throw new Error('These materials changed. Reload the queue to review the current version.');
  return { packet, job, review: matchReview(head, packet, form), attemptStatus: head.attempt_status };
}

export function approveReview(review: ApplicationReview) {
  return api<{ status: string; reason: string; submitted: boolean }>(
    `/applications/${encodeURIComponent(review.application_id)}/approve`,
    { method: 'POST', body: JSON.stringify({ job_id: review.job_id, draft_version: review.draft_version }) }
  );
}
