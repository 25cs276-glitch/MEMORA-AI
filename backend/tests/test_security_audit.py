"""Security audit regression tests for RBAC, customer isolation, redaction, headers, and rate limits."""

from datetime import datetime, timedelta, timezone

import jwt
import pytest

import main
import security
from models import CollectiveMemory
from tests.test_api_integration import _bootstrap_and_create_roles, client


def _register_second_user(client):
    res = client.post(
        "/api/auth/register",
        json={
            "username": "student2",
            "email": "student2@college.edu",
            "full_name": "Student Two",
            "password": "StrongPassword123!",
        },
    )
    assert res.status_code == 201
    return res.json()["access_token"]


def test_customer_isolation_and_internal_redaction(client, db_session, monkeypatch):
    from integrations.meko_client import MekoSettings
    monkeypatch.setattr(main, "meko_settings", MekoSettings(api_key="", enabled=False))
    monkeypatch.setattr(main.meko_client, "settings", MekoSettings(api_key="", enabled=False))
    tokens = _bootstrap_and_create_roles(client)
    user2_token = _register_second_user(client)

    # Create unverified memory that Regular Users must never see
    unverified = CollectiveMemory(
        title="Internal draft fix",
        problem_pattern="Internal draft issue",
        category="Software Issue",
        solution="Internal draft solution",
        confidence=50,
        verified=False,
    )
    db_session.add(unverified)
    db_session.commit()

    # User 1 submits a ticket
    created = client.post(
        "/api/tickets",
        headers={"Authorization": f"Bearer {tokens['user']}"},
        json={
            "title": "Dorm Wi-Fi disconnects repeatedly",
            "description": "Wi-Fi disconnects every 5 minutes on laptop.",
            "category": "Network Issue",
        },
    )
    assert created.status_code == 200
    body = created.json()
    ticket_id = body["ticket_id"]
    assert body["matched_memory_id"] is None
    assert body["meko_memory_id"] is None
    assert body["meko_status"] is None
    assert "error" not in body["solution_details"]

    # User 2 cannot view or modify User 1's ticket or activities
    assert client.get(f"/api/tickets/{ticket_id}", headers={"Authorization": f"Bearer {user2_token}"}).status_code == 403
    assert client.get(f"/api/tickets/{ticket_id}/activities", headers={"Authorization": f"Bearer {user2_token}"}).status_code == 403
    assert client.patch(f"/api/tickets/{ticket_id}", headers={"Authorization": f"Bearer {user2_token}"}, json={"status": "closed"}).status_code == 403
    assert client.get("/api/tickets", headers={"Authorization": f"Bearer {user2_token}"}).json() == []
    assert client.get("/api/activities", headers={"Authorization": f"Bearer {user2_token}"}).json() == []

    # Reviewer rejects User 1's ticket with internal rejection reason
    rej = client.post(
        f"/api/tickets/{ticket_id}/feedback",
        headers={"Authorization": f"Bearer {tokens['reviewer']}"},
        json={
            "action": "rejected",
            "solution_text": "bad solution",
            "reason": "Internal Aruba controller mismatch - do not expose.",
        },
    )
    assert rej.status_code == 200

    # User 1 sees ticket and pending/rejected state, NOT internal rejection reason or reviewer username
    user_detail = client.get(f"/api/tickets/{ticket_id}", headers={"Authorization": f"Bearer {tokens['user']}"}).json()
    assert user_detail["latest_solution"]["rejection_reason"] is None
    assert user_detail["agent_solution_details"] is None
    for act in user_detail["activities"]:
        assert "reviewer_it" not in act["agent_name"]
        assert "Aruba" not in str(act["details"])
        assert "reason" not in (act["details"] or {})

    # Staff still sees full rejection reason and reviewer attribution
    staff_detail = client.get(f"/api/tickets/{ticket_id}", headers={"Authorization": f"Bearer {tokens['reviewer']}"}).json()
    assert "Aruba" in staff_detail["latest_solution"]["rejection_reason"]

    # Regular User cannot view unverified memories or leak unverified count in dashboard
    user_memories = client.get("/api/memories", headers={"Authorization": f"Bearer {tokens['user']}"}).json()
    assert all(m["verified"] is True for m in user_memories)
    assert client.get(f"/api/memories/{unverified.id}", headers={"Authorization": f"Bearer {tokens['user']}"}).status_code == 404
    assert client.get(f"/api/memories/{unverified.id}", headers={"Authorization": f"Bearer {tokens['reviewer']}"}).status_code == 200

    user_stats = client.get("/api/dashboard/stats", headers={"Authorization": f"Bearer {tokens['user']}"}).json()
    assert user_stats["memories"]["unverified"] == 0
    assert user_stats["memories"]["total"] == 0
    assert user_stats["retrieval"]["total_searches"] >= 1


