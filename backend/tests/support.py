from career_agent.providers import ModelReply

class OfflineProvider:
    name = "scripted-rehearsal"

    def respond(self, messages, tools, system, context):
        calls = sum(1 for m in messages if m["role"] == "assistant")
        if calls == 0:
            name, args = "search_jobs", {"query": context["preferences"]["target_roles"]}
        elif calls == 1:
            name, args = "retrieve_memory", {"query": context["preferences"]["target_roles"]}
        else:
            jobs = context["jobs"]
            name = "submit_jobs"
            if context['preferences']['remote'] == 'required':
                jobs = [j for j in jobs if j['remote_status'] == 'remote']
            args = {"jobs": [discovery_item(j) for j in jobs[:context.get("max_results", 3)]], 'summary': 'Matching discovery results'}
        return ModelReply([{"type": "tool_use", "id": f"rehearsal-{calls}", "name": name, "input": args}])



from career_agent.store import now

def fixtures():
    specs = [
        ("implementation", "AI Implementation Specialist", "Northstar Labs (fictional)", "Remote · US", "Implement AI workflows with customers. Map processes, prototype integrations in Python, and train users. Experience with APIs, stakeholder communication and change management required.", ["Python", "APIs", "Customer onboarding"]),
        ("solutions", "Solutions Engineer, AI", "Fieldwork AI (fictional)", "Chicago · Hybrid", "Run technical discovery, build proof-of-concept integrations and explain AI systems to customers. Python and API experience; customer-facing experience preferred.", ["Technical discovery", "Python", "Demos"]),
        ("adoption", "AI Adoption Consultant", "Common Ground (fictional)", "Remote · US", "Help teams adopt AI tools. Design training, document workflows and measure adoption. Experience with process improvement and facilitation.", ["Training", "Workflows", "Adoption"]),
    ]
    return [{"id": f"fixture:{id}", "title": title, "company": company, "location": location,
             "description": desc + " Responsibilities include working collaboratively with the project delivery team.", "tags": tags, "url": f"https://employer.example/jobs/{id}", "source": "fixture", "is_fixture": True,
             "source_posted_at": None, "last_checked_at": now(), "availability": "sample",
             "remote_status": "remote" if "Remote" in location else "hybrid"}
            for id, title, company, location, desc, tags in specs]


def discovery_item(row):
    return {'source_id': row['id'], 'url': row['url'], 'title': row['title'],
            'company': row.get('company', 'Acme'), 'location': row.get('location', 'Chicago'),
            'remote_status': row.get('remote_status', 'unknown'),
            'description': row.get('description', row.get('content', ''))[:300],
            'reason': 'Matches the requested role.',
            'evidence_quote': row.get('content', row.get('description', ''))[:60], 'unknowns': []}


class BatchProvider:
    name = 'scripted-test'
    def __init__(self): self.calls = 0
    def respond(self, messages, tools, system, context):
        self.calls += 1
        if self.calls == 1: name, args = 'search_jobs', {'query': 'project manager Chicago'}
        elif self.calls == 2: name, args = 'read_postings', {'source_ids': [j['id'] for j in context['jobs']]}
        else: name, args = 'submit_jobs', {'jobs': [discovery_item(j) for j in context['jobs'][:context['max_results']]], 'summary': 'Matching jobs'}
        return ModelReply([{'type': 'tool_use', 'id': str(self.calls), 'name': name, 'input': args}])


def read_test_pages(leads):
    from career_agent.postings import inspect_posting
    return [inspect_posting(l, l['content'] + ' Requirements and responsibilities: coordinate implementation projects with customers. ' * 3) for l in leads]
