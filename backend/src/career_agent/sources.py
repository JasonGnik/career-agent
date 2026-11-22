"""Public employer feeds. General web discovery uses the metered Anthropic adapter."""
import json
import re
from html.parser import HTMLParser
import httpx
from .store import now


class TextParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def plain(html):
    parser = TextParser()
    parser.feed(html)
    return " ".join(parser.parts)[:18000]


def public_feed(url, *, params=None, max_bytes=8_000_000):
    """Read a bounded JSON response from a caller-constructed public ATS endpoint."""
    with httpx.Client(timeout=20, follow_redirects=False) as client:
        with client.stream("GET", url, params=params) as response:
            response.raise_for_status()
            body = bytearray()
            for chunk in response.iter_bytes():
                body.extend(chunk)
                if len(body) > max_bytes:
                    raise ValueError("Source response exceeded size limit")
    return json.loads(body)


def greenhouse(boards, query, *, full_board=False, eu=False):
    jobs, failures = [], []
    words = set(re.findall(r"\w+", query.lower())) - {"roles", "jobs", "and", "the", "a"}
    for board in boards:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", board):
            raise ValueError("Board identifiers must contain only letters, digits, underscores or hyphens")
        try:
            host = "boards-api.eu.greenhouse.io" if eu else "boards-api.greenhouse.io"
            rows = public_feed(f"https://{host}/v1/boards/{board}/jobs",
                               params={"content": "true"}, max_bytes=40_000_000 if full_board else 8_000_000)["jobs"]
            for job in rows if full_board else rows[:1000]:
                if not full_board and not words.intersection(re.findall(r"\w+", job["title"].lower())):
                    continue
                location = job.get("location", {}).get("name", "Unknown")
                url = job.get("absolute_url", "")
                jobs.append({"id": f"greenhouse:{board}:{job['id']}", "title": job["title"],
                             "company": board, "location": location, "description": plain(job.get("content", "")),
                             "url": url if url.startswith("https://") else None, "tags": [], "source": "greenhouse",
                             "is_fixture": False, "source_posted_at": job.get("first_published"), "source_updated_at": job.get("updated_at"),
                             "last_checked_at": now(), "availability": "listed_at_source",
                             "remote_status": "unknown"})
        except httpx.HTTPStatusError as exc:
            reason = f"HTTP {exc.response.status_code}" if full_board else "Source unavailable or returned unsupported data"
            failures.append({"board": board, "reason": reason})
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            failures.append({"board": board, "reason": "Source unavailable or returned unsupported data"})
    return (jobs if full_board else jobs[:30]), failures
