"""Public employer feeds. General web discovery uses the metered Anthropic adapter."""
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


def greenhouse(boards, query):
    jobs, failures = [], []
    words = set(re.findall(r"\w+", query.lower())) - {"roles", "jobs", "and", "the", "a"}
    for board in boards:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", board):
            raise ValueError("Board identifiers must contain only letters, digits, underscores or hyphens")
        try:
            with httpx.Client(timeout=20, follow_redirects=False) as client:
                with client.stream("GET", f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs", params={"content": "true"}) as response:
                    response.raise_for_status()
                    chunks, size = [], 0
                    for chunk in response.iter_bytes():
                        size += len(chunk)
                        if size > 8_000_000:
                            raise ValueError("Source response exceeded size limit")
                        chunks.append(chunk)
            import json
            rows = json.loads(b"".join(chunks))["jobs"]
            for job in rows[:1000]:
                if not words.intersection(re.findall(r"\w+", job["title"].lower())):
                    continue
                location = job.get("location", {}).get("name", "Unknown")
                url = job.get("absolute_url", "")
                jobs.append({"id": f"greenhouse:{board}:{job['id']}", "title": job["title"],
                             "company": board, "location": location, "description": plain(job.get("content", "")),
                             "url": url if url.startswith("https://") else None, "tags": [], "source": "greenhouse",
                             "is_fixture": False, "source_posted_at": None, "source_updated_at": job.get("updated_at"),
                             "last_checked_at": now(), "availability": "listed_at_source",
                             "remote_status": "unknown"})
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            failures.append({"board": board, "reason": "Source unavailable or returned unsupported data"})
    return jobs[:30], failures
