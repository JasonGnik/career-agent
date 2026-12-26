"""Learn employer feeds from observed posting URLs and read their public listings."""
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from html import unescape
from urllib.parse import urlsplit

import httpx

from . import sources
from .posting_guard import clean_posting
from .ats_schema import parse_posting
from .discovery_targets import DEFAULT_BOARD_LIMIT, FORWARD_DEPLOYED
from .job_identity import SMARTRECRUITERS_HOST, SMARTRECRUITERS_PATH, canonical_posting, web_job_id
from .store import now

SLUG = re.compile(r'[a-zA-Z0-9_-]{1,80}')
SMART_PAGE_SIZE = 100
SMART_MAX_PAGES = 5


@dataclass(frozen=True)
class Board:
    ats: str
    board: str
    eu: bool = False

    @property
    def key(self):
        return self.ats, self.board.casefold(), self.eu

    @property
    def label(self):
        region = '/eu' if self.eu else ''
        return f'{self.ats}{region}/{self.board}'


def board_seed(value: str) -> str:
    if re.fullmatch(r'(greenhouse|ashby|lever):[A-Za-z0-9_-]{1,80}', value):
        return value
    board = posting_board(value)
    if board and not board.eu and board.ats in ('greenhouse', 'ashby', 'lever'):
        return f'{board.ats}:{board.board}'
    parsed = urlsplit(value)
    host = {'boards.greenhouse.io': 'greenhouse', 'job-boards.greenhouse.io': 'greenhouse',
            'jobs.lever.co': 'lever', 'jobs.ashbyhq.com': 'ashby'}.get(parsed.netloc.lower())
    token = parsed.path.removeprefix('/').removesuffix('/')
    if parsed.scheme == 'https' and host and SLUG.fullmatch(token):
        return f'{host}:{token}'
    raise ValueError('Paste a Greenhouse, Lever or Ashby board link.')


def posting_board(url):
    if not isinstance(url, str) or not url:
        return None
    try:
        parsed = urlsplit(url)
        if (parsed.scheme != 'https' or parsed.username is not None or parsed.password is not None
                or parsed.port not in (None, 443)):
            return None
    except ValueError:
        return None
    if parsed.hostname == SMARTRECRUITERS_HOST:
        match = SMARTRECRUITERS_PATH.fullmatch(parsed.path)
        return Board('smartrecruiters', match[1]) if match else None
    posting = parse_posting(url)
    if posting and SLUG.fullmatch(posting.board):
        return Board(posting.ats, posting.board, '.eu.' in posting.host)
    return None


def remember_boards(store, scope, urls):
    observations = {}
    for url in urls:
        board = posting_board(url)
        if board and board.key not in observations:
            source = urlsplit(url)._replace(query='', fragment='').geturl()
            observations[board.key] = (scope, board.ats, board.board, board.eu, now(), source)
    if observations:
        with store.db() as db:
            db.executemany("""INSERT INTO discovered_boards(scope,ats,board,eu,first_seen,source_posting)
                              VALUES (?,?,?,?,?,?) ON CONFLICT DO NOTHING""", observations.values())


def discovered_boards(store, scope, *, since=None):
    with store.db() as db:
        rows = db.execute("""SELECT ats,board,eu,first_seen,source_posting FROM discovered_boards
                             WHERE scope=? AND first_seen>=?
                             ORDER BY first_seen,ats,board,eu""", (scope, since or ''))
        return [dict(row) for row in rows]


def board_plan(store, scope, targets, domains=()):
    limit = targets.get('max_boards_per_run', DEFAULT_BOARD_LIMIT)
    planned = {}
    for ats, names in targets.get('boards', {}).items():
        for name in names:
            board = Board(ats, name)
            planned.setdefault(board.key, (board, 'configured'))
    for row in discovered_boards(store, scope):
        host = urlsplit(row['source_posting']).hostname
        if domains and not any(host == d.lower() or host.endswith('.' + d.lower()) for d in domains):
            continue
        board = Board(row['ats'], row['board'], bool(row['eu']))
        planned.setdefault(board.key, (board, 'discovered'))
    scanned = {r['id']: r['last_scanned'] for r in store.all(scope, 'board_scan')}
    # Give new discoveries a turn even when the configured list fills the entire limit.
    def priority(item):
        board, origin = item
        return scanned.get(board.label.casefold(), ''), origin == 'configured'
    return sorted(planned.values(), key=priority)[:limit]


def mark_scanned(store, scope, board):
    store.put(scope, 'board_scan', board.label.casefold(), {'last_scanned': now()})



def board_posted_at(ats, row):
    """Employer publication time when the public feed provides one. Lever uses createdAt (ms)."""
    if ats == 'lever':
        value = row.get('createdAt')
        if isinstance(value, (int, float)) and value > 0:
            seconds = value / 1000 if value > 10_000_000_000 else value
            return datetime.fromtimestamp(seconds, tz=timezone.utc).isoformat()
        return None
    value = row.get('publishedAt')
    return value.strip() if isinstance(value, str) and value.strip() else None


