"""Phase 7 End-to-End & failure-mode tests across the full MEMORA AI pipeline."""

from datetime import datetime, timedelta, timezone

import jwt
from sqlalchemy.exc import OperationalError

import main
import security
from integrations.meko_client import MekoSettings
from models import CollectiveMemory
from tests.test_api_integration import _bootstrap_and_create_roles, client


def test_complete_e2e_lifecycle_conflict_and_failure_modes(client, db_session, monkeypatch):
    monkeypatch.setattr(main, "meko_settings", MekoSettings(api_key="", enabled=False))
    monkeypatch.setattr(main.meko_client, "settings", MekoSettings(api_key="", enabled=False))
    tokens = _bootstrap_and_create_roles(client)

    def auth(role):
        return {"Authorization": f"Bearer {tokens[role]}"}

    # 1. Customer creates novel tickets t1 and t3 (both enter needs_human_review before memory exists)
    t1 = client.post(
        "/api/tickets",
        headers=auth("user"),
        json={
            "title": "Lab projector HDMI shows no signal",
            "description": "Plugged HDMI cable into laptop in Room 204 and projector stays blank.",
            "category": "General Support",
        },
    )
    assert t1.status_code == 200
    d1 = t1.json()
    assert d1["category"] == "Hardware Issue"
    assert d1["solution_source"] == "Ollama"
    assert d1["status"] == "needs_human_review"
    assert d1["verification"]["verified"] is False

    t3 = client.post(
        "/api/tickets",
        headers=auth("user"),
        json={
            "title": "Lab projector HDMI shows no signal",
            "description": "Plugged HDMI cable into laptop in Room 204 and projector stays blank.",
            "category": "General Support",
        },
    )
    assert t3.status_code == 200
    assert t3.json()["status"] == "needs_human_review"
    t3_id = t3.json()["ticket_id"]

    # 2. Reviewer receives t1 in pending queue & approves -> creates reusable memory
    pending = client.get("/api/reviews/pending", headers=auth("reviewer")).json()
    assert any(item["id"] == d1["ticket_id"] for item in pending)

    sol1 = "1. Press Win+P and select Duplicate.\n2. Verify HDMI input on projector.\n3. Escalate to AV desk."
    app1 = client.post(
        f"/api/tickets/{d1['ticket_id']}/feedback",
        headers=auth("reviewer"),
        json={"action": "accepted", "solution_text": sol1},
    )
    assert app1.status_code == 200
    mem1_id = app1.json()["memory_id"]

    # 3. Repeated ticket t2 retrieves the approved solution (even if FastEmbed disabled / lexical fallback)
    monkeypatch.setattr(main, "EMBEDDINGS_ENABLED", False)
    monkeypatch.setattr(main, "generate_embedding", lambda _text: None)
    monkeypatch.setattr(main.memory_agent, "generate_embedding", lambda _text: None)
    t2 = client.post(
        "/api/tickets",
        headers=auth("user"),
        json={
            "title": "Lab projector HDMI shows no signal",
            "description": "Plugged HDMI cable into laptop in Room 204 and projector stays blank.",
            "category": "Hardware Issue",
        },
    )
    assert t2.status_code == 200
    d2 = t2.json()
    assert d2["memory_found"] is True
    assert d2["matched_memory_id"] == mem1_id
    assert d2["suggested_solution"] == sol1
    assert d2["verification"]["verified"] is True
    assert d2["status"] == "open"

    # 4. Conflicting solution approval on pending t3 requires explicit reviewer consent (409 -> confirmed)
    conflict_resp = client.post(
        f"/api/tickets/{t3_id}/feedback",
        headers=auth("reviewer"),
        json={"action": "accepted", "solution_text": "1. Replace faulty HDMI cable at podium.\n2. Escalate."},
    )
    assert conflict_resp.status_code == 409, f"Actual response: {conflict_resp.status_code} - {conflict_resp.text}"
    conflict_ids = conflict_resp.json()["detail"]["memory_ids"]
    assert mem1_id in conflict_ids

    confirmed_resp = client.post(
        f"/api/tickets/{t3_id}/feedback",
        headers=auth("reviewer"),
        json={
            "action": "accepted",
            "solution_text": "1. Replace faulty HDMI cable at podium.\n2. Escalate.",
            "confirmed_distinct_memory_ids": conflict_ids,
        },
    )
    assert confirmed_resp.status_code == 200
    assert confirmed_resp.json()["memory_id"] != mem1_id

    # Duplicate approval on already-resolved t3 is rejected (400)
    dup_resp = client.post(
        f"/api/tickets/{t3_id}/feedback",
        headers=auth("reviewer"),
        json={"action": "accepted", "solution_text": "1. Replace faulty HDMI cable at podium.\n2. Escalate."},
    )
    assert dup_resp.status_code == 400

    # 5. Ollama unavailable -> graceful Human Investigation fallback
    def fail_ollama(*_a, **_kw):
        raise ConnectionError("Ollama offline")

    monkeypatch.setattr(main.solution_agent, "call_ollama", fail_ollama)
    t4 = client.post(
        "/api/tickets",
        headers=auth("user"),
        json={
            "title": "MATLAB license error -96",
            "description": "Opening MATLAB shows license manager error -96 on lab terminal.",
            "category": "Software Issue",
        },
    )
    assert t4.status_code == 200
    assert t4.json()["solution_source"] == "Human Investigation"
    assert t4.json()["status"] == "needs_human_review"

    # 6. Dashboard reflects accurate states for staff & customer
    staff_dash = client.get("/api/dashboard/stats", headers=auth("admin")).json()
    assert staff_dash["tickets"]["total"] == 4
    assert staff_dash["memories"]["verified"] == 2

    # 7. Session expiration returns 401
    expired = jwt.encode(
        {
            "sub": "1",
            "username": "admin_it",
            "role": "Administrator",
            "exp": int((datetime.now(timezone.utc) - timedelta(seconds=10)).timestamp()),
        },
        security.JWT_SECRET,
        algorithm=security.JWT_ALGORITHM,
    )
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {expired}"}).status_code == 401

    # 8. Database unavailable -> /health returns 503 cleanly
    def broken_execute(*_a, **_kw):
        raise OperationalError("SELECT 1", {}, Exception("DB down"))

    monkeypatch.setattr(db_session, "execute", broken_execute)
    assert client.get("/health").status_code == 503

