"""Follow iCIMS job links within the selected tenant and requisition."""
import re
from datetime import datetime, timezone
from time import monotonic
from urllib.parse import parse_qsl, unquote, urlsplit

from .generic_fields import extract_fields, submit_button
from .candidate_login import allowed_write, authenticate


STEP = re.compile(r'/jobs/(\d+)/(?:[^/?#]+/)?(job|login|candidate|profile|application|questions|review)/?')
ENTRY = re.compile(r'^(?:apply(?: now| for this (?:job|position)(?: online)?)?|continue application)$', re.I)


def step(url, posting):
    try:
        target = urlsplit(url)
    except ValueError:
        return None
    job = STEP.fullmatch(urlsplit(posting.apply_url).path)
    path = STEP.fullmatch(target.path)
    if (not job or not path or path[1] != job[1] or target.scheme != 'https'
            or target.netloc != posting.host or not re.fullmatch(r'[a-z0-9-]+\.icims\.com', posting.host)
            or target.fragment):
        return None
    for part in target.path.split('/'):
        decoded = unquote(part)
        if decoded in ('.', '..') or re.search(r'[/\\?#%\x00-\x1f]', decoded):
            return None
    if any(key.lower() not in {'in_iframe', 'mobile', 'width', 'height', 'bga', 'needsredirect',
                               'jan1offset', 'jun1offset', 'hashed', 'loginonly', 'language'}
           or not re.fullmatch(r'[\w-]*', value) for key, value in parse_qsl(target.query, keep_blank_values=True)):
        return None
    return path[2]


def job_frame(page, posting):
    if not step(page.url, posting):
        raise ValueError('iCIMS redirected away from the selected job.')
    frames = [f for f in page.main_frame.child_frames if step(f.url, posting) and f.frame_element().is_visible()]
    if len(frames) > 1:
        raise ValueError('iCIMS opened several job forms. Choose the right one in the employer portal.')
    return frames[0] if frames else page.main_frame


def run(flow):
    page, posting = flow.page, flow.posting
    deadline = monotonic() + 10
    opened = False
    started = datetime.now(timezone.utc)
    attempted = set()
    while monotonic() < deadline:
        flow.challenge()
        frame = job_frame(page, posting)
        current = step(frame.url, posting)
        if current == 'login' and frame.locator('form[method=post i]:visible').count():
            authenticate(flow, frame, lambda url: step(url, posting) == 'login', started, attempted)
            deadline = monotonic() + 10
            continue
        if frame.locator('input[autocomplete=one-time-code]:visible').count():
            return flow.stop('iCIMS requires an email verification code. Continue in the employer portal.')
        if frame.locator('input[type=password]:visible').count():
            return flow.stop('iCIMS requires a candidate account. Sign in on the employer portal.')
        if current == 'login' and frame.locator('input[type=email]:visible').count():
            return flow.stop('iCIMS requires an email address to start the application.')
        if ((current in ('application', 'profile', 'questions') and extract_fields(frame))
                or (current in ('application', 'review', 'job') and submit_button(frame))):
            if attempted and flow.account.status():
                flow.account.mark('signed_in')
            return flow.handoff_walk()
        if current in ('candidate', 'profile', 'questions') and frame.locator('form:visible').count():
            return flow.stop('iCIMS needs another step in the employer portal before final review.')
        if current == 'job' and not opened:
            links = frame.get_by_role('link', name=ENTRY).evaluate_all('links => links.map(link => link.href)')
            targets = {url for url in links if url and step(url, posting) in ('login', 'application', 'candidate')}
            if len(targets) > 1:
                return flow.stop('iCIMS shows several ways to apply. Choose one in the employer portal.')
            if targets:
                frame.goto(targets.pop(), wait_until='domcontentloaded', timeout=15000)
                opened = True
                deadline = monotonic() + 10
                continue
        page.wait_for_timeout(250)
    return flow.stop('iCIMS did not show a complete application for this job. Continue in the employer portal.')
