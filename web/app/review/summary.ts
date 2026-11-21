import type { CriteriaMatch, Job, JobFit, ReviewPacket } from '../types';

const fitLabels: Record<string, string> = {
  strong_match: 'Strong fit', poor_fit: 'Poor fit', stretch: 'Stretch fit', needs_review: 'Check fit',
};

export function fitSummary(packet: Pick<ReviewPacket, 'fit_score'>, assessment?: JobFit, tier?: Job['fit_tier']) {
  if (tier) return { fit: 'Fit', stretch: 'Stretch', out: 'Out' }[tier];
  for (const score of [packet.fit_score, assessment?.score]) {
    if (typeof score === 'number' && Number.isFinite(score)) return 'Fit ' + score;
  }
  return fitLabels[assessment?.label ?? ''] ?? 'Fit unknown';
}

type Pay = Pick<Job, 'salary_min' | 'salary_max' | 'salary_currency' | 'salary_period'>;
const annual = /^(annual|annually|year|yearly|per[ _]year|yr)$/i;

function money(currency: string, low: number, high = low) {
  const scale = [low, high].every(n => n >= 1000 && n % 1000 === 0) ? 1000 : 1;
  const format = new Intl.NumberFormat('en-US', {
    style: 'currency', currency, minimumFractionDigits: 0, maximumFractionDigits: 2,
  });
  let amount = format.format(low / scale);
  if (high !== low) {
    const end = format.formatToParts(high / scale).filter(part => part.type !== 'currency');
    amount += '–' + end.map(part => part.value).join('').trim();
  }
  return amount + (scale === 1000 ? 'k' : '');
}

export function payLabel(job?: Pay | null) {
  const currency = job?.salary_currency;
  if (!currency || !/^[A-Z]{3}$/.test(currency)) return null;
  const low = job.salary_min, high = job.salary_max;
  if (low == null && high == null) return null;
  const amount = low != null && high != null ? money(currency, low, high) :
    low != null ? 'from ' + money(currency, low) : 'up to ' + money(currency, high!);
  const period = job.salary_period;
  return amount + (period ? annual.test(period) ? ' / yr' : ' / ' + period : '');
}

type Criterion = CriteriaMatch['items'][number];
type CriterionSummary = { label: string; detail?: string; flag?: string };
const dateLabel = new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC' });

// PR3 freezes comparison text and posting evidence in each packet. Only shorten known
// comparisons; unfamiliar wording and unknowns keep the saved explanation.
export function criterionSummary(item: Criterion, job?: Pay | null): CriterionSummary {
  const fallback = { label: item.criterion.replaceAll('_', ' '), detail: item.detail };
  if (item.status === 'unknown') return fallback;
  if (item.criterion === 'travel_limit') {
    const travel = /^Travel up to (\d+(?:\.\d+)?)% vs your limit (\d+(?:\.\d+)?)%\.$/.exec(item.detail);
    if (travel) return {
      label: 'Travel up to ' + travel[1] + '%', detail: 'your limit is ' + travel[2] + '%',
      flag: 'Travel ' + travel[1] + '%, your max is ' + travel[2] + '%',
    };
  }
  if (item.criterion === 'salary_floor') {
    const pay = /^Posted maximum ([\d.e+]+) ([A-Z]{3}) vs your annual floor ([\d.e+]+) \2\.$/.exec(item.detail);
    if (pay && Number.isFinite(Number(pay[1])) && Number.isFinite(Number(pay[3]))) {
      const maximum = Number(pay[1]), currency = pay[2];
      const low = job?.salary_min;
      const matchingRange = job?.salary_currency === currency && low != null && low >= 0 && low <= maximum &&
        job.salary_max === maximum && annual.test(job.salary_period ?? '');
      return { label: money(currency, Number(pay[3])) + '+',
        detail: matchingRange ? 'this role is ' + money(currency, low, maximum) : 'up to ' + money(currency, maximum) };
    }
  }
  if (item.criterion === 'start_date') {
    const dates = /^Job start (\d{4}-\d{2}-\d{2}) vs your earliest date (\d{4}-\d{2}-\d{2})\.$/.exec(item.detail);
    if (dates && Number.isFinite(Date.parse(dates[1])) && Number.isFinite(Date.parse(dates[2]))) {
      return { label: 'Starts ' + dateLabel.format(Date.parse(dates[1])),
        detail: dates[1] === dates[2] ? undefined : 'available from ' + dateLabel.format(Date.parse(dates[2])) };
    }
  }
  if (['locations', 'remote', 'target_roles', 'industries'].includes(item.criterion) && item.job_evidence) {
    const prefix = item.job_evidence + ' compared with ';
    if (item.detail.startsWith(prefix)) {
      const choices = item.detail.slice(prefix.length).replace(/\.$/, '').split(', ').join(' or ');
      return { label: choices, detail: item.status === 'miss' ? 'posting lists ' + item.job_evidence : undefined };
    }
  }
  return fallback;
}
