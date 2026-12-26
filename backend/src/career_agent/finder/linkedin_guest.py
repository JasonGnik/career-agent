"""Low-volume public guest search. The adapter instance and its limits belong to one run."""
import re
from html import escape
from html.parser import HTMLParser
from threading import Lock
from time import monotonic, sleep

import httpx

from ..posting_guard import VOID, clean_posting
from ..profile_projection import country_name
from .backlog import SEEN
from .titles import role_matcher
from .criteria import JobRecord
from .job_key import employer_name
from .options import metro_groups
from .public_search import feed_result, read_public

BASE = 'https://www.linkedin.com/jobs-guest/jobs/api/'
FIELDS = {'top-card-layout__title': 'title', 'base-search-card__title': 'title',
          'base-search-card__subtitle': 'company', 'topcard__org-name-link': 'company',
          'job-search-card__location': 'location', 'topcard__flavor--bullet': 'location',
          'description__text': 'description', 'show-more-less-html__markup': 'description_body'}


class GuestHTML(HTMLParser):
    """Read only the fields within the guest card/detail markup; ignore all links."""
    def __init__(self, *, detail_page=False):
        super().__init__()
        self.detail_page = detail_page
        self.cards = []
        self.detail = {}
        self.stack = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        record = self.stack[-1][1] if self.stack else self.detail
        if not self.detail_page and (match := re.fullmatch(r'urn:li:jobPosting:(\d+)', attrs.get('data-entity-urn') or '')):
            record = {'id': match[1]}
            self.cards.append(record)
        if tag == 'time' and attrs.get('datetime'):
            record['posted_at'] = attrs['datetime']
        field = next((FIELDS[c] for c in (attrs.get('class') or '').split() if c in FIELDS), None)
        # Preserve the original nested markup for the posting guard, including hidden elements.
        self.append(self.get_starttag_text(), markup=True)
        if tag not in VOID:
            self.stack.append((tag, record, field))

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break
        self.append(f'</{tag}>', markup=True)

    def append(self, text, *, markup):
        for _, record, field in self.stack:
            if field and (not markup or field.startswith('description')):
                record.setdefault(field, []).append(text)

    def handle_data(self, data):
        self.append(escape(data), markup=False)


def guest_fields(record):
    result = {}
    flagged = False
    for field in ('title', 'company', 'location', 'description'):
        parts = (record.get('description_body') if field == 'description' else None) or record.get(field) or []
        value, warning = clean_posting(''.join(parts))
        result[field] = value.strip()
        flagged |= warning
    return {**result, 'posting_flag': flagged}


class LinkedInGuest:
    route = 'linkedin_guest_search'

    def __init__(self, *, delay=1.5, transport=None):
        self.delay, self.transport = delay, transport
        self.lock = Lock()
        self.next_request = 0.
        self.searches = 0
        self.detail_ids = set()
        self.unavailable = False

    def read(self, budget, *, params=None, job_id=None):
        # All branches share this gate. Waiters recheck the run stop before issuing a GET.
        with self.lock:
            if self.unavailable:
                budget.end_reason = 'guest source unavailable'
                return None
            if job_id and job_id in self.detail_ids:
                return None
            if (not job_id and self.searches >= 8) or len(self.detail_ids) >= 20:
                budget.end_reason = 'guest request limit'
                return None
            remaining = self.next_request - monotonic()
            if remaining > 0:
                sleep(remaining)
            if budget.stopped():
                return None
            if job_id:
                self.detail_ids.add(job_id)
                path = 'jobPosting/' + job_id
            else:
                self.searches += 1
                budget.event('search')
                path = 'seeMoreJobPostings/search'
            try:
                return read_public(BASE + path, params, transport=self.transport).decode('utf-8', 'replace')
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in (429, 999, 401, 403):
                    self.unavailable = True
                raise
            finally:
                self.next_request = monotonic() + self.delay

    def search(self, query, criteria, budget):
        relevant = role_matcher(criteria, query)
        local = criteria.local_workplace if criteria.local_workplace is not None else ['On-site', 'Hybrid']
        # Query remote hiring regions separately from city-based openings. A guest card
        # may say only "United States"; a remote-only source facet supplies the missing mode.
        searches = []
        if criteria.remote_ok:
            searches.extend((country_name(r), '2') for r in criteria.remote_regions or ['Remote'])
        if local:
            modes = ','.join({'On-site': '1', 'Hybrid': '3'}[v] for v in local)
            cities = ['Worldwide'] if criteria.anywhere else [group[0] for group in metro_groups(criteria.locations)]
            searches[1:1] = [(place, modes) for place in cities]
        params = {'keywords': query}
        if criteria.posted_within_days:
            params['f_TPR'] = 'r' + str(criteria.posted_within_days * 86400)
        for page in range(min(max(2, len(searches)), budget.searches)):
            if budget.stopped():
                return
            if not searches:
                return
            place, mode = searches[page % len(searches)]
            try:
                html = self.read(budget, params={**params, 'location': place, 'f_WT': mode,
                                                 'start': 0 if page < len(searches) else 10})
                if html is None:
                    return
                parser = GuestHTML()
                parser.feed(html)
                parser.close()
                if not parser.cards:
                    raise ValueError('No readable guest listings')
                cards = [(row, guest_fields(row)) for row in parser.cards[:10]]
                matches = [(row, fields) for row, fields in cards if fields['title'] and relevant(fields['title'])]
                feed_result(budget, 'linkedin/search', len(cards), len(matches), off_title=sum(bool(fields['title']) for _, fields in cards) - len(matches))
            except (httpx.HTTPError, ValueError, AssertionError) as exc:
                feed_result(budget, 'linkedin/search', 0, 0, exc)
                budget.end_reason = 'guest search unavailable'
                return
            for row, card in matches:
                if budget.stopped():
                    return
                job_id = row['id']
                board = 'linkedin/' + job_id
                try:
                    html = self.read(budget, job_id=job_id)
                    if html is None:
                        if budget.end_reason or budget.stopped():
                            return
                        budget.event('dedupe_skip', reason=SEEN, company=card['company'], job_title=card['title'])
                        continue
                    detail = GuestHTML(detail_page=True)
                    detail.feed(html)
                    detail.close()
                    fields = guest_fields(detail.detail)
                    if not fields['description']:
                        raise ValueError('Missing guest description')
                except (httpx.HTTPError, ValueError, AssertionError) as exc:
                    feed_result(budget, board, 0, 0, exc)
                    budget.event('filter_reject', reason='guest detail unavailable', company=card['company'], job_title=card['title'])
                    continue
                if not relevant(fields['title'] or card['title'], fields['description']):
                    continue
                yield JobRecord(employer_name(fields['company'], card['company']), fields['title'] or card['title'],
                                fields['location'] or card['location'], 'https://www.linkedin.com/jobs/view/' + job_id,
                                row.get('posted_at'), fields['description'], self.route, board,
                                remote_status={'2': 'remote', '1': 'onsite', '3': 'hybrid'}.get(mode, 'unknown'),
                                detail_verified=True, posting_flag=fields['posting_flag'] or card['posting_flag'], provider_id='linkedin:' + job_id)
            if len(cards) < 10 and page + 1 >= len(searches):
                return
