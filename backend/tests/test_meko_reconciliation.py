from types import SimpleNamespace
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy.orm import Session

from integrations.meko_client import MekoUnavailable, parse_approved_memory_text
from integrations.meko_outbox import (
    _confirmed_operation, _find_marker, enqueue_approved_learning, process_one,
)
from models import CollectiveMemory, MekoMemoryOutbox, Ticket, User
from tests.test_text_memory_postgres import pg_engine  # shared disposable PostgreSQL fixture


def hit(key, remote_id="remote-1", marker=None):
    return {"id": remote_id,
            "text": f"MEMORA_SOURCE_KEY: {marker or key}\nApproved solution: Fix",
            "metadata": {"source": "MEMORA-AI", "source_key": key}}


@pytest.mark.parametrize("other", ["ticket-10", "ticket-1-extra", "prefix-ticket-1"])
def test_marker_requires_exact_key(other):
    assert _find_marker({"results": [hit(other)]}, "ticket-1") is None


def test_marker_does_not_match_solution_or_remote_id():
    item = {"id": "ticket-1", "text": "Approved solution mentions ticket-1"}
    assert _find_marker({"results": [item]}, "ticket-1") is None
    assert _find_marker({"results": [hit("ticket-1")]}, "ticket-1") == "remote-1"
    assert _find_marker({"results": [{"id": "remote-2",
        "text": "MEMORA_SOURCE_KEY: ticket-1\nApproved solution: Fix"}]}, "ticket-1") == "remote-2"


@pytest.mark.parametrize("payload", [
    None, {}, {"error": "unavailable"}, {"results": "invalid"},
    {"results": [None]}, {"results": [hit("ticket-1", marker="ticket-10")]},
    {"results": [hit("ticket-1", remote_id="")]},
    {"results": [{**hit("ticket-1"), "memory_id": "remote-10"}]},
    {"results": [hit("ticket-1", "a"), hit("ticket-1", "b")]},
])
def test_ambiguous_search_does_not_authorize_a_new_write(payload):
    with pytest.raises(MekoUnavailable):
        _find_marker(payload, "ticket-1")


def test_empty_marker_is_safe_to_parse():
    assert parse_approved_memory_text("MEMORA_SOURCE_KEY: ")["source_key"] == ""


@pytest.mark.parametrize("operation,response,expected", [
    ("update", {"id": "remote-10"}, False),
    ("update", {"id": "remote-1"}, True),
    ("update", {"error": "failed", "success": True}, False),
    ("promote", {"promoted": ["remote-10"]}, False),
    ("promote", {"promoted": ["remote-1"]}, True),
    ("promote", {}, False),
    ("promote", {"id": "remote-1"}, False),
    ("promote", {"id": "remote-1", "promoted": False}, False),
    ("promote", {"id": "wrong", "success": True}, False),
])
def test_operation_confirmation_uses_exact_id(operation, response, expected):
    assert _confirmed_operation(response, "remote-1", operation) is expected


class FakeProvider:
    def __init__(self):
        self.settings = SimpleNamespace(timeout=5, promote_approved_memories=False)
        self.saved = []
        self.adds = 0
        self.ambiguous = False
        self.bad_search = False

    def create_conversation(self, *args, **kwargs):
        return {"conversation_id": "51cafe83-6a1a-4c64-98a7-a943bb331731"}

    def memory_search(self, *args, **kwargs):
        return {} if self.bad_search else {"results": self.saved}

    def memory_add(self, text, **kwargs):
        self.adds += 1
        self.saved.append({"id": "remote-1", "text": text,
                           "metadata": {"source": "MEMORA-AI", "source_key": kwargs["source_key"]}})
        if self.ambiguous:
            raise MekoUnavailable("Simulated interrupted response")
        return {"memory_id": "remote-1"}


def queued_memory(db_session):
    user = User(username="fixture", email="fixture@example.test", full_name="Fixture", password_hash="fixture")
    db_session.add(user)
    db_session.flush()
    ticket = Ticket(title="Printer", description="Paper jam", category="Hardware", created_by=user.id)
    memory = CollectiveMemory(title="Printer", problem_pattern="Paper jam", solution="Clear tray", verified=True)
    db_session.add_all([ticket, memory])
    db_session.flush()
    row = enqueue_approved_learning(db_session, ticket_id=ticket.id, memory_id=memory.id,
        actor_id=user.id, title=memory.title, problem_pattern=memory.problem_pattern,
        solution=memory.solution, category=memory.category)
    db_session.commit()
    return row


def test_retry_reconciles_exact_key_without_second_add(db_session):
    row = queued_memory(db_session)
    provider = FakeProvider()
    provider.ambiguous = True
    assert process_one(db_session, provider)
    db_session.refresh(row)
    assert row.status == "retry" and provider.adds == 1
    row.next_attempt_at = None
    db_session.commit()
    assert process_one(db_session, provider)
    db_session.refresh(row)
    assert row.status == "succeeded" and row.meko_memory_id == "remote-1"
    assert provider.adds == 1 and row.attempts == 2
    assert db_session.query(MekoMemoryOutbox).count() == 1


def test_malformed_search_never_triggers_add(db_session):
    row = queued_memory(db_session)
    provider = FakeProvider()
    provider.bad_search = True
    assert process_one(db_session, provider)
    db_session.refresh(row)
    assert row.status == "retry" and provider.adds == 0


def test_promotion_requires_acknowledgement_and_retry_does_not_add_again(db_session):
    row = queued_memory(db_session)
    provider = FakeProvider()
    provider.settings.promote_approved_memories = True
    provider.promote = lambda ids: {"promoted": ["remote-10"]}
    assert process_one(db_session, provider)
    db_session.refresh(row)
    assert row.status == "retry" and not row.shared and provider.adds == 1
    row.next_attempt_at = None
    db_session.commit()
    provider.promote = lambda ids: {"promoted": ids}
    assert process_one(db_session, provider)
    db_session.refresh(row)
    assert row.status == "succeeded" and row.shared and provider.adds == 1


def test_postgres_workers_claim_one_delivery(pg_engine):
    with Session(pg_engine) as setup:
        queued_memory(setup)
    provider = FakeProvider()
    barrier = Barrier(2, timeout=15)

    def work():
        with Session(pg_engine) as session:
            barrier.wait()
            return process_one(session, provider)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: work(), range(2)))
    assert sorted(results) == [False, True]
    assert provider.adds == 1
    with Session(pg_engine) as check:
        assert check.query(MekoMemoryOutbox).one().status == "succeeded"
