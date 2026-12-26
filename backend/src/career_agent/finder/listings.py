"""Context from dated listings in the current search only."""
import re
from collections import defaultdict
from statistics import median

from .criteria import posting_day
from .job_key import company_slug
from .snapshot import STORED_PAY, format_pay, parse_stored


def market(job):
    return tuple((job.get(field) or '').strip().casefold() for field in ('title', 'location'))


class ListingHistory:
    def __init__(self, today):
        self.today = today
        self.dates = defaultdict(set)
        self.ranges = defaultdict(dict)

    def add(self, job):
        posted = posting_day(job.get('posted_at'))
        if not posted or posted > self.today:
            return
        title, city = key = market(job)
        company = company_slug(job.get('company'))
        if not title or not city or not company:
            return
        self.dates[key, company].add(posted)
        salary = job.get('salary') or ''
        if ((self.today - posted).days > 90 or not re.fullmatch(r"[\w .'-]+, [a-z]{2}", city)
                or not isinstance(salary, str) or not salary.startswith(('USD ', 'US$'))
                or not STORED_PAY.fullmatch(salary)):
            return
        low, high, period, _ = parse_stored(salary)
        if period == 'year' and 0 < low < high:
            offers = self.ranges[key]
            if company not in offers or posted > offers[company][0]:
                offers[company] = posted, job['company'], low, high

    def context(self, job):
        key = market(job)
        company = company_slug(job.get('company'))
        result = {}
        current = posting_day(job.get('posted_at'))
        previous = [d for d in self.dates[key, company] if current and d < current]
        if previous:
            result['previous_listing'] = max(previous).isoformat()
        if job.get('salary') or job.get('snapshot', {}).get('pay') != 'Pay not listed':
            return result
        peers = [offer for employer, offer in self.ranges[key].items() if employer != company]
        if len(peers) >= 3:
            _, employers, lows, highs = zip(*peers)
            result['pay_estimate'] = dict(range=format_pay(median(lows), median(highs), None),
                                          employers=sorted(employers))
        return result
