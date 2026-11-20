import json
from concurrent.futures import ThreadPoolExecutor
import pytest
from fastapi.testclient import TestClient
from career_agent.api import create_app
from career_agent.store import Store
from career_agent.models import Preferences
from career_agent.harness import execute as execute_harness, retrieve
from support import OfflineProvider, fixtures

def execute(store, run, provider=None):
    return execute_harness(store, run, provider or OfflineProvider(), source_loader=lambda query, prefs: (fixtures(), []))
from career_agent.providers import ModelReply, AnthropicProvider


@pytest.fixture(autouse=True)
def no_live_calls(monkeypatch, tmp_path):
    monkeypatch.setattr('career_agent.config.ROOT', tmp_path)
    monkeypatch.setenv("CAREER_ALLOW_LIVE", "0")
    monkeypatch.setenv("CAREER_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CAREER_SEARCH_PROVIDER", "anthropic")


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path)


def queued(store, scope="one"):
    id = store.enqueue(scope, {"mode": "anthropic", "source": "greenhouse"})
    return id, store.claim()


def test_full_offline_harness_uses_tools_and_persists_episode(store):
    id, run = queued(store)
    execute(store, run)
    saved = store.runs("one")[0]
    assert saved["status"] == "completed"
    assert len(saved["jobs"]) == 3
    assert saved["assessments"] == [] and saved["result_type"] == "discovery"
    assert [e["payload"]["tool"] for e in store.events("one", id) if e["kind"] == "tool_result"] == ["search_jobs", "retrieve_memory", "submit_jobs"]
    assert store.episodes("one")[0]["id"] == id
    assert store.usage("one") == {"actual": 0, "held": 0}
    assert store.app_path != store.episode_path


def test_rerun_deduplicates_and_preserves_first_seen(store):
    _, run = queued(store)
    execute(store, run)
    before = {j["id"]: j["first_seen_at"] for j in store.all("one", "job")}
    _, run = queued(store)
    execute(store, run)
    assert {j["id"]: j["first_seen_at"] for j in store.all("one", "job")} == before


def test_scope_isolation_in_data_memory_and_traces(store):
    store.put("alice", "fact", "f1", {"text": "Python engineering", "confirmed": True})
    store.episode("alice", "ep1", "Python preference", {"reason": "Prefer Python", "job_id": "x"})
    store.event("alice", "run", "context", {"secret": "private"})
    assert store.all("bob", "fact") == []
    assert store.episodes("bob") == []
    assert store.events("bob", "run") == []
    assert store.all("bob", "proposal") == []
    assert retrieve(store, "bob", "Python", []) == {"facts": [], "episodes": [], "procedures": [], "agent_facts": []}


def test_feedback_stays_episodic_until_model_selects_memory(store):
    store.episode("one", "ep", "Dismissed job", {"reason": "This job requires too much travel", "job_id": "job"})
    assert store.all("one", "proposal") == []
    assert store.all("one", "fact") == []
    assert len(store.episodes("one")) == 1


def test_atomic_queue_deduplicates_concurrent_clicks(store):
    with ThreadPoolExecutor(max_workers=6) as pool:
        ids = list(pool.map(lambda _: store.enqueue("one", {"mode": "anthropic", "source": "greenhouse"}), range(6)))
    assert len(set(ids)) == 1
    assert store.claim()
    assert store.claim() is None


def test_recovery_preserves_interrupted_run_without_replaying(store):
    id, run = queued(store)
    store.event("one", id, "usage", {"input_tokens": 50})
    store.recover()
    assert store.runs("one")[0]["status"] == "interrupted"
    assert store.claim() is None
    assert len(store.events("one", id)) == 1


def test_profile_snapshot_does_not_change_after_edit(store):
    store.put("one", "fact", "f", {"text": "Original fact"})
    id, run = queued(store)
    store.put("one", "fact", "f", {"text": "Corrected fact"})
    assert "facts" not in run["payload"]["snapshot"]
    original = run["payload"]["snapshot"]["preferences"]["target_roles"]
    store.put("one", "settings", "preferences", Preferences(target_roles="Changed").model_dump())
    assert run["payload"]["snapshot"]["preferences"]["target_roles"] == original


