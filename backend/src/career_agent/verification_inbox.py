"""Return only the expected verification value, never a message or provider error."""
import base64
import hashlib
import logging
import os
import re
import sqlite3
from contextlib import ExitStack, closing
from datetime import datetime, timedelta, timezone
from email.utils import parseaddr
from html.parser import HTMLParser
from pathlib import Path
from time import monotonic, sleep
from urllib.parse import parse_qs, urlsplit

from .ats_schema import parse_deck_posting
from .file_io import private_fd
from .google_tools import GoogleTools
from .private_handoff import waiting_file
from .security_code import extract_greenhouse_code, waiting_path

MAIL_TIMEOUT = 300
MAIL_MAX_AGE = timedelta(minutes=5)
POLL_INTERVAL = 4
WORKDAY_SENDER = re.compile(
    r'(?:no-?reply|workday)@(?:(?:[a-z0-9-]+\.)*myworkday(?:jobs)?\.com|workday\.com)', re.I)
WORKDAY_SUBJECT = re.compile(
    r'\b(?:verif(?:y|ication)|activat(?:e|ion)|confirm(?:ation)?)\b.*\b(?:email|account)\b'
    r'|\b(?:email|account)\b.*\b(?:verification|activation|confirmation)\b', re.I)
WORKDAY_PATH = re.compile(
    r'/(?:[\w-]+/)*(?:verify(?:-?(?:email(?:-?address)?|account))|email-?verification|'
    r'account-?verification|activate-?account|confirm-?email)(?:/(?P<ticket>[A-Za-z0-9_=-]+))?/?', re.I | re.ASCII)
URL = re.compile(r'https://[^\s<>"\']+', re.I)


def approved_workday_link(value, origin):
    # The origin is the approved posting's origin; the loopback fixture has its own exact origin.
    if not value or len(value) > 4096 or re.search(r'[^\x21-\x7e]|[\\<>"\'#]', value):
        return None
    try:
        link = urlsplit(value)
    except ValueError:
        return None
    if (link.scheme, link.netloc) != (origin.scheme, origin.netloc) or link.fragment:
        return None
    if '/activate/' in link.path:
        posting = parse_deck_posting(origin.geturl())
        if not posting or posting.ats != 'workday':
            return None
        site = re.escape(posting.board)
        if not re.fullmatch(rf'/(?:[a-z]{{2}}-[A-Z]{{2}}/)?{site}/activate/[\w=-]{{32,256}}/?', link.path, re.ASCII):
            return None
        params = parse_qs(link.query, keep_blank_values=True)
        if params:
            if set(params) != {'redirect'} or len(params['redirect']) != 1:
                return None
            path = params['redirect'][0]
            if not path.startswith('/') or path.startswith('//'):
                return None
            target = parse_deck_posting(f'https://{origin.netloc}{path}')
            if not target or target.board != posting.board:
                return None
        return value
    match = WORKDAY_PATH.fullmatch(link.path)
    if not match or not (link.query or match['ticket']):
        return None
    return value


class MailHTML(HTMLParser):
    blocks = {'br', 'p', 'div', 'li', 'tr', 'td', 'hr', 'h1', 'h2', 'h3'}

    def __init__(self, body, inline_links):
        super().__init__(convert_charrefs=True)
        self.links, self.text = [], []
        self.inline_links = inline_links
        self.feed(body)

    def handle_starttag(self, tag, attrs):
        if tag in self.blocks:
            self.text.append(' ')
        if tag == 'a':
            target = self.text if self.inline_links else self.links
            target.extend(v for k, v in attrs if k == 'href' and v)

    def handle_endtag(self, tag):
        if tag in self.blocks:
            self.text.append(' ')

    def handle_data(self, data):
        self.text.append(data)


def mail_parts(payload, *, separator='', inline_links=False):
    mime = payload.get('mimeType')
    raw = payload.get('body', {}).get('data', '')
    if mime in ('text/plain', 'text/html') and not payload.get('filename') and 0 < len(raw) <= 128_000:
        try:
            body = base64.urlsafe_b64decode(raw + '=' * (-len(raw) % 4)).decode(errors='replace')
            yield (body, []) if mime == 'text/plain' else (separator.join((html := MailHTML(body, inline_links)).text), html.links)
        except (ValueError, AssertionError):
            pass  # a malformed MIME part cannot supply a value
    if mime and mime.startswith('multipart/'):
        for child in payload.get('parts', []):
            yield from mail_parts(child, separator=separator, inline_links=inline_links)


