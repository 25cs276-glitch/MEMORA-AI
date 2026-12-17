from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import sessionmaker

import main
from models import CollectiveMemory, MemoryAudit, Ticket
from security import rate_limiter
from tests.conftest import cosine_sim, deterministic_embedding


@pytest.fixture()
def client(db_session, monkeypatch):
    """TestClient wired to isolated SQLite session and deterministic embeddings."""
    rate_limiter.reset()

    def override_get_db():
        try:
            yield db_session
        finally:
            pass

    monkeypatch.setattr(main, "generate_embedding", deterministic_embedding)
    monkeypatch.setattr(main, "calculate_similarity", cosine_sim)
    monkeypatch.setattr(main.memory_agent, "generate_embedding", deterministic_embedding)
    monkeypatch.setattr(main.memory_agent, "calculate_similarity", cosine_sim)

    def fake_ollama(*_args, **_kwargs):
        return (
            "Problem:\nCampus printer paper jam.\n\n"
            "Recommended Steps:\n"
            "1. Power off the printer and open the rear tray.\n"
            "2. Gently pull out stuck paper without tearing.\n"
            "3. Close the tray and run a test page.\n\n"
            "Escalation:\nContact campus IT hardware desk if error persists."
        )

    monkeypatch.setattr(main.solution_agent, "call_ollama", fake_ollama)

    main.app.dependency_overrides[main.get_db] = override_get_db
    # Ensure security.get_db uses the same override
    import security
    main.app.dependency_overrides[security.get_db] = override_get_db

    with TestClient(main.app, raise_server_exceptions=False) as test_client:
        yield test_client

    main.app.dependency_overrides.clear()


def _bootstrap_and_create_roles(client: TestClient):
    # 1. Bootstrap first Administrator
    boot = client.post(
        "/api/auth/bootstrap",
        json={
            "username": "admin_it",
            "email": "admin@college.edu",
            "full_name": "IT Admin",
            "password": "StrongPassword123!",
        },
    )
    assert boot.status_code == 201
    admin_token = boot.json()["access_token"]

    # Second bootstrap attempt must fail
    boot2 = client.post(
        "/api/auth/bootstrap",
        json={
            "username": "attacker",
            "email": "attacker@college.edu",
            "full_name": "Attacker",
            "password": "StrongPassword123!",
        },
    )
    assert boot2.status_code == 403

    # 2. Admin creates Reviewer & Support Agent
    rev = client.post(
        "/api/admin/users",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={
            "username": "reviewer_it",
            "email": "reviewer@college.edu",
            "full_name": "Senior Reviewer",
            "password": "StrongPassword123!",
            "role": "Reviewer",
        },
    )
    assert rev.status_code == 201

    agent = client.post(
        "/api/admin/users",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={
            "username": "agent_it",
            "email": "agent@college.edu",
            "full_name": "Helpdesk Agent",
            "password": "StrongPassword123!",
            "role": "Support Agent",
        },
    )
    assert agent.status_code == 201

    # 3. Regular user registers via public endpoint
    reg = client.post(
        "/api/auth/register",
        json={
            "username": "student1",
            "email": "student1@college.edu",
            "full_name": "Student One",
            "password": "StrongPassword123!",
        },
    )
    assert reg.status_code == 201
    assert reg.json()["user"]["role"] == "Regular User"

    rev_token = client.post(
        "/api/auth/login",
        json={"username": "reviewer_it", "password": "StrongPassword123!"},
    ).json()["access_token"]

    agent_token = client.post(
        "/api/auth/login",
        json={"username": "agent_it", "password": "StrongPassword123!"},
    ).json()["access_token"]

    user_token = reg.json()["access_token"]
    return {
        "admin": admin_token,
        "reviewer": rev_token,
        "agent": agent_token,
        "user": user_token,
    }


def test_rbac_and_backend_verification_enforcement(client):
    tokens = _bootstrap_and_create_roles(client)

    # Unauthenticated access rejected
    assert client.get("/api/tickets").status_code == 401
    assert client.post("/api/tickets", json={"title": "abc", "description": "abcde", "category": "Other"}).status_code == 401

    # Support Agent cannot create pre-verified memory
    resp = client.post(
        "/api/memories",
        headers={"Authorization": f"Bearer {tokens['agent']}"},
        json={
            "title": "Test memory",
            "problem_pattern": "Test pattern description",
            "category": "Software Issue",
            "solution": "1. Step one.\n2. Escalate.",
            "confidence": 90,
            "verified": True,
        },
    )
    assert resp.status_code == 403

    # Regular User creates a ticket
    created = client.post(
        "/api/tickets",
        headers={"Authorization": f"Bearer {tokens['user']}"},
        json={
            "title": "Printer paper jam in library",
            "description": "My printer is not printing and paper gets stuck inside.",
            "category": "Hardware Issue",
        },
    )
    assert created.status_code == 200
    ticket_id = created.json()["ticket_id"]

    # Regular User & Support Agent cannot approve solutions
    for role_key in ("user", "agent"):
        fb = client.post(
            f"/api/tickets/{ticket_id}/feedback",
            headers={"Authorization": f"Bearer {tokens[role_key]}"},
            json={"action": "accepted", "solution_text": "1. Fix.\n2. Escalate."},
        )
        assert fb.status_code == 403


