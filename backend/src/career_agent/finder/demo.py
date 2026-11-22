"""Synthetic, deterministic dependencies for an offline walk through the same graph."""
import hashlib
import json
from datetime import datetime, timezone

from ..providers import ModelReply
from .sources import DOMAINS


class Demo:
    def __init__(self, criteria):
        self.criteria = criteria

    def generate(self, messages, tools, system, *, stage, output_limit):
        if stage == 'finder_rewrite':
            seed = self.criteria.seed_titles[0]
            titles = list(dict.fromkeys([*self.criteria.seed_titles, *(f'{prefix} {seed}' for prefix in
                          ('Associate', 'Junior', 'Business', 'Product', 'Operations', 'Reporting', 'Technical', 'Data'))]))
            value = {'titles': titles[:10]}
        else:
            posting = json.loads(messages[0]['content'])['posting']
            stretch = int(hashlib.sha256(posting['board'].encode()).hexdigest()[:2], 16) % 3 == 0
            value = {'tier': 'stretch' if stretch else 'fit', 'score': 72 if stretch else 88,
                     'reason': 'Synthetic example of a plausible step up.' if stretch else
                               'Synthetic example of a direct role match.'}
        return ModelReply([{'type': 'text', 'text': json.dumps(value)}])

    def search(self, query, domains, criteria, route):
        prefix = hashlib.sha256(query.encode()).hexdigest()[:6]
        return [f'https://{domains[0]}/demo-{prefix}-{i}' for i in range(4)], 0

    def feed(self, ats, board, *, eu=False):
        host = DOMAINS[ats + '_site_search'][0]
        path = {'greenhouse': 'jobs/1234', 'ashby': '00000000-0000-4000-8000-000000000001',
                'lever': 'example-opening'}[ats]
        return [dict(company=board, title=self.criteria.seed_titles[0], url=f'https://{host}/{board}/{path}',
                     location=next(iter(self.criteria.locations), 'Example City'),
                     source_posted_at=datetime.now(timezone.utc).date().isoformat(),
                     description='Example employer duties include reporting. ' + ', '.join(self.criteria.must_have_keywords))], []
