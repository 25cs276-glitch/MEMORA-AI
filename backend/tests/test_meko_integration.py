from __future__ import annotations

from contextlib import asynccontextmanager
import json
import sys
from types import ModuleType, SimpleNamespace
from uuid import UUID

import pytest

from agents.orchestrator import MEMORAOrchestrator
from agents.solution_agent import SolutionAgent
from agents.verification_agent import VerificationAgent
from integrations.meko_client import (
    MekoMCPClient,
    MekoSettings,
    MekoToolUnavailable,
    MekoUnavailable,
    conversation_id_for_source,
    extract_conversation_id,
    extract_search_hits,
)
from integrations.meko_outbox import enqueue_approved_learning, process_one
from models import CollectiveMemory, Ticket, User


def test_meko_settings_never_report_unconfigured_key_as_configured(monkeypatch):
    monkeypatch.setenv("MEKO_ENABLED", "true")
    monkeypatch.delenv("MEKO_API_KEY", raising=False)
    settings = MekoSettings.from_env()
    assert settings.enabled is False
    assert settings.configured is False
    assert settings.public_status()["reason"] == "missing_api_key"
    assert "api_key" not in settings.public_status()


def test_extract_search_hits_only_accepts_explicitly_verified_memory():
    payload = {
        "memory": {"status": "ok", "results": [
            {"id": "m1", "text": "Approved solution", "score": 0.99,
             "raw_similarity_score": 0.91,
             "metadata": {"source": "MEMORA-AI", "memora_verified": True,
                          "review_status": "approved", "category": "Network Issue"}},
            {"id": "m2", "text": "Conversation note", "score": 0.99,
             "metadata": {}},
        ]},
        "conversation": {"results": [{"text": "not a solution"}]},
    }
    hits = extract_search_hits(payload, "memory")
    assert len(hits) == 2
    assert hits[0]["verified"] is True
    assert hits[0]["score"] == 0.91  # cosine threshold ignores Meko's composite rank
    assert hits[1]["verified"] is False


def test_extract_search_hits_decodes_json_string_approval_metadata():
    hits = extract_search_hits({
        "results": [{
            "id": "meko-memory-1",
            "text": (
                "MEMORA_SOURCE_KEY: source-1\nTitle: WiFi\nCategory: Network Issue\n"
                "Problem: WiFi drops\nApproved solution: Reconnect the network."
            ),
            "metadata": json.dumps({
                "source": "MEMORA-AI",
                "source_key": "source-1",
                "memora_verified": True,
                "review_status": "approved",
            }),
        }]
    }, "memory")
    assert len(hits) == 1
    assert hits[0]["verified"] is True
    assert hits[0]["source_key"] == "source-1"
    assert hits[0]["solution"] == "Reconnect the network."


def test_extract_search_hits_accepts_live_meko_memory_search_shape():
    hits = extract_search_hits({
        "results": [{
            "id": "meko-memory-2",
            "memory": (
                "MEMORA_SOURCE_KEY: source-2\nTitle: WiFi\nCategory: Network Issue\n"
                "Problem: WiFi drops\nApproved solution: Reconnect to the campus SSID."
            ),
            "raw_similarity_score": 0.91,
            "metadata": {
                "source": "MEMORA-AI",
                "source_key": "source-2",
                "memora_verified": True,
                "review_status": "approved",
            },
        }]
    }, "memory")

    assert len(hits) == 1
    assert hits[0]["id"] == "meko-memory-2"
    assert hits[0]["verified"] is True
    assert hits[0]["score"] == 0.91
    assert hits[0]["solution"] == "Reconnect to the campus SSID."


def test_extract_search_hits_accepts_live_meko_context_bucket_shape():
    hits = extract_search_hits({
        "results": {
            "memory": [{
                "id": "meko-memory-3",
                "memory": (
                    "MEMORA_SOURCE_KEY: source-3\nTitle: WiFi\nCategory: Network Issue\n"
                    "Problem: WiFi drops\nApproved solution: Reconnect to the campus SSID."
                ),
                "raw_similarity_score": 0.88,
                "metadata": {
                    "source": "MEMORA-AI",
                    "source_key": "source-3",
                    "memora_verified": True,
                    "review_status": "approved",
                },
            }],
            "knowledge_base": [],
            "conversation": [],
        }
    }, "memory")

    assert len(hits) == 1
    assert hits[0]["verified"] is True
    assert hits[0]["source_key"] == "source-3"


