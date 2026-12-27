import type { Application, ApplicationEvent } from '../types';

export type TrackerStatus = 'Applied' | 'Interview' | 'Offer' | 'Rejected' | 'Withdrawn';
export type TrackerRow = {
  id: string;
  company: string;
  role: string;
  status: TrackerStatus;
  label: string;
  interviewed: boolean;
  date: string | null;
  source: 'Gmail' | 'Browser' | 'Manual' | 'Unknown';
  sourceUrl?: string;
};

function trackerStatus(status: string): TrackerStatus | undefined {
  switch (status) {
    case 'submitted':
    case 'applied': return 'Applied';
    case 'interview': return 'Interview';
    case 'accepted':
    case 'offer': return 'Offer';
    case 'rejected': return 'Rejected';
    case 'withdrawn': return 'Withdrawn';
  }
}

function eventSource(event?: ApplicationEvent) {
  const source = event?.evidence?.kind ?? event?.origin;
  if (source === 'gmail') return 'Gmail';
  if (source === 'browser_confirmation') return 'Browser';
  if (source === 'user_report') return 'Manual';
  return 'Unknown';
}

export function trackerRows(applications: readonly Application[], noReplyIds?: string[]): TrackerRow[] {
  const rows: TrackerRow[] = [];
  const noReply = new Set(noReplyIds);
  for (const application of applications) {
    // Backend events are appended chronologically with the status update.
    const milestones = (application.events ?? []).filter(event => trackerStatus(event.status));
    const latest = milestones.at(-1);
    const recorded = trackerStatus(application.status);
    const hasCurrentOutcome = recorded && recorded !== 'Applied';
    const rawStatus = hasCurrentOutcome ? application.status : latest?.status ?? application.status;
    const status = trackerStatus(rawStatus) ?? (application.submitted_at ? 'Applied' : undefined);
    if (!status) continue;
    if (status === 'Withdrawn' && !application.submitted_at &&
        !milestones.some(event => event.status !== 'withdrawn')) continue;

    const event = latest?.status === rawStatus ? latest : undefined;
    const url = event?.evidence?.url;
    const receipt = status === 'Applied' ? event?.evidence?.classification : undefined;
    let label: string = rawStatus === 'accepted' ? 'Offer accepted' : status;
    if (receipt === 'confirmation') label = 'Confirmed';
    if (receipt === 'application_viewed') label = 'Viewed';
    if (status === 'Applied' && (noReplyIds ? noReply.has(application.id) :
        application.submitted_at && Date.parse(application.submitted_at) <= Date.now() - 21 * 86400000)) label = 'No reply';
    const date = event?.occurred_at ?? application.updated_at ?? application.submitted_at ?? application.created_at;
    rows.push({
      id: application.id,
      company: application.job.company,
      role: application.job.title,
      status,
      label,
      interviewed: status === 'Interview' || milestones.some(event => event.status === 'interview'),
      date: date && Number.isFinite(Date.parse(date)) ? date : null,
      source: eventSource(event),
      sourceUrl: url && /^https?:\/\//i.test(url) ? url : undefined,
    });
  }
  return rows.sort((a, b) =>
    (b.date ? Date.parse(b.date) : -Infinity) - (a.date ? Date.parse(a.date) : -Infinity)
    || a.id.localeCompare(b.id));
}