def test_budget_reservation_is_atomic_and_counts_uncertain_calls(store):
    def attempt(_):
        try:
            return store.reserve("one", "run", .06, .1, .1)
        except ValueError:
            return None
    with ThreadPoolExecutor(max_workers=4) as pool:
        charges = list(pool.map(attempt, range(4)))
    assert sum(c is not None for c in charges) == 1
    assert store.usage("one")["held"] == .06
    store.settle("one", next(c for c in charges if c), .02)
    assert store.usage("one") == {"actual": .02, "held": 0}


def test_total_budget_covers_other_scopes(store):
    store.reserve("alice", "run-a", .09, .1, .1)
    with pytest.raises(ValueError):
        store.reserve("bob", "run-b", .02, .1, .1)


def test_live_is_disabled_before_client_is_created(store):
    with pytest.raises(ValueError, match="disabled"):
        AnthropicProvider(store, "one", "run")


class InvalidEvidenceProvider:
    name = "test"
    def __init__(self):
        self.calls = 0
    def respond(self, messages, tools, system, context):
        self.calls += 1
        if self.calls == 1:
            name, args = "search_jobs", {"query": "implementation"}
        else:
            name, args = "submit_assessments", {"items": [{"job_id": "fixture:implementation", "category": "direct", "explanation": "Invented experience", "evidence_ids": ["nonexistent"], "gaps": [], "constraint_status": "clear"}]}
        return ModelReply([{"type": "tool_use", "id": str(self.calls), "name": name, "input": args}])


def test_unconfirmed_evidence_rejected_and_loop_bounded(store):
    id, run = queued(store)
    provider = InvalidEvidenceProvider()
    execute(store, run, provider)
    assert provider.calls == 8
    assert store.runs("one")[0]["status"] == "partial"
    assert store.runs("one")[0]["stop_reason"] == "decision_limit"
    assert store.runs("one")[0]["assessments"] == []
    assert any(e["kind"] == "tool_error" for e in store.events("one", id))


def test_required_remote_is_not_silently_relaxed(store):
    store.put("one", "settings", "preferences", Preferences(remote="required").model_dump())
    _, run = queued(store)
    execute(store, run)
    result = store.runs("one")[0]
    assert len(result["jobs"]) == 2
    assert all(j["id"] != "fixture:solutions" for j in result["jobs"])
    assert result["status"] == "partial" and result["stop_reason"] == "no_progress"


def test_resume_is_available_without_manual_confirmation(tmp_path):
    app = create_app(tmp_path)
    client = TestClient(app)
    response = client.post("/documents", files={"file": ("resume.txt", b"Built a Python tool for reviewing fictional payroll records.", "text/plain")})
    assert response.status_code == 200
    public = client.get("/state").json()
    assert "facts" not in public and "episodes" not in public
    assert "procedures" not in public and "proposals" not in public
    assert public["documents"][0]["id"] == response.json()["id"]
    assert client.get("/state?developer=true").json()["facts"] == []
    assert client.post("/facts", json={"text": "Manual fact"}).status_code == 404
    app.state.store.enqueue("local-candidate", {"mode": "anthropic", "source": "greenhouse"})
    assert "documents" not in app.state.store.claim()["payload"]["snapshot"]
    assert app.state.store.all("local-candidate", "document")[0]["text"].startswith("Built a Python")
    assert "snapshot" not in client.get("/state").json()["runs"][0]


def test_api_rejects_external_origin_live_runs_and_bad_board_ids(tmp_path):
    client = TestClient(create_app(tmp_path))
    assert client.post("/runs", headers={"Origin": "https://evil.example"}, json={}).status_code == 403
    assert client.post("/runs", json={"mode": "anthropic", "source": "web"}).status_code == 409
    assert client.put("/preferences", json={"boards": ["../../private"]}).status_code == 422
    assert client.post("/runs", json={"source": "greenhouse"}).status_code == 409
    assert client.post("/documents", files={"file": ("bad.pdf", b"not a pdf", "application/pdf")}).status_code == 422