def test_mcp_client_discovers_tools_and_filters_args(monkeypatch):
    captured = {}

    class FakeSession:
        def __init__(self, *_):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

        async def initialize(self):
            return None

        async def list_tools(self):
            return SimpleNamespace(tools=[
                SimpleNamespace(
                    name="context_search",
                    description="search",
                    inputSchema={"type": "object", "properties": {
                        "query": {"type": "string"},
                        "datapack_id": {"type": "string"},
                        "conversation_id": {"type": "string"},
                    }, "required": ["query", "conversation_id"]},
                ),
                SimpleNamespace(
                    name="memory_add",
                    description="add",
                    inputSchema={"type": "object", "properties": {
                        "text": {"type": "string"},
                        "datapack_id": {"type": "string"},
                        "conversation_id": {"type": "string"},
                        "agent_id": {"type": "string"},
                        "run_id": {"type": "string"},
                        "metadata": {"type": "string"},
                    }, "required": ["text", "conversation_id"]},
                ),
                SimpleNamespace(
                    name="conversation_create",
                    description="create conversation",
                    inputSchema={"type": "object", "properties": {
                        "session_id": {"type": "string"},
                        "title": {"type": "string"},
                        "datapack_id": {"type": "string"},
                        "agent_id": {"type": "string"},
                        "metadata": {"type": "string"},
                    }, "required": ["session_id", "title"]},
                ),
            ])

        async def call_tool(self, name, arguments):
            captured.setdefault("calls", []).append((name, arguments))
            if name == "conversation_create":
                return SimpleNamespace(
                    isError=False,
                    structuredContent={"conversation_id": "51cafe83-6a1a-4c64-98a7-a943bb331731"},
                )
            return SimpleNamespace(isError=False, structuredContent={"memory": {"results": []}})

    @asynccontextmanager
    async def fake_transport(url, **kwargs):
        captured["url"] = url
        captured["headers"] = kwargs["http_client"].headers
        yield object(), object(), None

    mcp = ModuleType("mcp")
    mcp.ClientSession = FakeSession
    client_module = ModuleType("mcp.client")
    streamable_module = ModuleType("mcp.client.streamable_http")
    streamable_module.streamable_http_client = fake_transport
    client_module.streamable_http = streamable_module
    mcp.client = client_module
    monkeypatch.setitem(sys.modules, "mcp", mcp)
    monkeypatch.setitem(sys.modules, "mcp.client", client_module)
    monkeypatch.setitem(sys.modules, "mcp.client.streamable_http", streamable_module)
    settings = MekoSettings(api_key="mock-key", enabled=True)
    client = MekoMCPClient(settings)
    result = client.context_search("test query")
    assert result["memory"]["results"] == []
    search_call = captured["calls"][0]
    assert search_call[0] == "context_search"
    assert search_call[1]["query"] == "test query"
    assert search_call[1]["datapack_id"] == settings.datapack_id
    UUID(search_call[1]["conversation_id"])

    conversation_id = "51cafe83-6a1a-4c64-98a7-a943bb331731"
    client.memory_add(
        "Approved solution",
        conversation_id=conversation_id,
        source_key="source-1",
        ticket_id=1,
        local_memory_id=2,
        category="Network Issue",
    )
    add_call = captured["calls"][1]
    assert add_call[0] == "memory_add"
    assert add_call[1]["conversation_id"] == conversation_id
    assert add_call[1]["text"] == "Approved solution"
    assert json.loads(add_call[1]["metadata"])["review_status"] == "approved"
    conversation_result = client.create_conversation(
        "stable-session",
        "Approved learning",
        metadata={"source": "MEMORA-AI"},
    )
    conversation_call = captured["calls"][2]
    assert conversation_call[0] == "conversation_create"
    assert conversation_call[1]["session_id"] == "stable-session"
    assert json.loads(conversation_call[1]["metadata"]) == {"source": "MEMORA-AI"}
    assert extract_conversation_id(conversation_result) == conversation_id
    assert conversation_id_for_source("same-source") == conversation_id_for_source("same-source")
    UUID(conversation_id_for_source("same-source"))
    assert conversation_id_for_source("same-source") != conversation_id_for_source("other-source")
    assert extract_conversation_id({"conversation": {"id": conversation_id}}) == conversation_id
    assert extract_conversation_id({
        "id": settings.datapack_id,
        "conversation": {"id": conversation_id},
    }) == conversation_id
    assert captured["headers"]["Authorization"] == "Bearer mock-key"
    assert captured["headers"]["User-Agent"]


class FakeMeko:
    def __init__(self, hits=None, unavailable=False):
        self.settings = MekoSettings(api_key="mock", enabled=True)
        self.hits = hits
        self.unavailable = unavailable
        self.context_queries = []

    def context_search(self, query, **_kwargs):
        self.context_queries.append(query)
        if self.unavailable:
            raise MekoUnavailable("offline")
        return {"memory": {"results": self.hits or []}}

    def memory_search(self, query, **_kwargs):
        return {"results": self.hits or []}

    def knowledgebase_search(self, query, **_kwargs):
        return {"knowledge_base": {"results": []}}


