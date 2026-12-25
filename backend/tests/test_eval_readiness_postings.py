import csv
from pathlib import Path
import re
from urllib.parse import urlsplit


def test_public_postings():
    path = Path(__file__).parents[2] / 'evals/readiness/postings.csv'
    with path.open(encoding='utf-8') as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == len({r['id'] for r in rows}) == len({r['url'] for r in rows}) == 284
    assert len({r['ats'] for r in rows}) == 14
    for row in rows:
        assert re.fullmatch('[a-z0-9]+', row['id'])
        assert row['domain'] and row['ats']
        url = urlsplit(row['url'])
        assert url.scheme == 'https' and url.hostname and not url.username and not url.fragment
        assert not url.query or (row['ats'] == 'taleo' and re.fullmatch('job=[0-9]+', url.query))