def authenticated(payload):
    trace = [(h['name'].lower(), h['value'].lower()) for h in payload.get('headers', [])]
    results = [i for i, (name, _) in enumerate(trace) if name == 'authentication-results']
    if len(results) != 1:
        return False
    index = results[0]
    hop = index - 1
    if hop >= 0 and trace[hop][0] == 'received-spf':
        hop -= 1
    if hop < 0 or trace[hop][0] != 'received':
        return False
    if any(name == 'received' and re.match(r'from\s+', value.strip()) for name, value in trace[:hop]):
        return False
    if not re.match(r'from\s+.+?\sby mx\.google\.com\s+with (?:e?smtp|lmtp)', trace[hop][1].strip(), re.S):
        return False
    server, *checks = trace[index][1].split(';')
    sender = parseaddr(headers(payload)[0])[1].lower()
    if server.strip() != 'mx.google.com' or '@' not in sender:
        return False
    domain = re.escape(sender.rsplit('@', 1)[1])
    dmarc = [c.strip() for c in checks if c.strip().startswith('dmarc=')]
    return len(dmarc) == 1 and bool(re.fullmatch(r'dmarc=pass(?:\s+\([^();]*\))?\s+header\.from=' + domain, dmarc[0]))


def claim_message(root, message_id):
    # Concurrent challenges share only a short-lived digest, never a code or link.
    key = hashlib.sha256(message_id.encode()).digest()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = root / 'verification.db'
    os.close(private_fd(path, os.O_RDWR | os.O_CREAT))
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS claimed (id BLOB PRIMARY KEY, used INTEGER)')
        db.execute('DELETE FROM claimed WHERE used < unixepoch() - 3601')
        return db.execute('INSERT OR IGNORE INTO claimed VALUES (?, unixepoch())', (key,)).rowcount == 1


def gmail_value(api, query, since, extract, seen, deadline, counts, claim):
    after = int(since.timestamp())
    query = f'{query} after:{after - 1} -in:sent -in:drafts'
    token = None
    while monotonic() < deadline:
        rows = api.search(query, 20, page_token=token) if token else api.search(query, 20)
        for row in rows.get('messages', []):
            if monotonic() >= deadline:
                return None
            if row['id'] in seen:
                counts['seen'] += 1
                continue
            try:
                mail = api.message(row['id'])
                received = int(mail.get('internalDate') or 0)
                if received > datetime.now(timezone.utc).timestamp() * 1000:
                    counts['future'] += 1
                    continue
                # Gmail can truncate internalDate to the start of the dispatch second.
                if received < int(since.timestamp() * 1000) and received != after * 1000:
                    counts['stale'] += 1
                elif authenticated(mail['payload']) and (value := extract(mail['payload'])):
                    if claim(row['id']):
                        return value
                    counts['rejected'] += 1
                else:
                    counts['rejected'] += 1
                seen.add(row['id'])
            except Exception:
                counts['errors'] += 1
        token = rows.get('nextPageToken')
        if not token:
            return None


def headers(payload):
    result = {}
    for h in payload.get('headers', []):
        name = h['name'].lower()
        if name in ('from', 'subject'):
            if name in result:
                return '', ''
            result[name] = h['value']
    return result.get('from', ''), result.get('subject', '')