class FakeLocalRetrieval:
    def __init__(self):
        self.calls = 0

    def retrieve_memory(self, **kwargs):
        self.calls += 1
        return {"memory": None, "memory_found": False, "similarity_score": 0.0}


def make_orchestrator(meko, local):
    def generate_solution(*, retrieved_memory=None, **_):
        if retrieved_memory is not None:
            return {
                "solution": retrieved_memory.solution,
                "source": "Meko Memory" if getattr(retrieved_memory, "memory_source", None) == "meko_memory" else "Collective Memory",
                "memory_used": True,
                "generation_method": "memory",
            }
        return {"solution": "Generated solution", "source": "Ollama", "generation_method": "ollama"}

    return MEMORAOrchestrator(
        ticket_analysis_agent=SimpleNamespace(analyze_ticket=lambda **_: {
            "category": "Network Issue", "priority": "Medium"
        }),
        memory_retrieval_agent=local,
        solution_agent=SimpleNamespace(generate_solution=generate_solution),
        verification_agent=SimpleNamespace(verify_solution=lambda **_: {
            "verified": False, "decision": "needs_human_review", "confidence": 0.4
        }),
        meko_client=meko,
    )


def test_orchestrator_prefers_verified_meko_and_does_not_query_postgres():
    local = FakeLocalRetrieval()
    meko = FakeMeko(hits=[{
        "id": "remote-1", "title": "VPN disconnect", "solution": "Approved steps",
        "raw_similarity_score": 0.9, "verified": True, "metadata": {
            "source": "MEMORA-AI", "memora_verified": True,
            "review_status": "approved", "category": "Network Issue",
        },
    }])
    result = make_orchestrator(meko, local).process_ticket(
        "VPN disconnect", "VPN disconnects", "Network Issue", db=object()
    )
    assert result["memory_source"] == "meko_memory"
    assert result["meko_memory_id"] == "remote-1"
    assert result["solution_details"]["solution"] == "Approved steps"
    assert local.calls == 0
    assert meko.context_queries == [
        "Title: VPN disconnect\nCategory: Network Issue\nProblem: VPN disconnects"
    ]


def test_orchestrator_reuses_verified_meko_memory_without_cosine():
    local = FakeLocalRetrieval()
    meko = FakeMeko(hits=[{
        "id": "remote-unscored", "title": "WiFi disconnect",
        "solution": "Forget the network and reconnect.",
        "metadata": {
            "source": "MEMORA-AI", "memora_verified": True,
            "review_status": "approved", "category": "Network Issue",
        },
    }])
    orchestrator = MEMORAOrchestrator(
        ticket_analysis_agent=SimpleNamespace(analyze_ticket=lambda **_: {
            "category": "Network Issue", "priority": "Medium"
        }),
        memory_retrieval_agent=local,
        solution_agent=SolutionAgent(),
        verification_agent=VerificationAgent(),
        meko_client=meko,
    )
    result = orchestrator.process_ticket(
        "Laptop WiFi", "Laptop keeps losing WiFi", "Network Issue", db=object()
    )
    assert result["memory_source"] == "meko_memory"
    assert result["meko_memory_id"] == "remote-unscored"
    assert result["similarity_score"] is None
    assert result["solution_details"]["solution"] == "Forget the network and reconnect."
    assert result["solution_source"] == "Meko Memory"
    assert result["verification"]["verified"] is True
    assert local.calls == 0


def test_orchestrator_falls_back_to_postgres_when_meko_unavailable():
    local = FakeLocalRetrieval()
    result = make_orchestrator(FakeMeko(unavailable=True), local).process_ticket(
        "VPN disconnect", "VPN disconnects", "Network Issue", db=object()
    )
    assert result["meko_status"] == "unavailable"
    assert result["memory_source"] == "none"
    assert local.calls == 1


def test_outbox_coalesces_duplicate_pending_memory_write(db_session):
    user = User(username="reviewer", email="reviewer@example.test", full_name="Reviewer", password_hash="x")
    db_session.add(user)
    db_session.flush()
    ticket = Ticket(title="VPN issue", description="VPN drops", category="Network Issue", created_by=user.id)
    db_session.add(ticket)
    db_session.flush()
    memory = CollectiveMemory(title="VPN", problem_pattern="VPN drops", category="Network Issue", solution="Reset client", verified=True)
    db_session.add(memory)
    db_session.flush()

    one = enqueue_approved_learning(db_session, ticket_id=ticket.id, memory_id=memory.id,
        actor_id=user.id, title=memory.title, problem_pattern=memory.problem_pattern,
        solution="First approved solution", category=memory.category)
    two = enqueue_approved_learning(db_session, ticket_id=ticket.id + 1, memory_id=memory.id,
        actor_id=user.id, title=memory.title, problem_pattern=memory.problem_pattern,
        solution="Updated approved solution", category=memory.category)
    assert one.id == two.id
    assert two.memory_text.endswith("Updated approved solution")


