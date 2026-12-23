"""Return only the expected verification value, never a message or provider error."""
import base64
import re
from datetime import datetime, timedelta, timezone
from email.utils import parseaddr
from html.parser import HTMLParser
from pathlib import Path
from time import monotonic, sleep
from urllib.parse import urlsplit

from .google_tools import GoogleTools
from .private_handoff import waiting_file
from .security_code import extract_greenhouse_code, waiting_path

MAIL_TIMEOUT = 120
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
    match = WORKDAY_PATH.fullmatch(link.path)
    if not match or not (link.query or match['ticket']):
        return None
    return value


class MailHTML(HTMLParser):
    def __init__(self, body, inline_links):
        super().__init__(convert_charrefs=True)
        self.links, self.text = [], []
        self.inline_links = inline_links
        self.feed(body)

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            target = self.text if self.inline_links else self.links
            target.extend(v for k, v in attrs if k == 'href' and v)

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


def gmail_value(api, query, since, extract, seen, deadline):
    rows = api.search(f'{query} after:{int(since.timestamp()) - 1}', 20)
    after_ms = int(since.timestamp() * 1000)
    for row in rows.get('messages', []):
        if monotonic() >= deadline:
            break
        if row['id'] in seen:
            continue
        mail = api.message(row['id'])
        seen.add(row['id'])
        if not after_ms <= int(mail.get('internalDate') or 0) <= datetime.now(timezone.utc).timestamp() * 1000:
            continue
        value = extract(mail.get('payload', {}))
        if value:
            return value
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
    def __init__(self, data_dir, *, tools=None):
        self.tools = tools if tools is not None else GoogleTools(data_dir)

    def greenhouse(self, employer, requested_at, *, code_file=None):
        def extract(payload):
            sender, subject = headers(payload)
            return extract_greenhouse_code(sender, subject, '\n'.join(text for text, _ in mail_parts(payload)), employer)

        path = Path(code_file) if code_file else None
        return self.wait(requested_at, 'from:greenhouse-mail.io subject:"Security code for your application to"',
                         extract, path, waiting_path(path) if path else None, {'employer': employer},
                         lambda v: v if re.fullmatch(r'[A-Za-z0-9]{8}', v) else None, 300)

    def workday(self, origin, requested_at, *, link_file=None):
        def validate(value):
            return approved_workday_link(value, origin)

        def extract(payload):
            sender, subject = headers(payload)
            if not WORKDAY_SENDER.fullmatch(parseaddr(sender)[1]) or not WORKDAY_SUBJECT.search(subject):
                return None
            candidates = set()
            for text, hrefs in mail_parts(payload):
                for value in [*hrefs, *(u.rstrip(').,;]') for u in URL.findall(text))]:
                    if validate(value):
                        candidates.add(value)
            return candidates.pop() if len(candidates) == 1 else None

        path = Path(link_file) if link_file else None
        return self.wait(requested_at, '{from:myworkday.com from:myworkdayjobs.com from:workday.com}',
                         extract, path, path.with_suffix('.waiting') if path else None,
                         {'tenant_host': origin.hostname}, validate, 1200)

    def wait(self, requested_at, query, extract, path, marker, details, validate, handoff_timeout):
        """Poll both sources; return (value, fixed reason). File-only waits can outlast Gmail."""
        since = max(requested_at, datetime.now(timezone.utc) - MAIL_MAX_AGE)
        start = monotonic()
        gmail_deadline, file_deadline = start + MAIL_TIMEOUT, start + handoff_timeout
        next_gmail, seen = start, set()
        reason = 'No matching verification email arrived before the Gmail wait expired.'
        with waiting_file(path, marker, {**details, 'requested_at': requested_at.isoformat()}) as read:
            try:
                api = self.tools.messages()
            except FileNotFoundError:
                api, reason = None, 'Gmail is not connected.'
            except Exception:
                api, reason = None, 'Gmail authorization is unavailable.'
            while (read and monotonic() < file_deadline) or (api and monotonic() < gmail_deadline):
                if read and (value := read(validate)):
                    return value, ''
                if api and next_gmail <= monotonic() < gmail_deadline:
                    try:
                        value = gmail_value(api, query, since, extract, seen, gmail_deadline)
                        if value:
                            return value, ''
                    except Exception:
                        api, reason = None, 'The Gmail verification lookup failed.'
                    next_gmail = monotonic() + POLL_INTERVAL
                sleep(0.5)
        if path:
            reason += (' No valid verification value arrived through the file handoff.' if read else
                       ' The verification file handoff is unavailable.')
        return None, reason