def parse_board(ats, board, body, *, eu=False):
    rows = body if ats == 'lever' else body['jobs']
    if not isinstance(rows, list):
        raise ValueError('Invalid board listing')
    jobs = []
    for row in rows:
        flagged = False
        if ats == 'lever':
            title, url = row['text'], row['hostedUrl']
            category = row.get('categories') or {}
            locations = category.get('allLocations') or [category.get('location') or 'Unknown']
            details = [row.get('descriptionPlain') or sources.plain(row.get('description') or '')]
            details.extend(f"{item['text']}\n{sources.plain(item['content'])}" for item in row.get('lists', []))
            if country := row.get('country'):
                locations = [*locations, country]
            employment = category.get('commitment')
            pay = row.get('salaryRange') or {}
            salary = None
            if pay.get('min') is not None and pay.get('max') is not None:
                salary = f"{pay.get('currency','')} {pay['min']}–{pay['max']} {pay.get('interval','')}".strip()
        else:
            if row.get('isListed') is False:
                continue
            title, url = row['title'], row['jobUrl']
            locations = [row.get('location') or 'Unknown']
            locations += [x['location'] for x in row.get('secondaryLocations', []) if x.get('location')]
            country = (row.get('address') or {}).get('postalAddress', {}).get('addressCountry')
            if country:
                locations[0] += ', ' + country
            description, flagged = clean_posting(row.get('descriptionHtml') or row.get('descriptionPlain') or '')
            details = [description]
            employment = row.get('employmentType')
            salary = (row.get('compensation') or {}).get('compensationTierSummary')
        posting = parse_posting(url)
        if (not posting or posting.ats != ats or posting.board.casefold() != board.casefold()
                or ('.eu.' in posting.host) != eu):
            continue
        jobs.append(dict(id=canonical_posting(url), title=title, company=board, url=url,
                         location='; '.join(locations), remote_status=sources.workplace_type(row),
                         **({'posting_flag': True} if flagged else {}), description='\n'.join(details)[:40_000], source=ats,
                         source_posted_at=board_posted_at(ats, row), employment_type=employment, salary=salary, last_checked_at=now()))
    return jobs


def read_board(ats, board, *, eu=False):
    if not SLUG.fullmatch(board):
        raise ValueError('Invalid board identifier')
    if ats == 'greenhouse':
        jobs, errors = sources.greenhouse([board], '', full_board=True, eu=eu)
        host = 'job-boards.eu.greenhouse.io' if eu else 'job-boards.greenhouse.io'
        for job in jobs:
            # Custom careers URLs can identify the same requisition as the hosted board URL.
            job['listed_url'] = job['url']
            job['url'] = f"https://{host}/{board}/jobs/{job['id'].rsplit(':', 1)[1]}"
            job['id'] = canonical_posting(job['url'])
            job['description'] = sources.plain(unescape(job['description']))
        return jobs, errors
    if ats == 'smartrecruiters':
        return read_smartrecruiters(board)
    if ats == 'ashby':
        endpoint = f'https://api.ashbyhq.com/posting-api/job-board/{board}?includeCompensation=true'
    elif ats == 'lever':
        host = 'api.eu.lever.co' if eu else 'api.lever.co'
        endpoint = f'https://{host}/v0/postings/{board}?mode=json'
    else:
        raise ValueError('Unknown ATS')
    try:
        return parse_board(ats, board, sources.public_feed(endpoint, max_bytes=40_000_000), eu=eu), []
    except httpx.HTTPStatusError as exc:
        reason = f'HTTP {exc.response.status_code}'
    except (httpx.HTTPError, KeyError, ValueError, AttributeError, TypeError) as exc:
        return [], [{'board': board, 'reason': 'Source unavailable or returned unsupported data',
                     'error_type': type(exc).__name__}]
    return [], [{'board': board, 'reason': reason}]


def words(text):
    tokens = re.findall(r'[a-z0-9]+', text.casefold())
    singulars = {'solutions': 'solution', 'engineers': 'engineer', 'engineering': 'engineer'}
    return {singulars.get(t, t) for t in tokens}


def matches(job, targets):
    title = words(job['title'])
    # AI is often in the department or posting body. Let the relevance judge decide that specialization.
    # Level qualifiers guide the query and judge. An employer can state seniority in the body.
    roles = ('forward deployed engineer' if role.casefold() == FORWARD_DEPLOYED else role for role in targets['roles'])
    if not any((words(role) - {'ai'} or {'ai'}) <= title for role in roles):
        return False
    if not targets['locations']:
        return True
    location = words(job['location'])
    for target in targets['locations']:
        requested = words(target)
        if 'remote' in requested:
            if 'remote' not in location and job.get('remote_status') != 'remote':
                continue
            if requested & {'us', 'usa'}:
                if location & {'us', 'usa'} or {'united', 'states'} <= location or 'u.s.' in job['location'].lower():
                    return True
            elif requested - {'remote'} <= location:
                return True
        elif requested <= location or (',' in target and words(target.split(',')[0]) <= location):
            return True
    return False