def test_role_boundaries_meko_status_and_public_endpoints(client, monkeypatch):
    from integrations.meko_client import MekoSettings
    monkeypatch.setattr(main, "meko_settings", MekoSettings(api_key="", enabled=False))
    monkeypatch.setattr(main.meko_client, "settings", MekoSettings(api_key="", enabled=False))
    tokens = _bootstrap_and_create_roles(client)

    # Regular User denied from Meko status, reviews, admin endpoints
    assert client.get("/api/integrations/meko/status", headers={"Authorization": f"Bearer {tokens['user']}"}).status_code == 403
    assert client.get("/api/reviews/pending", headers={"Authorization": f"Bearer {tokens['user']}"}).status_code == 403
    assert client.get("/api/reviews/history", headers={"Authorization": f"Bearer {tokens['user']}"}).status_code == 403
    assert client.get("/api/admin/config", headers={"Authorization": f"Bearer {tokens['user']}"}).status_code == 403
    assert client.get("/api/admin/users", headers={"Authorization": f"Bearer {tokens['reviewer']}"}).status_code == 403
    assert client.get("/api/admin/audit-logs", headers={"Authorization": f"Bearer {tokens['agent']}"}).status_code == 403

    # Staff can inspect Meko status; public endpoints hide datapack_id and ollama_url
    staff_meko = client.get("/api/integrations/meko/status", headers={"Authorization": f"Bearer {tokens['agent']}"})
    assert staff_meko.status_code == 200
    assert "datapack_id" in staff_meko.json()

    health = client.get("/health")
    status_resp = client.get("/api/status")
    assert "datapack_id" not in health.json()["memory_provider"]
    assert "datapack_id" not in status_resp.json()["memory_provider"]
    assert "ollama_url" not in status_resp.json()

    # Security response headers present
    assert status_resp.headers.get("X-Content-Type-Options") == "nosniff"
    assert status_resp.headers.get("X-Frame-Options") == "DENY"
    assert status_resp.headers.get("Cache-Control") == "no-store"


def test_expired_jwt_and_input_validation(client):
    _bootstrap_and_create_roles(client)
    expired = jwt.encode(
        {
            "sub": "1",
            "username": "admin_it",
            "role": "Administrator",
            "exp": int((datetime.now(timezone.utc) - timedelta(minutes=5)).timestamp()),
        },
        security.JWT_SECRET,
        algorithm=security.JWT_ALGORITHM,
    )
    resp = client.get("/api/auth/me", headers={"Authorization": f"Bearer {expired}"})
    assert resp.status_code == 401

    bad_reg = client.post(
        "/api/auth/register",
        json={
            "username": "baduser",
            "email": "not-an-email",
            "full_name": "   ",
            "password": "StrongPassword123!",
        },
    )
    assert bad_reg.status_code == 422

    bad_ticket = client.post(
        "/api/tickets",
        headers={"Authorization": f"Bearer {client.post('/api/auth/login', json={'username': 'student1', 'password': 'StrongPassword123!'}).json()['access_token']}"},
        json={"title": "   ", "description": "Valid description", "category": "General Support"},
    )
    assert bad_ticket.status_code == 422


