"""Synthetic, deterministic dependencies for an offline walk through the same graph."""
import hashlib
import json
from datetime import datetime, timezone
from functools import partial

from ..providers import ModelReply
from .criteria import JobRecord
from .sources import DOMAINS, BoardSource, MyGreenhouse


class DemoSource:
    def __init__(self, route, demo):
        self.route, self.demo = route, demo

    def search(self, query, criteria, budget):
        # Bind the branch title to its synthetic employer feed.
        if self.route not in DOMAINS:
            location = criteria.locations[0] if criteria.locations else 'Remote, US'
            count = criteria.target_count if self.route == 'freehire_search' else 5
            return (JobRecord(f'Sample {self.route.split("_")[0]} {i}', query, location,
                              f'https://job-boards.greenhouse.io/synthetic-{self.route}/jobs/{i}', self.demo.posted_at,
                              'Synthetic job. ' + ' '.join(criteria.must_have_keywords), self.route, self.route,
                              remote_status='remote' if not criteria.locations else 'hybrid') for i in range(count))
        feed = partial(self.demo.feed, title=query)
        return BoardSource(self.route, self.demo.search, feed).search(query, criteria, budget)


class Demo:
    def __init__(self, criteria):
        self.criteria = criteria
        self.posted_at = datetime.now(timezone.utc).isoformat()

    def sources(self):
        sources = {route: DemoSource(route, self) for route in (*DOMAINS, 'freehire_search', 'linkedin_guest_search')}
        sources[MyGreenhouse.route] = MyGreenhouse()
        return sources

    def generate(self, messages, tools, system, *, stage, output_limit):
        if stage == 'finder_rewrite':
            seed = (self.criteria.seed_titles or self.criteria.target_roles)[0]
            titles = list(dict.fromkeys([*self.criteria.seed_titles, *(f'{prefix} {seed}' for prefix in
                          ('Associate', 'Junior', 'Business', 'Product', 'Operations', 'Reporting', 'Technical', 'Strategy'))]))
            value = {'titles': titles[:10]}
        else:
            context = json.loads(messages[0]['content'])
            posting = context['posting']
            score = 60 + int(hashlib.sha256(posting['board'].encode()).hexdigest()[:2], 16) % 40
            value = {'scores': dict.fromkeys(('technical', 'experience', 'behavioral', 'career'), score),
                     'strengths': ['The listed duties match the sample target role.'],
                     'gaps': ['Prior experience with the employer’s tooling is unclear.'],
                     'brief': 'Deliver projects with the sample team.',
                     'required_skills': [{'label': 'Project delivery', 'status': 'matched'}],
                     'preferred_skills': [],
                     'summary': f"Synthetic {posting['title']} opening at {posting['company']}.",
                     'criteria_checks': [dict(criterion=name, met=True, note='Synthetic match.')
                                         for name in context['requested_checks']],
                     'employment_type': None, 'salary': None}
        return ModelReply([{'type': 'text', 'text': json.dumps(value)}])

    def search(self, query, domains, criteria, route):
        prefix = hashlib.sha256(query.encode()).hexdigest()[:6]
        boards = [f'demo-cedar-{prefix}', *(f'demo-{prefix}-{i}' for i in range(4))]
        return [f'https://{domains[0]}/{board}' for board in boards], 0

    def feed(self, ats, board, *, title, eu=False):
        host = DOMAINS[ats + '_site_search'][0]
        path, senior_path = {
            'greenhouse': ('jobs/1234', 'jobs/1235'),
            'ashby': ('00000000-0000-4000-8000-000000000001', '00000000-0000-4000-8000-000000000002'),
        }[ats]
        team, sectors = {
            'greenhouse': ('Operations', ('Supply', 'Logistics', 'Energy', 'Transit')),
            'ashby': ('Product', ('Studio', 'Labs', 'Software', 'Analytics')),
        }[ats]
        names = ('Alder', 'Copperleaf', 'Juniper', 'Kestrel', 'Linden', 'Northwind', 'Tandem', 'Willow')
        digest = hashlib.sha256(board.encode()).digest()
        company = ('Cedar Works' if board.startswith('demo-cedar-')
                   else f'{names[digest[0] % len(names)]} {sectors[digest[1] % len(sectors)]}')
        location = (self.criteria.locations[0] if self.criteria.locations else
                    'Remote ' + next(iter(self.criteria.remote_regions), 'worldwide'))
        posting = dict(company=company, title=f'{title}, {team}', url=f'https://{host}/{board}/{path}',
                       location=location,
                       source_posted_at=datetime.now(timezone.utc).date().isoformat(),
                       description='Example employer duties include reporting. ' + ', '.join(self.criteria.must_have_keywords))
        if self.criteria.local_workplace and self.criteria.locations:
            posting['remote_status'] = self.criteria.local_workplace[0].lower().replace('-', '')
        if self.criteria.max_years_required is None:
            return [posting], []
        senior = {**posting, 'title': 'Senior ' + posting['title'], 'url': f'https://{host}/{board}/{senior_path}',
                  'description': posting['description'] + f'. Requires {self.criteria.max_years_required + 1}+ years of experience.'}
        return [senior, posting], []
