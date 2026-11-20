"""Read-only LinkedIn jobs adapter for Career Agent's dedicated Chrome session.

One cross-process lock, persistent milestone limits, and sticky challenge stops.
There are no arbitrary clicks, form actions, credential reads, or stealth methods.
The dedicated browser runs headlessly for background work. Normal hit-target
checks stay enabled; browser automation never brings a window to the foreground.
"""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import time
from datetime import datetime, timezone
from urllib.parse import urlencode, urlsplit, parse_qsl

from .postings import inspect_posting
from .search_policy import linkedin_host, posting_identity
from .store import now

MAX_SEARCHES = 4
MAX_POSTING_READS = 16
MIN_SPACING_SECONDS = 5
EXTRACTOR_VERSION = 10
MIN_TRUSTED_EXTRACTOR_VERSION = 9
SEARCH_EXTRACTOR_VERSION = 3
ENDPOINT = 'http://127.0.0.1:9223'
SEARCH_TTL_SECONDS = 3600
POSTING_TTL_SECONDS = 86400
BATCH_SIZE = 10


class BrowserStop(RuntimeError):
    def __init__(self, message, reason='browser_blocked'):
        super().__init__(message)
        self.reason = reason


class BrowserTransient(ValueError):
    """A bounded read/search failure; never treated as verified source evidence."""


def _root(store):
    return store.app_path.parent / 'browser'


def _read_state(root):
    path = root / 'actions.json'
    if path.exists():
        state = json.loads(path.read_text())
        valid = isinstance(state, dict) and state.get('version') == 1
        if valid:
            valid = (all(type(state.get(key)) is int and state[key] >= 0 for key in ('searches', 'posting_reads'))
                     and isinstance(state.get('last_action_at'), (float, int))
                     and math.isfinite(state['last_action_at'])
                     and all(isinstance(state.get(key), dict) for key in ('search_cache', 'observed', 'page_cache'))
                     and (state.get('blocked') is None or isinstance(state['blocked'], str)))
        if valid and 'allowance' in state:
            limits = state['allowance']
            valid = isinstance(limits, dict) and all(type(limits.get(k)) is int and limits[k] >= state[c] for k, c in (('search_limit', 'searches'), ('posting_read_limit', 'posting_reads')))
        if not valid:
            raise BrowserStop('Browser action ledger is invalid; manual review required')
        return state
    return {'version': 1, 'searches': 0, 'posting_reads': 0, 'last_action_at': 0,
            'blocked': None, 'search_cache': {}, 'observed': {}, 'page_cache': {}}


def _save_state(root, state):
    temp = root / 'actions.tmp'
    temp.write_text(json.dumps(state))
    temp.chmod(0o600)
    temp.replace(root / 'actions.json')


@contextmanager
def _locked(store):
    root = _root(store)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (root / 'actions.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise BrowserStop('Browser worker is busy; no parallel browser action started', 'browser_busy') from None
        yield root, _read_state(root)


def allowance(state):
    return state.get('allowance', {'search_limit': MAX_SEARCHES, 'posting_read_limit': MAX_POSTING_READS})


def authorize_allowance(store, *, search_limit, posting_read_limit, reason):
    """Explicit engineering authorization; monotonic lifetime ceilings, never resets usage."""
    if any(type(n) is not int or n < 0 for n in (search_limit, posting_read_limit)) or not isinstance(reason, str) or not reason.strip():
        raise ValueError('Finite integer limits and a recorded authorization reason are required')
    with _locked(store) as (root, state):
        previous = allowance(state)
        if search_limit < max(state['searches'], previous['search_limit']) or posting_read_limit < max(state['posting_reads'], previous['posting_read_limit']):
            raise ValueError('Allowance changes cannot erase history or lower existing ceilings')
        updated = {'search_limit': search_limit, 'posting_read_limit': posting_read_limit}
        state.setdefault('allowance_history', []).append({'previous': previous, 'updated': updated, 'reason': reason.strip(), 'authorized_at': now()})
        state['allowance'] = updated
        _save_state(root, state)
        return {**updated, 'searches_used': state['searches'], 'posting_reads_used': state['posting_reads'], 'blocked': state['blocked']}


def fresh(row, seconds):
    try:
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(row.get('observed_at', row.get('fetched_at', '')))).total_seconds()
        return 0 <= age <= seconds
    except (ValueError, TypeError):
        return False


