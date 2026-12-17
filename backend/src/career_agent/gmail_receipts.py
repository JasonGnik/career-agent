from datetime import datetime, timedelta, timezone

from .applications import sync_gmail
from .google_tools import GoogleTools


def watch_receipts(store, scope, stop):
    google = GoogleTools(store.app_path.parent)
    checked = None
    connection = None
    page_token = None
    delay = 0
    while not stop.wait(delay):
        instant = datetime.now(timezone.utc)
        delay = 120
        try:
            active = google.gmail_settings()
            if active != connection:
                connection, checked, page_token = active, None, None
            if active.get('provider') == 'composio':
                delay = 3600
            if not google.status(refresh=False)['connected']:
                checked, page_token = None, None
                delay = 30
                continue
            if not page_token:
                started = instant
                since = instant - timedelta(days=7)
                if checked:
                    since = max(since, checked - timedelta(minutes=15))
            result = sync_gmail(store, scope, receipts_since=since, page_token=page_token)
            page_token = result.get('next_page')
            if not page_token:
                checked = started
        except (OSError, ValueError):
            page_token = None
