from datetime import datetime, timedelta, timezone

from .applications import sync_gmail
from .google_tools import GoogleTools


def watch_receipts(store, scope, stop):
    google = GoogleTools(store.app_path.parent)
    checked = None
    connection = None
    delay = 0
    while not stop.wait(delay):
        instant = datetime.now(timezone.utc)
        delay = 120
        try:
            active = google.gmail_settings()
            if active != connection:
                connection, checked = active, None
            if active.get('provider') == 'composio':
                delay = 3600
            if not google.status(refresh=False)['connected']:
                checked = None
                delay = 30
                continue
            since = instant - timedelta(days=7)
            if checked:
                since = max(since, checked - timedelta(minutes=15))
            result = sync_gmail(store, scope, receipts_since=since)
            if not result['truncated']:
                checked = instant
        except (OSError, ValueError):
            continue