def smart_description(posting):
    sections = (posting.get('jobAd') or {}).get('sections') or {}
    return '\n'.join(sources.plain(section['text']) for section in sections.values()
                     if isinstance(section, dict) and isinstance(section.get('text'), str))[:40_000]


def smart_listing(board, row):
    job_id = str(row.get('id', ''))
    url = f'https://{SMARTRECRUITERS_HOST}/{board}/{job_id}'
    match = SMARTRECRUITERS_PATH.fullmatch(urlsplit(url).path)
    company = row.get('company') or {}
    if (not match or match[2] != job_id or not isinstance(row.get('name'), str)
            or (company.get('identifier') or board).casefold() != board.casefold()):
        return None
    published = row.get('postingUrl')
    if posting_board(published) and canonical_posting(published) == canonical_posting(url):
        url = published
    location = row.get('location') or {}
    workplace = str(location.get('typeOfRemote') or '').lower()
    if workplace not in ('remote', 'hybrid', 'onsite'):
        workplace = 'remote' if location.get('remote') is True else 'unknown'
    return dict(id=canonical_posting(url), url=url, source='smartrecruiters', title=row['name'],
                company=company.get('name') or board, description=smart_description(row),
                location=', '.join(location[k] for k in ('city', 'region', 'country') if location.get(k)) or 'Unknown',
                remote_status=workplace, source_posted_at=row.get('releasedDate'),
                last_checked_at=now(), availability='listed_at_source')


def read_smartrecruiters(board):
    endpoint = f'https://api.smartrecruiters.com/v1/companies/{board}/postings'
    jobs, errors = {}, []
    offset = 0
    try:
        for _ in range(SMART_MAX_PAGES):
            page = sources.public_feed(endpoint, params={'destination': 'PUBLIC', 'limit': SMART_PAGE_SIZE,
                                                        'offset': offset})
            rows = page['content']
            if not isinstance(rows, list) or page.get('offset', offset) != offset:
                raise ValueError('Invalid postings page')
            for row in rows[:SMART_PAGE_SIZE]:
                job = smart_listing(board, row)
                if job:
                    jobs[job['id']] = job
            offset += min(len(rows), SMART_PAGE_SIZE)
            if not rows or offset >= page['totalFound']:
                break
        else:
            errors.append({'board': board, 'reason': 'SmartRecruiters page limit reached; listing is partial'})
    except httpx.HTTPStatusError as exc:
        errors.append({'board': board, 'reason': f'HTTP {exc.response.status_code}'})
    except (httpx.HTTPError, KeyError, ValueError, AttributeError, TypeError):
        errors.append({'board': board, 'reason': 'Source unavailable or returned unsupported data'})
    return list(jobs.values()), errors


class SmartDetails:
    """The list API usually omits the posting body. Only read details for matched identities."""
    def __init__(self):
        self.reads = {}

    def populate(self, job):
        if job['source'] != 'smartrecruiters' or job['description']:
            return
        board = posting_board(job['url'])
        checked = self.reads.setdefault(board.key, {})
        key = job['id']
        if key not in checked and len(checked) < 20:
            job_id = key.rsplit(':', 1)[1]
            url = f'https://api.smartrecruiters.com/v1/companies/{board.board}/postings/{job_id}'
            checked[key] = ''
            try:
                detail = sources.public_feed(url)
                if (str(detail.get('id')) == job_id and
                        ((detail.get('company') or {}).get('identifier') or board.board).casefold() == board.board.casefold()):
                    checked[key] = smart_description(detail)
            except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
                pass
        job['description'] = checked.get(key, '')
        job['detail_status'] = ('read' if job['description'] else
                                'unavailable' if key in checked else 'board_detail_limit')


def discovered_leads(store, scope, run_id, prefs, locations, count):
    """First Opportunity search batch. Additional search calls can still consult the web."""
    targets = {'roles': [r.strip() for r in prefs['target_roles'].split(',')], 'locations': locations,
               'max_boards_per_run': prefs.get('max_boards_per_run', DEFAULT_BOARD_LIMIT)}
    jobs, failures = [], []
    details = SmartDetails()
    for board, _ in board_plan(store, scope, targets, prefs.get('source_domains', ())):
        listings, errors = read_board(board.ats, board.board, eu=board.eu)
        failures.extend(errors)
        mark_scanned(store, scope, board)
        matched = [j for j in listings if matches(j, targets)]
        store.event(scope, run_id, 'board_read', {'source': board.label, 'origin': 'discovered',
                    'listed': len(listings), 'matched': len(matched), 'errors': errors})
        for job in matched[:count - len(jobs)]:
            details.populate(job)
            jobs.append({**job, 'id': web_job_id(job['url'])})
        if len(jobs) >= count:
            break
    return jobs, failures