def test_full_e2e_workflow_memory_creation_and_reuse(client, db_session):
    tokens = _bootstrap_and_create_roles(client)

    # 1. Submit new ticket -> No memory -> Ollama generates -> Needs human review
    t1 = client.post(
        "/api/tickets",
        headers={"Authorization": f"Bearer {tokens['user']}"},
        json={
            "title": "Printer paper jam error",
            "description": "Library printer not printing and paper stuck inside tray.",
            "category": "Hardware Issue",
        },
    )
    assert t1.status_code == 200
    d1 = t1.json()
    assert d1["memory_found"] is False
    assert d1["solution_source"] == "Ollama"
    assert d1["verification"]["verified"] is False
    assert d1["status"] == "needs_human_review"

    # 2. Reviewer edits and approves solution -> Stored as verified memory
    edited_text = (
        "1. Turn off the printer and unplug power.\n"
        "2. Clear the jammed paper from rear tray.\n"
        "3. Reconnect power and test print; escalate to IT desk if recurring."
    )
    approve = client.post(
        f"/api/tickets/{d1['ticket_id']}/feedback",
        headers={"Authorization": f"Bearer {tokens['reviewer']}"},
        json={"action": "accepted", "solution_text": edited_text},
    )
    assert approve.status_code == 200
    app_data = approve.json()
    assert app_data["verified"] is True
    assert app_data["status"] == "resolved"
    memory_id = app_data["memory_id"]

    # Duplicate approval must be rejected
    dup_approve = client.post(
        f"/api/tickets/{d1['ticket_id']}/feedback",
        headers={"Authorization": f"Bearer {tokens['reviewer']}"},
        json={"action": "accepted", "solution_text": edited_text},
    )
    assert dup_approve.status_code == 400

    # 3. Similar new ticket arrives -> Reuses verified Collective Memory!
    t2 = client.post(
        "/api/tickets",
        headers={"Authorization": f"Bearer {tokens['user']}"},
        json={
            "title": "Printer paper stuck",
            "description": "Printer is not printing because paper jam inside.",
            "category": "Hardware Issue",
        },
    )
    assert t2.status_code == 200
    d2 = t2.json()
    assert d2["memory_found"] is True
    assert d2["matched_memory_id"] == memory_id
    assert d2["solution_source"] == "Collective Memory"
    assert d2["suggested_solution"] == edited_text
    assert d2["verification"]["verified"] is True
    assert d2["status"] == "open"

    # Verify audit history & usage count updated
    mem_detail = client.get(
        f"/api/memories/{memory_id}",
        headers={"Authorization": f"Bearer {tokens['reviewer']}"},
    )
    assert mem_detail.status_code == 200
    assert mem_detail.json()["usage_count"] == 1
    assert len(mem_detail.json()["history"]) >= 2  # created + reused

    # Verify dashboard stats reflect real DB rows
    stats = client.get(
        "/api/dashboard/stats",
        headers={"Authorization": f"Bearer {tokens['admin']}"},
    )
    assert stats.status_code == 200
    s = stats.json()
    assert s["tickets"]["total"] == 2
    assert s["tickets"]["resolved"] == 1
    assert s["memories"]["verified"] == 1
    assert s["memories"]["total_reuses"] == 1


def test_rejection_does_not_create_verified_memory(client, db_session):
    tokens = _bootstrap_and_create_roles(client)

    t1 = client.post(
        "/api/tickets",
        headers={"Authorization": f"Bearer {tokens['user']}"},
        json={
            "title": "Wi-Fi disconnects in dorm",
            "description": "Internet connection drops every 5 minutes.",
            "category": "Network Issue",
        },
    )
    tid = t1.json()["ticket_id"]

    rej = client.post(
        f"/api/tickets/{tid}/feedback",
        headers={"Authorization": f"Bearer {tokens['reviewer']}"},
        json={
            "action": "rejected",
            "solution_text": "bad solution",
            "reason": "Steps do not match campus Aruba access points.",
        },
    )
    assert rej.status_code == 200
    assert rej.json()["verified"] is False
    assert rej.json()["status"] == "needs_human_review"
    assert db_session.query(CollectiveMemory).filter(CollectiveMemory.verified.is_(True)).count() == 0

    hist = client.get(
        "/api/reviews/history",
        headers={"Authorization": f"Bearer {tokens['reviewer']}"},
    )
    assert hist.status_code == 200
    assert hist.json()[0]["review_status"] == "rejected"
    assert "Aruba" in hist.json()[0]["rejection_reason"]


def test_database_failure_during_approval_rolls_back(client, db_session, monkeypatch):
    tokens = _bootstrap_and_create_roles(client)

    t1 = client.post(
        "/api/tickets",
        headers={"Authorization": f"Bearer {tokens['user']}"},
        json={
            "title": "Laptop battery drains fast",
            "description": "Laptop battery charge drops from 100% to 10% quickly.",
            "category": "Hardware Issue",
        },
    )
    tid = t1.json()["ticket_id"]

    def failing_commit():
        raise RuntimeError("Simulated DB commit failure")

    monkeypatch.setattr(db_session, "commit", failing_commit)

    resp = client.post(
        f"/api/tickets/{tid}/feedback",
        headers={"Authorization": f"Bearer {tokens['reviewer']}"},
        json={"action": "accepted", "solution_text": "1. Check battery usage.\n2. Escalate."},
    )
    assert resp.status_code == 500
    monkeypatch.undo()

    ticket = db_session.query(Ticket).filter(Ticket.id == tid).first()
    assert ticket.status == "needs_human_review"
    assert db_session.query(CollectiveMemory).count() == 0
    assert db_session.query(MemoryAudit).count() == 0