def test_shared_memory_hides_private_ticket_content_and_redacts_meko_payload(client, db_session, monkeypatch):
    from integrations.meko_client import MekoSettings
    from models import MekoMemoryOutbox, Solution, Ticket

    monkeypatch.setattr(main, "meko_settings", MekoSettings(api_key="", enabled=False))
    monkeypatch.setattr(main.meko_client, "settings", MekoSettings(api_key="", enabled=False))
    tokens = _bootstrap_and_create_roles(client)
    user2_token = _register_second_user(client)

    # Customer 1 submits a ticket containing sensitive PII and credentials
    created = client.post(
        "/api/tickets",
        headers={"Authorization": f"Bearer {tokens['user']}"},
        json={
            "title": "VPN login broken for alice@college.edu Room 402",
            "description": (
                "Student ID: STU-9981, phone: +1-555-234-5678, password=MySecretPassword! "
                "with Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.signaturevalue123. "
                "Campus VPN client disconnects after DNS timeout."
            ),
            "category": "Network Issue",
        },
    )
    assert created.status_code == 200
    ticket_id = created.json()["ticket_id"]

    # Reviewer accidentally includes customer email/credentials in shared solution -> blocked
    accidental = client.post(
        f"/api/tickets/{ticket_id}/feedback",
        headers={"Authorization": f"Bearer {tokens['reviewer']}"},
        json={
            "action": "accepted",
            "solution_text": "Ask alice@college.edu to run vpn reset with password=TempPass123.",
        },
    )
    assert accidental.status_code == 400
    assert "sensitive" in accidental.json()["detail"].lower()

    # Admin manual verified memory with raw PII is also blocked
    bad_manual = client.post(
        "/api/memories",
        headers={"Authorization": f"Bearer {tokens['admin']}"},
        json={
            "title": "Manual KB entry",
            "problem_pattern": "Contact bob@college.edu",
            "category": "Network Issue",
            "solution": "Call 555-234-5678 to reset.",
            "confidence": 90,
            "verified": True,
        },
    )
    assert bad_manual.status_code == 400

    # Clean human-reviewed solution succeeds
    clean_solution = "1. Reset the VPN profile.\n2. Run ipconfig /flushdns and reconnect."
    approved = client.post(
        f"/api/tickets/{ticket_id}/feedback",
        headers={"Authorization": f"Bearer {tokens['reviewer']}"},
        json={"action": "accepted", "solution_text": clean_solution},
    )
    assert approved.status_code == 200
    memory_id = approved.json()["memory_id"]

    # CollectiveMemory and Meko outbox must have PII and secrets redacted
    mem = db_session.get(CollectiveMemory, memory_id)
    assert "alice@college.edu" not in mem.title
    assert "alice@college.edu" not in mem.problem_pattern
    assert "555-234-5678" not in mem.problem_pattern
    assert "MySecretPassword!" not in mem.problem_pattern
    assert "STU-9981" not in mem.problem_pattern
    assert "signaturevalue123" not in mem.problem_pattern

    outbox = db_session.query(MekoMemoryOutbox).filter_by(memory_id=memory_id).one()
    for leaked in ("alice@college.edu", "555-234-5678", "MySecretPassword!", "STU-9981", "signaturevalue123"):
        assert leaked not in outbox.memory_text
        assert leaked not in str(outbox.metadata_json)
    assert "source_ticket_id" not in (outbox.metadata_json or {})

    # Customer 2 checks /api/memories, /api/memories/search, /api/memories/{id}:
    # must NOT see Customer 1's private ticket title or description, nor reviewer identity
    u2_list = client.get("/api/memories", headers={"Authorization": f"Bearer {user2_token}"}).json()
    assert len(u2_list) == 1
    assert "Room 402" not in u2_list[0]["title"]
    assert "Campus VPN client disconnects" not in u2_list[0]["problem_pattern"]
    assert u2_list[0]["source_ticket_id"] is None
    assert u2_list[0]["approved_by"] is None
    assert u2_list[0]["solution"] == clean_solution

    u2_detail = client.get(f"/api/memories/{memory_id}", headers={"Authorization": f"Bearer {user2_token}"}).json()
    assert "Room 402" not in u2_detail["title"]
    assert "Campus VPN client disconnects" not in u2_detail["problem_pattern"]
    assert u2_detail["source_ticket"] is None
    assert u2_detail["history"] == []

    # When Customer 2 submits a matching ticket, matched_memory_title hides Customer 1's ticket title
    u2_ticket = client.post(
        "/api/tickets",
        headers={"Authorization": f"Bearer {user2_token}"},
        json={
            "title": "VPN login broken for alice@college.edu Room 402",
            "description": (
                "Student ID: STU-9981, phone: +1-555-234-5678, password=MySecretPassword! "
                "with Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.signaturevalue123. "
                "Campus VPN client disconnects after DNS timeout."
            ),
            "category": "Network Issue",
        },
    )
    assert u2_ticket.status_code == 200
    u2_body = u2_ticket.json()
    assert u2_body["matched_memory_id"] == memory_id
    assert "Room 402" not in (u2_body["matched_memory_title"] or "")
    u2_t_detail = client.get(f"/api/tickets/{u2_body['ticket_id']}", headers={"Authorization": f"Bearer {user2_token}"}).json()
    assert "Room 402" not in u2_t_detail["matched_memory"]["title"]

    # Staff can still inspect the redacted memory and source_ticket link
    staff_mem = client.get(f"/api/memories/{memory_id}", headers={"Authorization": f"Bearer {tokens['reviewer']}"}).json()
    assert staff_mem["source_ticket_id"] == ticket_id
    assert "Room 402" in staff_mem["title"]
    assert "[REDACTED_EMAIL]" in staff_mem["title"]

    # Customer PATCH must also redact rejection_reason and matched_memory_id
    t3 = client.post(
        "/api/tickets",
        headers={"Authorization": f"Bearer {tokens['user']}"},
        json={"title": "Another unique network issue", "description": "Packet loss on port 8080.", "category": "Network Issue"},
    ).json()["ticket_id"]
    client.post(
        f"/api/tickets/{t3}/feedback",
        headers={"Authorization": f"Bearer {tokens['reviewer']}"},
        json={"action": "rejected", "solution_text": "bad", "reason": "Internal switch failure."},
    )
    patched = client.patch(
        f"/api/tickets/{t3}",
        headers={"Authorization": f"Bearer {tokens['user']}"},
        json={"status": "closed"},
    )
    assert patched.status_code == 200
    assert patched.json()["latest_solution"]["rejection_reason"] is None
    assert patched.json()["matched_memory_id"] is None

    # Regression check: memory-suggested open ticket can still receive human feedback (conflict check filter)
    ticket_with_mem = Ticket(
        title="Memory auto suggestion",
        description="Printer issue",
        category="Hardware Issue",
        status="open",
        created_by=1,
    )
    db_session.add(ticket_with_mem)
    db_session.flush()
    db_session.add(
        Solution(
            ticket_id=ticket_with_mem.id,
            solution_text="Auto suggested memory solution",
            source="Collective Memory",
            generation_method="memory",
            verified=True,
            review_status="approved",
        )
    )
    db_session.commit()
    fb = client.post(
        f"/api/tickets/{ticket_with_mem.id}/feedback",
        headers={"Authorization": f"Bearer {tokens['reviewer']}"},
        json={"action": "accepted", "solution_text": "1. Replace toner.\n2. Run calibration."},
    )
    assert fb.status_code == 200