class FakeOutboxClient:
    def __init__(self, fail=False, ambiguous_failure=False):
        self.settings = MekoSettings(api_key="mock", enabled=True)
        self.fail = fail
        self.ambiguous_failure = ambiguous_failure
        self.added = 0
        self.saved = None

    def memory_search(self, query, limit=10, **_kwargs):
        if self.saved and self.saved["source_key"] in query:
            return {"results": [self.saved]}
        return {"results": []}

    def create_conversation(self, session_id, title, *, metadata=None):
        return {"conversation_id": "51cafe83-6a1a-4c64-98a7-a943bb331731"}

    def memory_add(self, text, **kwargs):
        self.added += 1
        if self.ambiguous_failure:
            self.saved = {
                "id": "meko-ambiguous-1",
                "text": text,
                "source_key": kwargs["source_key"],
                "metadata": json.dumps({
                    "source": "MEMORA-AI",
                    "source_key": kwargs["source_key"],
                    "memora_verified": True,
                    "review_status": "approved",
                }),
            }
            raise MekoUnavailable("The remote write may have succeeded.")
        if self.fail:
            raise MekoUnavailable("offline")
        return {"memory_id": "meko-1"}

    def promote(self, ids):
        return {"promoted": ids}


def test_outbox_success_and_failure_retry_state(db_session):
    user = User(username="reviewer2", email="reviewer2@example.test", full_name="Reviewer", password_hash="x")
    db_session.add(user)
    db_session.flush()
    ticket = Ticket(title="Printer", description="Printer jam", category="Hardware Issue", created_by=user.id)
    db_session.add(ticket)
    db_session.flush()
    memory = CollectiveMemory(title="Printer jam", problem_pattern="Paper jam", solution="Clear path", verified=True)
    db_session.add(memory)
    db_session.flush()
    row = enqueue_approved_learning(db_session, ticket_id=ticket.id, memory_id=memory.id,
        actor_id=user.id, title=memory.title, problem_pattern=memory.problem_pattern,
        solution=memory.solution, category=memory.category)
    db_session.commit()
    success_client = FakeOutboxClient()
    assert process_one(db_session, success_client) is True
    db_session.refresh(row)
    assert row.status == "succeeded"
    assert row.meko_memory_id == "meko-1"

    # A second local memory demonstrates failure persistence without rolling
    # back its already-committed approved solution.
    another_ticket = Ticket(title="Browser", description="Browser slow", category="Website Performance", created_by=user.id)
    db_session.add(another_ticket)
    db_session.flush()
    another_memory = CollectiveMemory(title="Browser", problem_pattern="Browser slow", solution="Clear cache", verified=True)
    db_session.add(another_memory)
    db_session.flush()
    retry_row = enqueue_approved_learning(db_session, ticket_id=another_ticket.id,
        memory_id=another_memory.id, actor_id=user.id, title=another_memory.title,
        problem_pattern=another_memory.problem_pattern, solution=another_memory.solution,
        category=another_memory.category)
    db_session.commit()
    assert process_one(db_session, FakeOutboxClient(fail=True)) is True
    db_session.refresh(retry_row)
    assert retry_row.status == "retry"
    assert retry_row.attempts == 1
    assert retry_row.last_error == "MekoUnavailable"


def test_outbox_reconciles_ambiguous_remote_write_without_duplicate(db_session):
    user = User(username="reviewer3", email="reviewer3@example.test",
                full_name="Reviewer", password_hash="x")
    db_session.add(user)
    db_session.flush()
    ticket = Ticket(title="WiFi", description="WiFi disconnects",
                    category="Network Issue", created_by=user.id)
    db_session.add(ticket)
    db_session.flush()
    memory = CollectiveMemory(
        title="WiFi disconnects",
        problem_pattern="WiFi disconnects",
        solution="Reconnect to the network",
        verified=True,
    )
    db_session.add(memory)
    db_session.flush()
    row = enqueue_approved_learning(
        db_session,
        ticket_id=ticket.id,
        memory_id=memory.id,
        actor_id=user.id,
        title=memory.title,
        problem_pattern=memory.problem_pattern,
        solution=memory.solution,
        category=memory.category,
    )
    db_session.commit()
    client = FakeOutboxClient(ambiguous_failure=True)

    assert process_one(db_session, client) is True
    db_session.refresh(row)
    assert row.status == "retry"
    assert row.attempts == 1
    assert client.added == 1

    row.next_attempt_at = None
    db_session.commit()
    assert process_one(db_session, client) is True
    db_session.refresh(row)
    assert row.status == "succeeded"
    assert row.meko_memory_id == "meko-ambiguous-1"
    assert row.attempts == 2
    assert client.added == 1
