import json
import re
from datetime import UTC, datetime, timedelta
from email.utils import parseaddr

from .recruiter_ranking import linkedin_url
from .verification_inbox import URL, headers, mail_parts

ACCEPTED = re.compile(r'\b(?:has )?accepted your (?:linkedin )?(?:invitation|invite|connection request)\b(?! to (?!connect\b))')
CONNECTED = re.compile(r'\b(?:you and (.{1,200}?) are now connected|now connected with (.{1,200}))')
GENERIC = {'start a conversation with your new connection', 'invitation accepted'}


def words(value):
    return ' '.join(re.findall(r'\w+', value.casefold()))


def accepted_profile(message, contacts):
    payload = message.get('payload', {})
    sender, subject = headers(payload)
    display, address = parseaddr(sender)
    if not re.fullmatch(r'[\w.+-]+@linkedin\.com', address, re.I):
        return None
    text = [message.get('snippet', '')]
    text.extend(body for body, _ in mail_parts(payload, separator='\n', inline_links=True))
    parts = [re.split(r'people\s+you\s+may\s+know|suggested\s+connections|this\s+email\s+was\s+intended',
                      part, maxsplit=1, flags=re.I)[0] for part in text]
    body = '\n'.join(parts)
    profiles = {linkedin_url(link.rstrip('.,)').lower().replace('/comm/in/', '/in/'))
                for link in URL.findall(body)} - {''}
    if len(profiles) > 1:
        return None

    subject = words(subject)
    body = URL.sub(' ', body)
    headline = words(body).removeprefix('linkedin ')
    body_acceptance = ACCEPTED.search(headline)
    if accepted := ACCEPTED.search(subject):
        identity = subject[:accepted.start()].strip()
    elif connected := CONNECTED.search(subject):
        identity = (connected[1] or connected[2]).removesuffix(' on linkedin')
    elif subject in GENERIC or body_acceptance:
        identity = words(display).removesuffix(' via linkedin')
        if identity in ('', 'linkedin', 'linkedin connections', 'linkedin invitations'):
            identity = headline[:body_acceptance.start()].strip() if body_acceptance else ''
    else:
        return None

    if profiles:
        matches = {url for url, name, _ in contacts
                   if url in profiles and identity in ('', name, name.partition(' ')[0])}
    else:
        lines = {words(line) for line in re.split(r'[\n|•·@]', body)}
        employers = {line.rsplit(' at ', 1)[1] for line in lines if ' at ' in line}
        if not employers:
            employers = lines - {'linkedin', ''}
        matches = {url for url, name, company in contacts if identity == name and company in employers}
    if len(matches) == 1:
        return matches.pop()
    return None


def sync_connections(store, scope, google, since_ms):
    from .recruiter_lookup import list_lookups

    contacts = {(linkedin_url(person['linkedin_url']), words(person['name']), words(job['company']))
                for job in list_lookups(store, scope) for person in job['contacts']
                if person['name'] and person['linkedin_url'] and job.get('company')}
    if not contacts:
        return 0, False

    now = datetime.now(UTC)
    if since_ms is None:
        since_ms = int((now - timedelta(days=90)).timestamp() * 1000)
    api = google.messages()
    query = (f'after:{since_ms // 1000 - 1} -in:sent -in:drafts from:linkedin.com '
             '{accepted "new connection" "now connected"}')
    page = api.search(query, 50)
    found = {}
    for row in page.get('messages', []):
        message = api.message(row['id'])
        received = int(message.get('internalDate') or 0)
        if since_ms <= received <= now.timestamp() * 1000:
            profile = accepted_profile(message, contacts)
            if profile:
                found[profile] = min(received, found.get(profile, received))

    if not found:
        return 0, bool(page.get('nextPageToken'))
    added = 0
    with store.db() as db:
        for url, received in found.items():
            connected_at = datetime.fromtimestamp(received / 1000, UTC).isoformat()
            added += db.execute('INSERT OR IGNORE INTO records VALUES (?,?,?,?,?)',
                                (scope, 'linkedin_connection', url, json.dumps({'connected_at': connected_at}),
                                 now.isoformat())).rowcount
    return added, bool(page.get('nextPageToken'))
