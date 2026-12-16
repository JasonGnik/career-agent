"""Compare history reads with the diagnostic snapshot on the same synthetic workspace."""
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

from fastapi.testclient import TestClient

from career_agent.api import LOCAL_SCOPE, create_app
from career_agent.store import Store


def measure(root):
    store = Store(root)
    for index in range(200):
        store.put(LOCAL_SCOPE, 'application', str(index), dict(
            job_id=str(index), job=dict(title='Junior Chef', company='Example', description='Prepare meals. ' * 200),
            status='submitted', version=1, events=[dict(status='submitted', occurred_at='2026-10-02T12:00:00Z',
                                                        origin='user_report')]))
    client = TestClient(create_app(root))
    times = {'/state': [], '/applications/history': []}
    for trial in range(11):
        for endpoint, samples in times.items():
            start = perf_counter()
            response = client.get(endpoint)
            elapsed = (perf_counter() - start) * 1000
            response.raise_for_status()
            body = response.json()
            assert len(body['applications']) == body['application_tracker']['totals']['submitted'] == 200
            if trial:
                samples.append(round(elapsed, 2))
            else:
                print(endpoint, len(response.content), 'bytes')
    for endpoint, samples in times.items():
        print(endpoint, median(samples), 'ms median', samples)


if __name__ == '__main__':
    with TemporaryDirectory() as directory:
        measure(Path(directory))