def test_api_feedback_records_episode_without_confirmation_queue(tmp_path):
    app = create_app(tmp_path)
    client = TestClient(app)
    created = {"id": app.state.store.enqueue("local-candidate", {"mode": "anthropic", "source": "greenhouse"})}
    execute(app.state.store, app.state.store.claim())
    response = client.post("/jobs/fixture:implementation/feedback", json={"decision": "saved", "reason": "I like hands-on implementation"})
    assert response.status_code == 200
    state = client.get("/state?developer=true").json()
    assert len(state["episodes"]) == 2
    assert app.state.store.all("local-candidate", "proposal") == []
    assert state["facts"] == []
    assert state["runs"][0]["id"] == created["id"]


def test_anthropic_budget_blocks_generation_before_create(store, monkeypatch):
    from types import SimpleNamespace
    import anthropic
    calls = []
    class Messages:
        def count_tokens(self, **kwargs):
            return SimpleNamespace(input_tokens=100)
        def create(self, **kwargs):
            calls.append(kwargs)
            raise AssertionError("Generation must not run beyond the budget")
    monkeypatch.setattr(anthropic, "Anthropic", lambda **kwargs: SimpleNamespace(messages=Messages()))
    for key, value in {"CAREER_ALLOW_LIVE": "1", "ANTHROPIC_API_KEY": "offline-test-key",
                       "CAREER_TOTAL_CAP_USD": "0.001", "CAREER_RUN_CAP_USD": "0.001",
                       "CAREER_OPPORTUNITY_MODEL": "test-model", "CAREER_INPUT_USD_PER_MTOK": "1",
                       "CAREER_OUTPUT_USD_PER_MTOK": "2"}.items():
        monkeypatch.setenv(key, value)
    provider = AnthropicProvider(store, "one", "run")
    with pytest.raises(ValueError, match="cap reached"):
        provider.respond([], [], "test", {})
    assert calls == []
    assert store.usage("one") == {"actual": 0, "held": 0}


def test_anthropic_success_settles_usage_without_logging_credentials(store, monkeypatch):
    from types import SimpleNamespace
    import anthropic
    class Messages:
        def count_tokens(self, **kwargs):
            return SimpleNamespace(input_tokens=100)
        def create(self, **kwargs):
            assert kwargs["max_tokens"] == 1800
            return SimpleNamespace(usage=SimpleNamespace(input_tokens=100, output_tokens=20), content=[])
    monkeypatch.setattr(anthropic, "Anthropic", lambda **kwargs: SimpleNamespace(messages=Messages()))
    for key, value in {"CAREER_ALLOW_LIVE": "1", "ANTHROPIC_API_KEY": "offline-test-key",
                       "CAREER_TOTAL_CAP_USD": "1", "CAREER_RUN_CAP_USD": "0.1",
                       "CAREER_OPPORTUNITY_MODEL": "test-model", "CAREER_INPUT_USD_PER_MTOK": "1",
                       "CAREER_OUTPUT_USD_PER_MTOK": "2"}.items():
        monkeypatch.setenv(key, value)
    provider = AnthropicProvider(store, "one", "run")
    reply = provider.respond([], [], "test", {})
    assert reply.cost == pytest.approx(.00014)
    assert store.usage("one")["held"] == 0
    assert "offline-test-key" not in json.dumps(store.events("one", "run"))


def test_source_adapter_keeps_updated_date_separate_and_rejects_arbitrary_urls(monkeypatch):
    import httpx
    from career_agent import sources
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"jobs": [{
        "id": 12, "title": "AI Implementation Engineer", "updated_at": "2026-11-01T00:00:00Z",
        "location": {"name": "Chicago"}, "absolute_url": "https://example.com/jobs/12",
        "content": "<p>Implement workflows with <strong>Python</strong>.</p>"}]}))
    original = httpx.Client
    monkeypatch.setattr(sources.httpx, "Client", lambda **kwargs: original(transport=transport, **kwargs))
    jobs, errors = sources.greenhouse(["testcompany"], "AI implementation")
    assert errors == []
    assert jobs[0]["source_posted_at"] is None
    assert jobs[0]["source_updated_at"] == "2026-11-01T00:00:00Z"
    assert jobs[0]["is_fixture"] is False
    assert "<strong>" not in jobs[0]["description"]
    with pytest.raises(ValueError):
        sources.greenhouse(["http://localhost:8000"], "AI")