def criteria_key(prefs):
    # Location-specific URLs distinguish searches; evidence belongs to the whole set.
    if prefs.get('locations') is not None:
        prefs = {k: v for k, v in prefs.items() if k != 'location'}
    return hashlib.sha256(json.dumps(prefs, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def _process_args(pid):
    return subprocess.run(['ps', '-p', str(pid), '-o', 'command='], capture_output=True, text=True, check=True).stdout


def _connection(root):
    path = root / 'connection.json'
    if not path.is_file():
        raise BrowserStop('Open the dedicated Career Agent browser and sign in manually', 'browser_not_ready')
    try:
        connection = json.loads(path.read_text())
        profile = (root / 'profile').resolve()
        if (connection.get('endpoint') != ENDPOINT or connection.get('purpose') != 'career-agent-only'
                or Path(connection.get('profile', '')).resolve() != profile
                or type(connection.get('pid')) is not int or connection['pid'] <= 0):
            raise ValueError('Unexpected connection metadata')
        os.kill(connection['pid'], 0)
        command = _process_args(connection['pid'])
        if not re.search(r'(?:^|\s)--user-data-dir=' + re.escape(str(profile)) + r'(?:\s|$)', command) or not re.search(r'(?:^|\s)--remote-debugging-port=9223(?:\s|$)', command):
            raise ValueError('Connection does not belong to the dedicated profile')
        return connection
    except (ValueError, OSError, subprocess.SubprocessError):
        raise BrowserStop('Dedicated browser connection is invalid or stale; reopen it manually', 'browser_not_ready') from None


def browser_status(store):
    """Local metadata only; never contacts Chrome, LinkedIn, cookies, or credentials."""
    root = _root(store)
    try:
        state = _read_state(root)
        try:
            _connection(root)
            connected = True
        except BrowserStop:
            connected = False
        return {'configured': connected, 'blocked': state['blocked'],
                'searches_used': state['searches'], 'search_limit': allowance(state)['search_limit'],
                'posting_reads_used': state['posting_reads'], 'posting_read_limit': allowance(state)['posting_read_limit'],
                'minimum_spacing_seconds': MIN_SPACING_SECONDS,
                'cached_leads_count': len(state['observed']),
                'cached_readable_count': sum(p.get('read_status') == 'page_checked' and not _cache_refresh_reason(p) for p in state['page_cache'].values()),
                'login_status': 'Checked only when a controlled job action runs',
                'profile': str(root / 'profile')}
    except (ValueError, OSError, BrowserStop):
        return {'configured': False, 'blocked': 'Browser action ledger could not be read'}


def _cache_refresh_reason(page):
    if page and not fresh(page, POSTING_TTL_SECONDS):
        return 'Posting observation expired or has no trustworthy timestamp'
    if not page or page.get('extractor_version', 0) >= EXTRACTOR_VERSION:
        return None
    if page.get('extractor_version', 0) < MIN_TRUSTED_EXTRACTOR_VERSION:
        return 'Source-isolation parser updated; earlier posting evidence requires a new inspection'
    if page.get('read_status') == 'unreadable':
        return 'Observed-header title parser updated; retry previously unreadable posting'
    return None


def cached_leads(store, prefs=None):
    """Fresh observations for these criteria; no global first-N history replay."""
    with _locked(store) as (root, state):
        rows = []
        for row in sorted(state['observed'].values(), key=lambda r: r.get('observed_at', ''), reverse=True):
            if prefs is not None and row.get('criteria_key') != criteria_key(prefs): continue
            if not fresh(row, SEARCH_TTL_SECONDS): continue
            page = state['page_cache'].get(row['id'], {})
            rows.append({**row, 'cached_read_status': page.get('read_status', 'not_read') if fresh(page, POSTING_TTL_SECONDS) and not _cache_refresh_reason(page) else 'stale',
                         'needs_refresh': bool(_cache_refresh_reason(page))})
            if len(rows) >= 60: break
        return rows


def enrich_posting_snapshot(snapshot, lead):
    """Semantic fallback for LinkedIn layouts without stable CSS classes.

    Only supplied job-surface text is considered. The description stops before
    company/recommendation/application-assistance sections, never reading a body.
    """
    lines = [line.strip() for line in snapshot.get('surface_text', '').splitlines() if line.strip()]
    start = next((i for i, line in enumerate(lines) if re.fullmatch(r'about (?:the|this) job', line, re.I)), None)
    header = lines[:start] if start is not None else []
    description = snapshot.get('description', '')
    if not description and start is not None:
        stop = next((i for i in range(start+1, len(lines)) if re.match(
            r'(?i)^(?:set (?:an? )?alert(?: for similar jobs)?|unlock hiring|about (?:the )?company|more jobs|similar jobs|people also viewed|job search faster|see how you compare|meet the hiring team)\b', lines[i])), len(lines))
        description = '\n'.join(lines[start+1:stop])[:14000]
    links = snapshot.get('company_links', [])
    company, company_url = None, None
    for link in links:
        parsed = urlsplit(link.get('url', ''))
        if parsed.scheme != 'https' or not linkedin_host(parsed.hostname or '') or not parsed.path.startswith('/company/'):
            continue
        observed_name = next((link.get(key, '').strip() for key in ('name', 'labelledby', 'image_alt', 'title') if link.get(key, '').strip()), '')
        name = re.sub(r'(?i)^company(?:,\s*|\s+)', '', observed_name).strip().rstrip('.')
        if name:
            company, company_url = name[:200], link['url']
            break
    location = next((line.split('·', 1)[0].strip() for line in header
                     if '·' in line and re.search(r'(?i)ago|applicants|reposted|promoted', line)), None)
    remote_status = next(({'remote': 'remote', 'hybrid': 'hybrid', 'on-site': 'onsite', 'onsite': 'onsite'}[line.casefold()]
                          for line in header if line.casefold() in {'remote', 'hybrid', 'on-site', 'onsite'}), None)
    employment = next(({'full-time': 'full_time', 'part-time': 'part_time', 'contract': 'contract', 'temporary': 'temporary', 'internship': 'internship'}[line.casefold()]
                       for line in header if line.casefold() in {'full-time', 'part-time', 'contract', 'temporary', 'internship'}), None)
    closure = snapshot.get('closure_text', '') or '\n'.join(line for line in header if re.search(
        r'(?i)no longer accepting applications|this job (?:was|has been) removed|(?:job|position) (?:has expired|is no longer available|has been filled)', line))
    # A salary/workplace badge can link back to the posting too. Only accept the
    # previously observed card title when it is actually visible in this header.
    # Legacy pages with direct description extraction may expose an explicit
    # heading instead of surface_text; that heading is also observed evidence.
    wanted = observed_title(lead.get('title', ''))
    visible = [observed_title(line) for line in header]
    if urlsplit(snapshot.get('url', '')).path.startswith('/jobs/search') and snapshot.get('detail_scope_isolated') is False:
        # The main search surface contains other cards too; their titles cannot
        # establish the selected posting's header identity.
        visible = []
    explicit_heading = observed_title(snapshot.get('title', ''))
    title = wanted if wanted and (any(_same_title(line, wanted) for line in visible) or
        (not snapshot.get('surface_text') and _same_title(explicit_heading, wanted))) else ''
    metadata = {**lead, 'title': title[:300]}
    if company: metadata.update(company=company, company_url=company_url)
    if location: metadata['location'] = location[:300]
    if remote_status: metadata['remote_status'] = remote_status
    if employment: metadata['employment_type'] = employment
    observed_header = [title, company, location, remote_status, employment]
    text = '\n\n'.join(filter(None, observed_header + [description, closure])) if description or closure else snapshot.get('posting_text', '')
    return metadata, {**snapshot, 'title': title, 'description': description, 'closure_text': closure, 'posting_text': text}


def search_url(query, prefs):
    from .filters import required
    if not isinstance(query, str) or not 1 <= len(query.strip()) <= 300:
        raise ValueError('Search query must have 1–300 characters')
    params = {'keywords': query.strip()}
    if prefs.get('location') and required(prefs, 'location'): params['location'] = prefs['location']
    # LinkedIn's own search filters, not natural-language keyword stuffing.
    workplace = (['remote'] if prefs.get('remote') == 'required' else prefs.get('workplace_types', [])) if required(prefs, 'workplace_types') else []
    mappings = [('f_WT', workplace, {'onsite': '1', 'remote': '2', 'hybrid': '3'}),
                ('f_E', prefs.get('experience_levels', []) if required(prefs, 'experience_levels') else [], {'internship': '1', 'entry': '2', 'associate': '3', 'mid_senior': '4', 'director': '5', 'executive': '6'}),
                ('f_JT', prefs.get('employment_types', []) if required(prefs, 'employment_types') else [], {'full_time': 'F', 'part_time': 'P', 'contract': 'C', 'temporary': 'T', 'internship': 'I'})]
    for key, selected, mapping in mappings:
        values = [mapping[x] for x in selected if x in mapping]
        if values: params[key] = ','.join(values)
    if prefs.get('posted_within_days') and required(prefs, 'posted_within_days'):
        params['f_TPR'] = 'r' + str(int(prefs['posted_within_days']) * 86400)
    if prefs.get('radius_miles') is not None and required(prefs, 'location'): params['distance'] = str(prefs['radius_miles'])
    return 'https://www.linkedin.com/jobs/search/?' + urlencode(params)


def _posting_url(url):
    try:
        parsed = urlsplit(url)
        return (parsed.scheme == 'https' and linkedin_host((parsed.hostname or '').lower())
                and parsed.username is None and parsed.password is None and parsed.port in (None, 443)
                and posting_identity(url) is not None)
    except ValueError:
        return False


def challenge_reason(snapshot):
    path = urlsplit(snapshot.get('url', '')).path.lower()
    if any(part in path for part in ('/checkpoint', '/challenge', '/authwall')):
        return 'LinkedIn access challenge; pause for manual review'
    if path.startswith(('/login', '/uas/login', '/signup')) or snapshot.get('login_form'):
        return 'LinkedIn sign-in is required; pause for manual login'
    if snapshot.get('challenge_visible'):
        return 'LinkedIn security challenge; pause for manual review'
    notices = snapshot.get('notices', '')
    if re.search(r'(?i)verify (?:you are|you.re) human|security verification|unusual activity|temporarily restricted|too many requests|automated activity|access denied', notices):
        return 'LinkedIn warning or rate limit; pause for manual review'
    return None


def observed_title(value):
    """Remove only LinkedIn's observed badge and duplicate accessibility label."""
    lines = [re.sub(r'(?i)\s*\(Verified job\)\s*$', '', line).strip() for line in str(value).splitlines() if line.strip()]
    if lines and all(line == lines[0] for line in lines): return lines[0]
    return ' '.join(lines)


def parse_search_snapshot(snapshot):
    """Use observed hrefs or canonical URLs derived from exact observed card IDs."""
    rows, seen = [], set()
    for card in snapshot.get('cards', [])[:50]:
        url = card.get('url', '')
        observed_card_id = None
        if card.get('componentkey'):
            match = re.fullmatch(r'job-card-component-ref-(\d{5,})', str(card['componentkey']))
            if not match or card.get('role') != 'button': continue
            observed_card_id = match[1]
            url = f'https://www.linkedin.com/jobs/view/{observed_card_id}/'
        if not _posting_url(url): continue
        identity = posting_identity(url)
        title = observed_title(card.get('title', ''))
        if not title or identity in seen: continue
        seen.add(identity)
        content = str(card.get('text', ''))[:4000]
        location = str(card.get('location', '')).strip() or 'Unknown'
        workplace = 'remote' if re.search(r'(?i)\bremote\b', location) else 'hybrid' if re.search(r'(?i)\bhybrid\b', location) else 'unknown'
        rows.append({'id': 'web:' + hashlib.sha256(identity.encode()).hexdigest()[:24],
            'url': url, 'title': title[:300], 'company': str(card.get('company', '')).strip()[:200] or 'Unknown',
            'location': location[:300], 'remote_status': workplace, 'content': content,
            'source': 'linkedin_browser', 'read_status': 'not_read', 'observed_at': now(), 'search_url': snapshot.get('url', ''),
            'native_filter_application': 'unconfirmed',
            'url_provenance': 'observed_card_id' if observed_card_id else 'observed_href',
            **({'observed_card_id': observed_card_id, 'observed_componentkey': card['componentkey']} if observed_card_id else {}),
            **({'native_filter_application': 'unconfirmed'} if urlsplit(snapshot.get('url', '')).path.rstrip('/') == '/jobs/search-results' else {})})
        if len(rows) == 50: break
    return rows


# All DOM reads are limited to the job surface and login/challenge indicators.
# Messaging panels, cookies, credentials, storage, and network payloads are never read.
SEARCH_SCOPE_JS = r'''
 const main = document.querySelector('[aria-label="Primary content" i]') || document.querySelector('main, [role="main"]');
 const resultSelectors = ['.jobs-search-results-list', '.jobs-search-results-list__list', '.scaffold-layout__list', '[aria-label*="Search results" i]', '[role="list"][aria-label*="job" i]'];
 const resultSelector = resultSelectors.find(selector => main?.querySelector(selector));
 const resultScope = resultSelector ? main.querySelector(resultSelector) : main;
 const jobLinks = [...(resultScope?.querySelectorAll('a[href*="/jobs/"]') || [])].filter(link =>
   !link.closest('.jobs-details__main-content, .jobs-search__job-details--container, .job-view-layout, .msg-overlay-list-bubble, [aria-label*="Messaging" i]'));
 const postingLinks = jobLinks.filter(link => { try { return /^\/jobs\/view\/(?:[^/]*-)?\d{5,}\/?$/.test(new URL(link.href).pathname); } catch { return false; } });
 const componentCards = [...(resultScope?.querySelectorAll('div[role="button"][componentkey]') || [])].filter(card =>
   /^job-card-component-ref-\d{5,}$/.test(card.getAttribute('componentkey') || '') &&
   !card.closest('.jobs-details__main-content, .jobs-search__job-details--container, .job-view-layout, .msg-overlay-list-bubble, [aria-label*="Messaging" i]'));
 const observedIds = [...new Set([...postingLinks.map(link => new URL(link.href).pathname.match(/(?:\/|-)(\d{5,})\/?$/)[1]),
   ...componentCards.map(card => card.getAttribute('componentkey').match(/(\d{5,})$/)[1])])];
'''
SNAPSHOT_JS = '() => {' + SEARCH_SCOPE_JS + r'''
 const visible = el => !!el && !!(el.offsetWidth || el.offsetHeight || el.getClientRects?.().length);
 const text = (root, selectors) => { for (const selector of selectors) { const el = root?.querySelector(selector); if (el?.innerText?.trim()) return el.innerText.trim(); } return ''; };
 const cleanTitle = value => { const lines = (value || '').split('\n').map(line => line.replace(/\s*\(Verified job\)\s*$/i, '').trim()).filter(Boolean); return lines.length && lines.every(line => line === lines[0]) ? lines[0] : lines.join(' '); };
 const cards = postingLinks.slice(0, 100).map(link => {
   const card = link.closest('[data-job-id], [data-occludable-job-id], li, .base-card') || link;
   return {url: link.href, title: text(link, ['strong', '.job-card-list__title']) || link.innerText?.trim() || link.getAttribute('aria-label') || '',
     company: text(card, ['.job-card-container__primary-description', '.artdeco-entity-lockup__subtitle', '.base-search-card__subtitle']),
     location: text(card, ['.job-card-container__metadata-wrapper', '.artdeco-entity-lockup__caption', '.job-search-card__location']), text: card.innerText?.slice(0, 4000) || ''};
 });
 const buttonCards = componentCards.slice(0, 100).map(card => {const lines=(card.innerText || '').split('\n').map(line=>line.trim()).filter(Boolean);
   const title = cleanTitle(lines[0]);
   if (lines.length > 1 && cleanTitle(lines[1]) === title) lines.splice(1, 1);
   return {componentkey: card.getAttribute('componentkey'), role: card.getAttribute('role'), title, company: lines[1] || '', location: lines[2] || '', text:(card.innerText || '').slice(0,4000)};});
 const search_diagnostics = {container: {selector: resultSelector || 'primary-content/main fallback', tag: resultScope?.tagName || null, role: resultScope?.getAttribute('role') || null},
   job_link_count: jobLinks.length, posting_link_count: postingLinks.length, component_card_count: componentCards.length, observed_posting_ids: observedIds.slice(0, 100),
   component_samples: buttonCards.slice(0,20),
   samples: jobLinks.slice(0, 20).map(link => { const card = link.closest('[data-job-id], [data-occludable-job-id], li, .base-card') || link;
     return {href: link.href.length <= 3000 ? link.href : null, href_omitted: link.href.length > 3000,
       title: (link.getAttribute('aria-label') || link.innerText || '').trim().slice(0, 160),
       card: {tag: card.tagName, role: card.getAttribute('role'), class: String(card.className || '').slice(0, 200),
         data_job_id: card.getAttribute('data-job-id'), data_occludable_job_id: card.getAttribute('data-occludable-job-id')}}; })};
 const urlJobId = new URL(location.href).searchParams.get('currentJobId') || new URL(location.href).pathname.match(/^\/jobs\/view\/(?:[^/?]*-)?(\d{5,})\/?$/)?.[1] || null;
 // Modern LinkedIn uses a linked paragraph for the selected title. Find its
 // semantic container without depending on generated classes or scanning cards.
 const detailTitleLink = [...(main?.querySelectorAll('a[href*="/jobs/view/"]') || [])].find(link =>
   urlJobId && link.href?.match(/\/jobs\/view\/(?:[^/?]*-)?(\d{5,})/)?.[1] === urlJobId &&
   !link.closest('div[role="button"][componentkey^="job-card-component-ref-"], [data-occludable-job-id], .jobs-search-results-list, .scaffold-layout__list'));
 let semanticDetails = null;
 for (let ancestor = detailTitleLink?.parentElement, depth = 0; ancestor && ancestor !== main && depth < 12; ancestor = ancestor.parentElement, depth++) {
   const hasAbout = [...ancestor.querySelectorAll('h1,h2,h3,h4,[role="heading"]')].some(el => /^about (?:the|this) job$/i.test(el.innerText?.trim() || ''));
   if (hasAbout && !ancestor.querySelector('div[role="button"][componentkey^="job-card-component-ref-"]')) { semanticDetails = ancestor; break; }
 }
 const details = main?.querySelector('.jobs-details__main-content, .jobs-search__job-details--container, .job-view-layout, [aria-label="Job details" i]') || semanticDetails || main;
 const description = text(details, ['.jobs-description-content__text', '.jobs-box__html-content', '.show-more-less-html__markup', '.description__text']);
 // A self-link locates the detail scope but cannot identify its title. The reader
 // verifies the observed card title against this scope's visible header text.
 const title = cleanTitle(text(details, ['.job-details-jobs-unified-top-card__job-title', '.jobs-unified-top-card__job-title', '.top-card-layout__title', 'h1']));
 const top = text(details, ['.job-details-jobs-unified-top-card__primary-description-container', '.jobs-unified-top-card__primary-description', '.topcard__flavor--bullet']);
 const criteria = text(details, ['.description__job-criteria-list', '.jobs-description-details']);
 const aboutHeading = [...(details?.querySelectorAll('h1,h2,h3,h4,[role="heading"]') || [])].find(el => /^about (?:the|this) job$/i.test(el.innerText?.trim() || ''));
 const company_links = [...(details?.querySelectorAll('a[href*="/company/"]') || [])]
   .filter(link => !aboutHeading || !!(aboutHeading.compareDocumentPosition(link) & Node.DOCUMENT_POSITION_PRECEDING))
   .slice(0, 12).map(link => ({url: link.href, name: link.getAttribute('aria-label') || link.innerText?.trim() || '',
      labelledby: (link.getAttribute('aria-labelledby') || '').split(/\s+/).map(id => document.getElementById(id)?.innerText || '').join(' ').trim(),
      image_alt: link.querySelector('img[alt]')?.getAttribute('alt') || '', title: link.getAttribute('title') || ''}));
 const topCard = details?.querySelector('.job-details-jobs-unified-top-card__container--two-pane, .job-details-jobs-unified-top-card, .jobs-unified-top-card, .top-card-layout, .topcard');
 const closurePattern = /no longer accepting applications|this job (?:was|has been) removed|(?:job|position) (?:has expired|is no longer available|has been filled)/i;
 // A selected job's closure badge is often outside its description. Do not scan
 // the result list or recommendation cards for closure evidence about this job.
 const closure_text = (topCard?.innerText || '').split('\n').filter(line => closurePattern.test(line)).join('\n').slice(0, 1000);
 const selectedLink = [...(details?.querySelectorAll('a[href*="/jobs/view/"]') || [])].find(link => !link.closest('.jobs-search-results-list, .scaffold-layout__list'));
 const selectedNode = details !== main ? details?.querySelector('[data-job-id], [data-entity-urn*="jobPosting:"]') : null;
 const selected_id = (selectedNode?.getAttribute('data-job-id') || selectedNode?.getAttribute('data-entity-urn')?.match(/jobPosting:(\d{5,})/)?.[1] || (details !== main ? selectedLink?.href?.match(/\/jobs\/view\/(?:[^/?]*-)?(\d{5,})/)?.[1] : null) || urlJobId);
 const nextButton = [...(main?.querySelectorAll('button') || [])].find(el => visible(el) && !el.disabled && el.getAttribute('aria-disabled') !== 'true' && /^next(?: page)?$/i.test((el.getAttribute('aria-label') || el.innerText || '').trim()));
 const nextLink = [...(resultScope?.querySelectorAll('a[rel="next"]') || [])].find(el => visible(el) && el.getAttribute('rel') === 'next');
 const next_control = nextButton ? {kind:'button', label:(nextButton.getAttribute('aria-label') || nextButton.innerText).trim()} : nextLink ? {kind:'link', url:nextLink.href} : null;
 return {url: location.href, selected_job_id: selected_id, detail_scope_isolated: details !== main, next_control, cards: [...buttonCards,...cards], search_diagnostics, title, description, closure_text, company_links, surface_text: details?.innerText?.slice(0, 70000) || '', posting_text: [title, top, description, criteria].filter(Boolean).join('\n\n'),
   has_job_surface: !!main, login_form: visible(document.querySelector('input[type="password"]')) && !description && !cards.length,
   challenge_visible: [...document.querySelectorAll('iframe[src*="captcha"], #captcha, .g-recaptcha, [id*="captcha-internal"]')].some(visible),
   notices: [...document.querySelectorAll('h1, [role="alert"], .artdeco-toast-item__message')].filter(visible).map(el => el.innerText).join('\n').slice(0, 2000)};
}'''


@contextmanager
def _browser_page(connection, *, require_existing=False):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as playwright:
        browser = playwright.chromium.connect_over_cdp(connection['endpoint'], timeout=10000, no_defaults=True)
        if not browser.contexts:
            raise BrowserStop('Dedicated browser has no session context', 'browser_not_ready')
        context = browser.contexts[0]
        page = next((p for p in context.pages if p.url.startswith('https://www.linkedin.com/jobs/')), None)
        if page is None:
            if require_existing: raise BrowserStop('No existing LinkedIn jobs tab to capture', 'browser_not_ready')
            page = context.new_page()
        # A background tab in headless Chrome can suspend animation frames,
        # preventing Playwright's ordinary stability checks from completing.
        # Activate only a verified headless process: this creates no OS window.
        if '--headless' in _process_args(connection['pid']):
            page.bring_to_front()
        yield page
        # Do not close the user's dedicated Chrome window. Stopping this Playwright
        # connection disconnects the transport without issuing Browser.close.


STOP_READY_JS = r"""document.querySelector('input[type="password"], iframe[src*="captcha"], #captcha') || /checkpoint|challenge|authwall|\/login/.test(location.pathname)"""
SEARCH_READY_JS = '() => {' + SEARCH_SCOPE_JS + r'''return {ids: observedIds,
 empty: /no matching jobs|no results found|no jobs found/i.test(resultScope?.innerText || ''),
 stop: !!(''' + STOP_READY_JS + ')}; }'


def _wait_search_stable(page):
    """Wait for a stable result batch, not the selected posting's first link.

    Polls read-only counts under the existing worker lock. No clicks, scrolling,
    new navigation, or persistent page mutations. Slow layouts time out honestly.
    """
    started = time.monotonic()
    changed_at, previous = started, ()
    while time.monotonic() - started < 12:
        state = page.evaluate(SEARCH_READY_JS)
        ids = tuple(sorted(state.get('ids', [])))
        if state.get('stop'):
            return {'status': 'terminal', 'observed_card_count': len(ids)}
        if ids != previous:
            previous, changed_at = ids, time.monotonic()
        # Give hydration at least two seconds, then require a stable identity set.
        if (ids or state.get('empty')) and time.monotonic() - started >= 2 and time.monotonic() - changed_at >= 1.25:
            return {'status': 'stable' if ids else 'empty', 'observed_card_count': len(ids)}
        time.sleep(0.25)
    return {'status': 'timeout', 'observed_card_count': len(previous)}


def _posting_snapshot_state(snapshot):
    # Readiness and extraction use the same atomic DOM observation and the same
    # metadata parser. Never accept one observation then read a different DOM.
    metadata, enriched = enrich_posting_snapshot(snapshot, {'title': snapshot.get('title', '')})
    terminal = challenge_reason(snapshot) or ('Posting is closed' if enriched.get('closure_text') else None)
    ready = bool(metadata.get('company') and metadata.get('company_url') and len(enriched.get('description', '')) >= 100)
    return metadata, enriched, terminal, ready


def _wait_posting_snapshot(page, expected_id=None, expected_title=None, previous_content=None):
    started = time.monotonic()
    changed_at, previous, polls = started, None, 0
    while True:
        snapshot = page.evaluate(SNAPSHOT_JS)
        if expected_title:
            _, verified = enrich_posting_snapshot(snapshot, {'title': expected_title})
            snapshot = {**snapshot, 'title': verified['title']}
        metadata, enriched, terminal, ready = _posting_snapshot_state(snapshot)
        if expected_id:
            matched = str(snapshot.get('selected_job_id') or '') == expected_id and _same_title(snapshot.get('title', ''), expected_title or '')
            changed = previous_content is None or enriched.get('description') != previous_content
            ready = ready and matched and changed
            if terminal == 'Posting is closed' and not matched: terminal = None
        polls += 1
        fingerprint = (metadata.get('title'), metadata.get('company'), metadata.get('company_url'), enriched.get('description')) if ready else None
        if fingerprint != previous:
            previous, changed_at = fingerprint, time.monotonic()
        stable = ready and time.monotonic() - started >= 2 and time.monotonic() - changed_at >= 1
        timeout = time.monotonic() - started >= 12
        if terminal or stable or timeout:
            if expected_id and (not (str(snapshot.get('selected_job_id') or '') == expected_id and _same_title(snapshot.get('title', ''), expected_title or '')) or (previous_content is not None and enriched.get('description') == previous_content)):
                snapshot = {**snapshot, 'identity_mismatch': True, 'description': '', 'posting_text': '', 'surface_text': '', 'closure_text': ''}
            snapshot['posting_diagnostics'] = {'status': 'terminal' if terminal else 'stable' if stable else 'timeout',
                'reason': terminal or ('Description and observed employer stable in the same snapshot' if stable else 'Description or employer did not stabilize; metadata may be incomplete'),
                'polls': polls, 'wait_ms': round((time.monotonic() - started) * 1000),
                'title': metadata.get('title', '')[:300], 'company': metadata.get('company'), 'company_url': metadata.get('company_url'),
                'description_chars': len(enriched.get('description', '')),
                'header_chars': len(re.split(r'(?im)^about (?:the|this) job\s*$', snapshot.get('surface_text', ''), maxsplit=1)[0]),
                'company_links': [{k: str(link.get(k, ''))[:1000] for k in ('url', 'name', 'labelledby', 'image_alt', 'title')}
                                  for link in snapshot.get('company_links', [])[:12]]}
            return snapshot
        time.sleep(0.25)


def _same_title(a, b):
    def clean(value):
        return re.sub(r'\s+', ' ', re.sub(r'(?i)\s*(?:with verification|verified)\s*$', '', observed_title(value))).strip().casefold()
    return bool(clean(a)) and clean(a) == clean(b)


def _try_select_posting(page, url):
    """Select an exact currently observed card, otherwise use the known posting URL.

    A panel is usable only when its ID AND title match the card after rendering.
    No fallback navigation after a click: a mismatched panel remains unreadable.
    """
    if not page.url.startswith('https://www.linkedin.com/jobs/search'): return None
    before = page.evaluate(SNAPSHOT_JS)
    reason = challenge_reason(before)
    if reason: raise BrowserStop(reason)
    # A fresh results page may have no selected panel. The observed card is enough
    # to authorize this single click; the resulting panel still must prove its
    # own matching ID and title before any description can be attributed.
    identity = posting_identity(url)
    for card in before.get('cards', []):
        rows = parse_search_snapshot({'url': before.get('url'), 'cards': [card]})
        if not rows or posting_identity(rows[0]['url']) != identity: continue
        row = rows[0]
        _, before_header = enrich_posting_snapshot(before, row)
        if str(before.get('selected_job_id') or '') == identity.split(':')[-1] and _same_title(before_header.get('title', ''), row['title']):
            result = _wait_posting_snapshot(page, expected_id=identity.split(':')[-1], expected_title=row['title'])
            return {**result, 'read_method': 'search_detail_panel', 'browser_foregrounded': False, 'selection_reused': True}
        if row.get('observed_componentkey'):
            locator = page.locator('div[role="button"][componentkey="' + row['observed_componentkey'] + '"]')
        else:
            # Exact observed href, escaped as a CSS string, never a guessed selector.
            locator = page.locator('a[href=' + json.dumps(card['url']) + ']')
        if locator.count() != 1: continue
        # The unique observed role=button card is the semantic click target.
        # Its hidden verification/accessibility strings need not match a title
        # text selector. Playwright's normal hit-target checks remain enabled.
        locator.click(timeout=10000, no_wait_after=True)
        before_description = enrich_posting_snapshot(before, row)[1].get('description')
        result = _wait_posting_snapshot(page, expected_id=identity.split(':')[-1], expected_title=row['title'],
            previous_content=before_description if str(before.get('selected_job_id') or '') != identity.split(':')[-1] and before_description else None)
        result['read_method'] = 'search_detail_panel'
        result['browser_foregrounded'] = False
        return result
    return None


def _same_search_surface(left, right):
    a, b = urlsplit(left), urlsplit(right)
    query = lambda p: sorted((k, v) for k, v in parse_qsl(p.query) if k != 'currentJobId')
    return (a.scheme, a.netloc, a.path, query(a)) == (b.scheme, b.netloc, b.path, query(b))


def _next_page(page, expected_url):
    if not _same_search_surface(page.url, expected_url) or not expected_url.startswith('https://www.linkedin.com/jobs/search'):
        raise BrowserStop('Search surface changed; start a new observed search before paging', 'browser_not_ready')
    before = page.evaluate(SNAPSHOT_JS)
    reason = challenge_reason(before)
    if reason: raise BrowserStop(reason)
    control = before.get('next_control')
    if not control: return {**before, 'pagination_exhausted': True}
    if control.get('kind') == 'button' and re.fullmatch(r'next(?: page)?', control.get('label', ''), re.I):
        locator = page.get_by_role('button', name=control['label'], exact=True)
        if locator.count() != 1: raise BrowserStop('Next-page control is ambiguous', 'browser_not_ready')
    elif control.get('kind') == 'link' and control.get('url', '').startswith('https://www.linkedin.com/jobs/search'):
        locator = page.locator('a[href=' + json.dumps(control['url']) + ']')
        if locator.count() != 1: raise BrowserStop('Next-page link is ambiguous', 'browser_not_ready')
    else:
        raise BrowserStop('No supported observed next-page control', 'browser_not_ready')
    locator.click(timeout=10000, no_wait_after=True)
    previous_ids = {r['id'] for r in parse_search_snapshot(before)}
    started = time.monotonic()
    after = before
    while time.monotonic() - started < 12:
        after = page.evaluate(SNAPSHOT_JS)
        if challenge_reason(after) or {r['id'] for r in parse_search_snapshot(after)} != previous_ids:
            break
        time.sleep(0.25)
    readiness = _wait_search_stable(page) if not challenge_reason(after) else {'status': 'terminal'}
    after = page.evaluate(SNAPSHOT_JS)
    after.setdefault('search_diagnostics', {})['readiness'] = readiness
    after['browser_foregrounded'] = False
    return after


def _navigate(page, url):
    if not url.startswith('https://www.linkedin.com/jobs/search/?') and not _posting_url(url):
        raise ValueError('Browser navigation is restricted to LinkedIn job searches and observed postings')
    if _posting_url(url):
        selected = _try_select_posting(page, url)
        if selected is not None: return selected
    response = page.goto(url, wait_until='domcontentloaded', timeout=25000)
    if response and response.status in (403, 429):
        return {'url': page.url, 'challenge_visible': True, 'notices': 'Access denied or too many requests'}
    if _posting_url(url):
        return _wait_posting_snapshot(page)
    readiness = _wait_search_stable(page)
    snapshot = page.evaluate(SNAPSHOT_JS)
    if readiness:
        snapshot.setdefault('search_diagnostics', {})['readiness'] = readiness
    return snapshot


def _perform(store, scope, run_id, root, state, operation, url):
    if state.get('blocked'):
        raise BrowserStop(state['blocked'])
    count_key, cap = ('searches', allowance(state)['search_limit']) if operation in ('search', 'next_page') else ('posting_reads', allowance(state)['posting_read_limit'])
    if state[count_key] >= cap:
        raise BrowserStop(f'Browser milestone {operation} limit reached; no navigation sent', 'browser_limit')
    connection = _connection(root)
    delay = max(0, MIN_SPACING_SECONDS - (time.time() - state['last_action_at']))
    if delay: time.sleep(min(delay, MIN_SPACING_SECONDS))
    # Persist before navigation so errors, restarts, and competing agents cannot
    # erase an attempted action or retry it outside the milestone allowance.
    state[count_key] += 1
    state['last_action_at'] = time.time()
    _save_state(root, state)
    meta = {'operation': operation, 'url': url, 'searches_used': state['searches'], 'posting_reads_used': state['posting_reads']}
    store.event(scope, run_id, 'browser_request', meta)
    started = time.monotonic()
    try:
        with _browser_page(connection) as page:
            try:
                snapshot = _next_page(page, url) if operation == 'next_page' else _navigate(page, url)
            except Exception as exc:
                from playwright.sync_api import TimeoutError as PlaywrightTimeout
                if not isinstance(exc, (TimeoutError, PlaywrightTimeout)):
                    raise
                # Observe the current page without another click/navigation. A
                # timeout is not evidence of a challenge, nor of a successful read.
                snapshot = page.evaluate(SNAPSHOT_JS)
                snapshot['recoverable_timeout'] = True
                snapshot['description'] = snapshot['posting_text'] = ''
                store.event(scope, run_id, 'browser_timeout_observed', {
                    **meta, 'message': str(exc)[:1500], 'observed_url': snapshot.get('url'),
                    'additional_navigation': False})
        reason = challenge_reason(snapshot)
        actual_url = snapshot.get('url', '')
        if not reason and not actual_url.startswith('https://www.linkedin.com/jobs/search') and not _posting_url(actual_url):
            reason = 'Browser left the permitted job surface; manual review required'
        if reason:
            state['blocked'] = reason
            _save_state(root, state)
            raise BrowserStop(reason)
        state['consecutive_timeouts'] = state.get('consecutive_timeouts', 0) + 1 if snapshot.get('recoverable_timeout') else 0
        _save_state(root, state)
        if state['consecutive_timeouts'] >= 3:
            raise BrowserStop('Three consecutive browser timeouts; stop this run without further requests', 'browser_unavailable')
        if snapshot.get('recoverable_timeout') and operation != 'posting_read':
            raise BrowserTransient('Search action timed out; no results attributed to this query. Use existing leads or another bounded search.')
        store.event(scope, run_id, 'browser_response', {**meta, 'observed_url': actual_url,
            'latency_ms': round((time.monotonic()-started)*1000), 'provider_fee_usd': 0,
            'read_method': snapshot.get('read_method', operation),
            'browser_foregrounded': snapshot.get('browser_foregrounded', False),
            'selection_reused': snapshot.get('selection_reused', False),
            'fee_note': 'Local browser action; model usage is accounted separately'})
        return snapshot
    except Exception as exc:
        store.event(scope, run_id, 'browser_error', {**meta, 'error_type': type(exc).__name__,
            'reason': str(exc)[:250] if isinstance(exc, BrowserStop) else 'Browser action failed; no automatic retry',
            'latency_ms': round((time.monotonic()-started)*1000)})
        if isinstance(exc, (BrowserStop, BrowserTransient)): raise
        # Unknown browser failure pauses the worker too. Blind retries could cause
        # additional requests when the previous navigation actually succeeded.
        state['blocked'] = 'Browser action failed; inspect the dedicated window before any further navigation'
        _save_state(root, state)
        raise BrowserStop(state['blocked']) from None


def _search_key(query, prefs):
    return hashlib.sha256((search_url(query, prefs) + criteria_key(prefs)).encode()).hexdigest()


def search_progress(store, query, prefs, cursor=None):
    with _locked(store) as (_, state):
        entry = state['search_cache'].get(_search_key(query, prefs), {})
        return entry.get('responses', {}).get(cursor or 'first', {}) if isinstance(entry, dict) else {}


def search_leads(query, prefs, store, scope, run_id, cursor=None):
    """Return up to ten leads; issued cursors reuse this page before paging forward."""
    url, key = search_url(query, prefs), _search_key(query, prefs)
    with _locked(store) as (root, state):
        if state.get('blocked'): raise BrowserStop(state['blocked'])
        entry = state['search_cache'].get(key)
        if not isinstance(entry, dict) or not fresh(entry, SEARCH_TTL_SECONDS): entry = None
        offset = 0
        if cursor:
            if not entry or cursor not in entry.get('cursors', {}):
                raise ValueError('Use a currently issued cursor for this search and criteria; expired searches must restart')
            offset = entry['cursors'][cursor]
        failures = []
        if entry and offset < len(entry['rows']):
            store.event(scope, run_id, 'browser_cache_hit', {'operation': 'search', 'count': min(BATCH_SIZE, len(entry['rows'])-offset), 'observed_at': entry['observed_at']})
        elif entry and cursor:
            if not entry.get('next_control'):
                entry['responses'][cursor] = {'next_cursor': None, 'source_exhausted': True}
                _save_state(root, state)
                return [], []
            snapshot = _perform(store, scope, run_id, root, state, 'next_page', entry['page_url'])
            new_rows = parse_search_snapshot(snapshot)
            old_ids = {r['id'] for r in entry['rows']}
            new_rows = [r for r in new_rows if r['id'] not in old_ids]
            entry['rows'].extend(new_rows)
            entry['page_url'] = snapshot.get('url', '')
            entry['next_control'] = snapshot.get('next_control') if new_rows else None
            if not new_rows: failures.append({'reason': 'Observed next page produced no new cards; pagination stopped without repeating it'})
            store.event(scope, run_id, 'browser_search_diagnostic', snapshot.get('search_diagnostics', {}))
        else:
            snapshot = _perform(store, scope, run_id, root, state, 'search', url)
            diagnostic = snapshot.get('search_diagnostics', {})
            store.event(scope, run_id, 'browser_search_diagnostic', diagnostic)
            all_rows = parse_search_snapshot(snapshot)
            if not all_rows and diagnostic.get('readiness', {}).get('status') != 'empty':
                failures.append({'reason': 'No job cards extracted; this is not proof of no matching jobs'})
            if diagnostic.get('readiness', {}).get('status') == 'timeout':
                failures.append({'reason': 'Search result cards did not stabilize within the bounded wait; extracted results may be incomplete'})
            entry = {'rows': all_rows, 'observed_at': now(), 'page_url': snapshot.get('url', ''),
                     'next_control': snapshot.get('next_control'), 'cursors': {}, 'responses': {},
                     'extractor_version': SEARCH_EXTRACTOR_VERSION}
        for row in entry['rows']:
            row['criteria_key'] = criteria_key(prefs)
            state['observed'][row['id']] = row
        rows = entry['rows'][offset:offset+BATCH_SIZE]
        end = offset + len(rows)
        next_cursor = None
        if end < len(entry['rows']) or (rows and entry.get('next_control')):
            next_cursor = key[:24] + ':' + str(end)
            entry['cursors'][next_cursor] = end
        entry['responses'][cursor or 'first'] = {'next_cursor': next_cursor,
            'observed_leads': len(entry['rows']), 'source_exhausted': not bool(next_cursor),
            'cached_leads_remaining': max(0, len(entry['rows'])-end),
            'next_requires_navigation': bool(next_cursor and end >= len(entry['rows'])),
            'observed_at': entry['observed_at']}
        state['search_cache'][key] = entry
        _save_state(root, state)
        store.event(scope, run_id, 'browser_sources', {'sources': rows, 'source_failures': failures, **entry['responses'][cursor or 'first']})
        return rows, failures


def capture_current_search(store, scope, run_id):
    """Explicit engineering recovery of the latest search; never navigates.

    The parent invokes this only after inspecting a new layout. The currently
    loaded URL must exactly equal the last recorded successful search response.
    """
    with _locked(store) as (root, state):
        if state.get('blocked'): raise BrowserStop(state['blocked'])
        with store.db() as db:
            event = db.execute("SELECT id,run_id,payload FROM events WHERE scope=? AND kind='browser_response' AND json_extract(payload,'$.operation')='search' ORDER BY id DESC LIMIT 1", (scope,)).fetchone()
        if not event or event['run_id'] != run_id:
            raise BrowserStop('Recovery must reference the latest observed search run', 'browser_not_ready')
        payload = json.loads(event['payload'])
        expected = payload['observed_url']
        parsed = urlsplit(expected)
        if parsed.scheme != 'https' or parsed.hostname != 'www.linkedin.com' or parsed.path.rstrip('/') not in ('/jobs/search', '/jobs/search-results'):
            raise BrowserStop('Recorded response is not a supported job search surface', 'browser_not_ready')
        key = hashlib.sha256(payload['url'].encode()).hexdigest()
        capture_key = f"{event['id']}:{SEARCH_EXTRACTOR_VERSION}"
        if capture_key in state.get('search_captures', {}):
            return state['search_cache'].get(key, [])
        with _browser_page(_connection(root), require_existing=True) as page:
            if page.url != expected:
                raise BrowserStop('Current tab differs from the recorded search; no capture performed', 'browser_not_ready')
            readiness = _wait_search_stable(page)
            snapshot = page.evaluate(SNAPSHOT_JS)
            if page.url != expected or snapshot.get('url') != expected:
                raise BrowserStop('Search page changed during capture; no observations saved', 'browser_not_ready')
        reason = challenge_reason(snapshot)
        if reason:
            state['blocked'] = reason; _save_state(root, state)
            raise BrowserStop(reason)
        diagnostic = {**snapshot.get('search_diagnostics', {}), 'readiness': readiness,
                      'native_filter_application': 'unconfirmed' if parsed.path.rstrip('/') == '/jobs/search-results' else 'not independently verified'}
        rows = parse_search_snapshot(snapshot)
        state['search_cache'][key] = rows
        for row in rows:
            existing = state['observed'].get(row['id'], {})
            state['observed'][row['id']] = {**row, **{k: existing[k] for k in ('company_url',) if existing.get(k)}}
        state.setdefault('search_captures', {})[capture_key] = {'source_ids': [row['id'] for row in rows], 'captured_at': now()}
        _save_state(root, state)
        store.event(scope, run_id, 'browser_search_diagnostic', diagnostic)
        store.event(scope, run_id, 'browser_search_capture', {'source_event_id': event['id'], 'extractor_version': SEARCH_EXTRACTOR_VERSION,
                    'observed_url': expected, 'sources': rows, 'navigations': 0, 'searches_used': state['searches'], 'posting_reads_used': state['posting_reads']})
        return rows


def read_postings(leads, store, scope, run_id, *, reserve_posting_reads=0):
    if type(reserve_posting_reads) is not int or not 0 <= reserve_posting_reads <= 20:
        raise ValueError('Reserve zero to twenty application entry reads')
    if not isinstance(leads, list) or not 1 <= len(leads) <= 10:
        raise ValueError('Read one to ten observed posting leads')
    with _locked(store) as (root, state):
        if state.get('blocked'): raise BrowserStop(state['blocked'])
        ids = set()
        for lead in leads:
            source = state['observed'].get(lead.get('id'))
            if not source or source['url'] != lead.get('url') or not _posting_url(lead['url']) or lead['id'] in ids:
                raise ValueError('Read only distinct exact posting URLs observed by this browser worker')
            ids.add(lead['id'])
        pages = []
        for lead in leads:
            cached = state['page_cache'].get(lead['id'])
            refresh_reason = _cache_refresh_reason(cached)
            if cached and not refresh_reason:
                pages.append(cached)
                store.event(scope, run_id, 'browser_cache_hit', {'operation': 'posting_read', 'source_id': lead['id']})
                continue
            if state['posting_reads'] >= allowance(state)['posting_read_limit']-reserve_posting_reads:
                pages.append({**lead, 'read_status': 'budget_skipped', 'rejection_reason': 'Browser posting-read allowance exhausted; not inspected', 'stop_reason': 'browser_limit'})
                store.event(scope, run_id, 'browser_read_skipped', {'source_id': lead['id'], 'reason': 'browser_limit', 'posting_reads_used': state['posting_reads']})
                continue
            if refresh_reason:
                store.event(scope, run_id, 'browser_cache_refresh', {'source_id': lead['id'], 'reason': refresh_reason, 'previous_version': cached.get('extractor_version', 0), 'extractor_version': EXTRACTOR_VERSION, 'consumes_posting_read_allowance': True})
            snapshot = _perform(store, scope, run_id, root, state, 'posting_read', lead['url'])
            if snapshot.get('recoverable_timeout'):
                pages.append({**lead, 'read_status': 'unreadable', 'rejection_reason': 'Posting action timed out; skipped without retry'})
                store.event(scope, run_id, 'browser_read_skipped', {'source_id': lead['id'], 'reason': 'posting_timeout'})
                continue
            if snapshot.get('posting_diagnostics'):
                store.event(scope, run_id, 'browser_posting_diagnostic', {'source_id': lead['id'], **snapshot['posting_diagnostics']})
            observed_lead, snapshot = enrich_posting_snapshot(snapshot, lead)
            observed_identity = ('linkedin:' + str(snapshot.get('selected_job_id'))) if snapshot.get('read_method') == 'search_detail_panel' else posting_identity(snapshot.get('url', ''))
            if snapshot.get('identity_mismatch') or observed_identity != posting_identity(lead['url']):
                page = {**lead, 'read_status': 'unreadable', 'rejection_reason': 'Navigation did not resolve to the observed posting'}
            elif snapshot.get('description') and not _same_title(snapshot.get('title', ''), lead.get('title', '')):
                page = {**lead, 'read_status': 'unreadable', 'rejection_reason': 'Visible posting header title does not match the observed job card'}
            else:
                text = '\n'.join(filter(None, [snapshot.get('posting_text', ''), snapshot.get('closure_text', '')]))
                # A selected top-card closure badge is decisive even if its
                # description is absent. Recommendations are never closure evidence.
                page = inspect_posting(observed_lead, text) if snapshot.get('description') or snapshot.get('closure_text') else {**lead, 'read_status': 'unreadable', 'rejection_reason': 'Individual job description was not available'}
            page['observed_at'] = now()
            page['extractor_version'] = EXTRACTOR_VERSION
            if page['read_status'] in ('page_checked', 'closed'):
                state['observed'][lead['id']] = observed_lead
            state['page_cache'][lead['id']] = page
            _save_state(root, state)
            pages.append(page)
        store.event(scope, run_id, 'posting_checks', {'provider': 'linkedin_browser', 'pages': pages})
        return pages
