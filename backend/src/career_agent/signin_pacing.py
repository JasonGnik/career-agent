"""Space posting opens across workers and honor employer cooldowns without replaying writes."""
from email.utils import parsedate_to_datetime
from hashlib import sha256
from math import ceil
import os
from time import time, sleep
from urllib.parse import urlsplit

from .file_io import lock_exclusive, private_fd


def retry_after(value):
    try:
        return max(0, int(value))
    except (ValueError, TypeError):
        try:
            return max(0, parsedate_to_datetime(value).timestamp() - time())
        except (ValueError, TypeError, OverflowError, OSError):
            return 0


class SignInPace:
    def __init__(self, root, host):
        self.host = host
        self.path = root / ('.signin-' + sha256(host.encode()).hexdigest())
        self.limited = False
        self.attempt = 0

    def reserve(self, cooldown=0):
        with os.fdopen(private_fd(self.path, os.O_RDWR | os.O_CREAT), 'r+') as file:
            lock_exclusive(file)
            file.seek(0)
            until = float(file.read() or 0)
            now = time()
            if cooldown:
                until = max(until, now + cooldown)
            elif until > now:
                return until - now
            else:
                until = now + 2
            file.seek(0)
            file.write(str(until))
            file.truncate()
        return 0

    def observe(self, response):
        if (response.status == 429 and urlsplit(response.url).hostname == self.host
                and response.request.resource_type in ('document', 'fetch', 'xhr')):
            self.limited = True
            self.reserve(max(5 * 2**self.attempt, retry_after(response.headers.get('retry-after'))))

    def open(self, page, url):
        for self.attempt in range(3):
            while delay := self.reserve():
                if delay > 30:
                    raise ValueError(f'Employer rate limit (HTTP 429). Retry in {ceil(delay)} seconds.')
                sleep(delay)
            self.limited = False
            response = page.goto(url, wait_until='domcontentloaded', timeout=30000)
            if not response or response.status != 429:
                return response
            if not self.limited:
                self.observe(response)
            if response.headers.get('cf-mitigated') == 'challenge':
                return response
        raise ValueError('Employer rate limit (HTTP 429). Try again later.')