class MemoryProvider:
    name = "test-memory-model"

    def __init__(self, source="episode", excerpt="a board was unavailable", kind="preference"):
        self.calls = 0
        self.source, self.excerpt, self.kind = source, excerpt, kind

    def respond(self, messages, tools, system, context):
        self.calls += 1
        if self.calls == 1:
            name, args = "retrieve_memory", {"query": "board unavailable"}
        elif self.calls == 2:
            name, args = "retain_memory", {"kind": self.kind, "text": "Useful retained learning", "source_id": self.source, "excerpt": self.excerpt}
        else:
            name, args = "submit_jobs", {"jobs": [], "summary": "No jobs"}
        return ModelReply([{"type": "tool_use", "id": str(self.calls), "name": name, "input": args}])


def memory_run(store, provider, mode="anthropic", user_feedback=False):
    store.put("one", "document", "resume", {"name": "resume.txt", "text": "Built Python tools"})
    store.episode("one", "episode", "Avoid repeating searches where a board was unavailable" if user_feedback else "Search failed because a board was unavailable", {"kind": "user_feedback"} if user_feedback else {})
    if user_feedback:
        store.put("one", "feedback", "job", {"job_id": "job", "episode_id": "episode", "remember": True, "decision": "comment"})
    store.enqueue("one", {"mode": mode, "source": "fixtures"})
    execute(store, store.claim(), provider)


def test_model_selects_semantic_memory_without_user_review(store):
    memory_run(store, MemoryProvider(), user_feedback=True)
    fact = store.all("one", "fact")[0]
    assert fact["source_id"] == "episode" and fact["origin"] == "model"
    assert "confirmed" not in fact
    assert store.all("one", "proposal") == []
    assert store.all("other", "fact") == []
    memory_run(store, MemoryProvider(), user_feedback=True)
    assert len(store.all("one", "fact")) == 1


def test_model_retains_scoped_procedural_lesson_from_episode(store):
    memory_run(store, MemoryProvider("episode", "a board was unavailable", "procedure"))
    lesson = store.all("one", "procedure")[0]
    assert lesson["agent"] == "opportunity"
    assert lesson["status"] == "proposed"
    assert store.snapshot("one")["procedures"] == []
    assert store.all("one", "fact") == []


@pytest.mark.parametrize("source,excerpt,kind", [("other-candidate-resume", "Built Python tools", "experience"), ("resume", "Invented qualification", "experience"), ("episode", "a board was unavailable", "experience")])
def test_memory_cannot_use_unknown_or_misclassified_sources(store, source, excerpt, kind):
    memory_run(store, MemoryProvider(source, excerpt, kind))
    assert store.all("one", "fact") == []
    assert any(e["kind"] == "tool_error" for e in store.events("one", store.runs("one")[0]["id"]))


def test_rehearsal_never_pretends_to_distill_model_memory(store):
    memory_run(store, MemoryProvider(), mode="rehearsal")
    assert store.all("one", "fact") == []


def test_small_search_limit_is_enforced_in_rehearsal(store):
    store.enqueue("one", {"mode": "anthropic", "source": "greenhouse", "max_results": 1})
    execute(store, store.claim())
    assert len(store.runs("one")[0]["jobs"]) == 1


def test_live_model_cannot_ignore_requested_result_limit(store):
    class OversizedProvider(OfflineProvider):
        def respond(self, messages, tools, system, context):
            return super().respond(messages, tools, system, {**context, "max_results": 10})
    store.enqueue("one", {"mode": "anthropic", "source": "greenhouse", "max_results": 1})
    execute(store, store.claim(), OversizedProvider())
    run = store.runs("one")[0]
    assert run["status"] == "partial" and run["jobs"] == []
    assert run["stop_reason"] == "no_progress"
    assert any("maximum results" in e["payload"].get("message", "") for e in store.events("one", run["id"]))


def test_result_limit_validation(tmp_path):
    client = TestClient(create_app(tmp_path))
    assert client.post("/runs", json={"max_results": 0}).status_code == 422
    assert client.post("/runs", json={"max_results": 21}).status_code == 422
