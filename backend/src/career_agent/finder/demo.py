"""Synthetic, deterministic dependencies for an offline walk through the same graph."""
import hashlib
import json
import os
import time
from datetime import datetime, timezone
from functools import partial

from ..providers import ModelReply
from .sources import DOMAINS, BoardSource, MyGreenhouse


class DemoSource:
    def __init__(self, route, demo):
        self.route, self.demo = route, demo

    def search(self, query, criteria, budget):
        # Bind the title to this branch's feed, including when its iterator resumes on another thread.
        feed = partial(self.demo.feed, title=query)
        return BoardSource(self.route, self.demo.search, feed).search(query, criteria, budget)


class Demo:
    def __init__(self, criteria):
        self.criteria = criteria
        self.delay_ms = int(os.environ.get('CAREER_FINDER_DEMO_DELAY_MS', '600'))
        if self.delay_ms < 0:
            raise ValueError('CAREER_FINDER_DEMO_DELAY_MS must be nonnegative')

    def pause(self):
        if self.delay_ms:
            time.sleep(self.delay_ms / 1000)

    def sources(self):
        sources = {route: DemoSource(route, self) for route in DOMAINS}
        sources[MyGreenhouse.route] = MyGreenhouse()
        return sources

    def generate(self, messages, tools, system, *, stage, output_limit):
        self.pause()
        if stage == 'finder_rewrite':
            seed = self.criteria.seed_titles[0]
            titles = list(dict.fromkeys([*self.criteria.seed_titles, *(f'{prefix} {seed}' for prefix in
                          ('Associate', 'Junior', 'Business', 'Product', 'Operations', 'Reporting', 'Technical', 'Strategy'))]))
            value = {'titles': titles[:10]}
        else:
            posting = json.loads(messages[0]['content'])['posting']
            stretch = int(hashlib.sha256(posting['board'].encode()).hexdigest()[:2], 16) % 3 == 0
            value = {'tier': 'stretch' if stretch else 'fit', 'score': 72 if stretch else 88,
                     'reason': 'Synthetic example of a plausible step up.' if stretch else
                               'Synthetic example of a direct role match.'}
        return ModelReply([{'type': 'text', 'text': json.dumps(value)}])

    def search(self, query, domains, criteria, route):
        self.pause()
        prefix = hashlib.sha256(query.encode()).hexdigest()[:6]
        boards = [f'demo-cedar-{prefix}', *(f'demo-{prefix}-{i}' for i in range(4))]
        return [f'https://{domains[0]}/{board}' for board in boards], 0

    def feed(self, ats, board, *, title, eu=False):
        self.pause()
        host = DOMAINS[ats + '_site_search'][0]
        path, senior_path = {
            'greenhouse': ('jobs/1234', 'jobs/1235'),
            'ashby': ('00000000-0000-4000-8000-000000000001', '00000000-0000-4000-8000-000000000002'),
            'lever': ('example-opening', 'example-senior-opening'),
        }[ats]
        team, sectors = {
            'greenhouse': ('Operations', ('Supply', 'Logistics', 'Energy', 'Transit')),
            'ashby': ('Product', ('Studio', 'Labs', 'Software', 'Analytics')),
            'lever': ('Client Services', ('Partners', 'Advisory', 'Research', 'Design')),
        }[ats]
        names = ('Alder', 'Copperleaf', 'Juniper', 'Kestrel', 'Linden', 'Northwind', 'Tandem', 'Willow')
        digest = hashlib.sha256(board.encode()).digest()
        company = ('Cedar Works' if board.startswith('demo-cedar-')
                   else f'{names[digest[0] % len(names)]} {sectors[digest[1] % len(sectors)]}')
        posting = dict(company=company, title=f'{title}, {team}', url=f'https://{host}/{board}/{path}',
                       location=next(iter(self.criteria.locations), 'Example City'),
                       source_posted_at=datetime.now(timezone.utc).date().isoformat(),
                       description='Example employer duties include reporting. ' + ', '.join(self.criteria.must_have_keywords))
        if self.criteria.max_years_required is None:
            return [posting], []
        senior = {**posting, 'title': 'Senior ' + posting['title'], 'url': f'https://{host}/{board}/{senior_path}',
                  'description': posting['description'] + f'. Requires {self.criteria.max_years_required + 1}+ years of experience.'}
        return [senior, posting], []