class VerificationInbox:
    def __init__(self, data_dir, *, tools=None, event=None, active=None):
        self.root = Path(data_dir)
        self.active = active
        self.event = event
        self.tools = tools if tools is not None else GoogleTools(data_dir)

    def greenhouse(self, employer, requested_at, *, code_file=None):
        def extract(payload):
            sender, subject = headers(payload)
            return extract_greenhouse_code(sender, subject, '\n'.join(text for text, _ in mail_parts(payload)), employer)

        path = Path(code_file) if code_file else None
        return self.wait(requested_at, 'from:greenhouse-mail.io subject:"Security code for your application to"',
                         extract, path, waiting_path(path) if path else None, {'employer': employer},
                         lambda v: v if re.fullmatch(r'[A-Za-z0-9]{8}', v) else None, 300)

    def workday(self, origin, requested_at, *, link_file=None, pending=None):
        def validate(value):
            return approved_workday_link(value, origin)

        def extract(payload):
            sender, subject = headers(payload)
            address = parseaddr(sender)[1].casefold()
            tenant = origin.hostname.split('.')[0]
            if not (WORKDAY_SENDER.fullmatch(address) or address == f'{tenant}@otp.workday.com'):
                return None
            if not WORKDAY_SUBJECT.search(subject):
                return None
            candidates = set()
            for text, hrefs in mail_parts(payload):
                for value in [*hrefs, *(u.rstrip(').,;]') for u in URL.findall(text))]:
                    if validate(value):
                        candidates.add(value)
            return candidates.pop() if len(candidates) == 1 else None

        path = Path(link_file) if link_file else None
        return self.wait(requested_at, '{from:myworkday.com from:myworkdayjobs.com from:workday.com from:otp.workday.com}',
                         extract, path, path.with_suffix('.waiting') if path else None,
                         {'tenant_host': origin.hostname}, validate, 1200, max_age=timedelta(hours=1),
                         prompt='link', pending=pending)

    def wait(self, requested_at, query, extract, path, marker, details, validate, handoff_timeout, *,
             max_age=MAIL_MAX_AGE, prompt=None, pending=None):
        """Poll both sources; return (value, fixed reason). File-only waits can outlast Gmail."""
        since = max(requested_at, datetime.now(timezone.utc) - max_age)
        start = monotonic()
        gmail_deadline = float('inf') if self.active else start + MAIL_TIMEOUT
        file_deadline = start + handoff_timeout
        next_gmail, seen = start, set()
        api = None
        attempt = 0
        expired = 'No matching verification email arrived before the Gmail wait expired.'
        reason = expired

        def record(outcome, **counts):
            summary = dict(attempt=attempt, elapsed_s=round(monotonic() - start, 2), outcome=outcome, **counts)
            logging.getLogger(__name__).info('verification_poll %s', summary)
            if self.event:
                self.event('verification_poll', **summary)

        def stopped():
            return (self.active and not self.active()) or (pending and not pending())

        with ExitStack() as stack:
            read = stack.enter_context(waiting_file(path, marker, {**details, 'requested_at': requested_at.isoformat()}))
            while (read and monotonic() < file_deadline) or monotonic() < gmail_deadline:
                if stopped():
                    record('stopped')
                    return None, 'The verification challenge is no longer active.'
                if read and (value := read(validate)):
                    record('handoff')
                    return value, ''
                if next_gmail <= monotonic() < gmail_deadline:
                    attempt += 1
                    counts = dict(seen=0, future=0, stale=0, rejected=0, errors=0)
                    try:
                        if api is None:
                            api = self.tools.messages()
                        deadline = min(gmail_deadline, monotonic() + MAIL_TIMEOUT)
                        cutoff = max(since, datetime.now(timezone.utc) - max_age)
                        value = gmail_value(api, query, cutoff, extract, seen, deadline, counts,
                                            lambda mid: not stopped() and claim_message(self.root, mid))
                        if value and stopped():
                            record('stopped')
                            return None, 'The verification challenge is no longer active.'
                    except FileNotFoundError:
                        record('disconnected')
                        reason = 'Gmail is not connected.'
                        gmail_deadline = monotonic()
                    except Exception:
                        record('lookup_failed', **counts)
                        reason = 'The Gmail verification lookup failed.'
                        api = None
                    else:
                        record('matched' if value else 'waiting', **counts)
                        if value:
                            return value, ''
                        reason = ('The Gmail verification lookup failed.' if counts['errors'] else expired)
                    if prompt and self.event and not path and not read:
                        label = 'activation link from the Workday verification email' if prompt == 'link' else 'verification code from your email'
                        status = 'Checking Gmail. You can also' if reason == expired else reason + ' Please'
                        manual = self.event('verification_prompt', prompt_kind=prompt, reason=f'{status} paste the {label} here.')
                        if manual:
                            read = stack.enter_context(manual)
                            file_deadline = start + MAIL_TIMEOUT
                    next_gmail = monotonic() + (POLL_INTERVAL if monotonic() - start < MAIL_TIMEOUT else 15)
                sleep(0.5)
        if path:
            reason += (' No valid verification value arrived through the file handoff.' if read else
                       ' The verification file handoff is unavailable.')
        return None, reason
