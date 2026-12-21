import os
from pathlib import Path
import subprocess
import sys

import pytest
from tests.test_api_integration import client


def test_cloud_startup_without_embedding_packages():
    backend = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env.update({
        "DATABASE_URL": "sqlite://",
        "MEMORA_EMBEDDINGS_ENABLED": "false",
        "MEMORA_OLLAMA_ENABLED": "false",
        "MEKO_ENABLED": "false",
        "PYTHONDONTWRITEBYTECODE": "1",
    })
    code = '''
import sys
class BlockEmbeddingImports:
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split('.')[0] in {'torch', 'sentence_transformers'}:
            raise AssertionError('Unexpected heavyweight import')
sys.meta_path.insert(0, BlockEmbeddingImports())
import main
from fastapi.testclient import TestClient
assert main.generate_embedding('example') is None
with TestClient(main.app) as client:
    assert client.get('/').status_code == 200
    status = client.get('/api/status')
    assert status.status_code == 200
    assert status.json()['embedding_model'] is None
    assert client.get('/health').status_code == 200
'''
    subprocess.run([sys.executable, "-c", code], cwd=backend, env=env, check=True)


def test_missing_embeddings_are_not_comparable():
    import main

    with pytest.raises(ValueError):
        main.calculate_similarity(None, None)


def test_disabled_ollama_routes_to_human_investigation(monkeypatch):
    from agents.solution_agent import SolutionAgent

    monkeypatch.setenv("MEMORA_OLLAMA_ENABLED", "false")
    result = SolutionAgent().generate_solution("Printer", "Paper jam", "Hardware Issue")
    assert result["requires_investigation"] is True
    assert result["generation_method"] == "fallback"


def test_cloud_ticket_review_and_memory_storage(client, db_session, monkeypatch):
    import main
    from models import CollectiveMemory
    from tests.test_api_integration import _bootstrap_and_create_roles

    monkeypatch.setattr(main, "EMBEDDINGS_ENABLED", False)
    monkeypatch.setattr(main, "generate_embedding", lambda _text: None)
    monkeypatch.setattr(main.memory_agent, "generate_embedding", lambda _text: None)
    tokens = _bootstrap_and_create_roles(client)

    def headers(role):
        return {"Authorization": f"Bearer {tokens[role]}"}

    ticket = client.post("/api/tickets", headers=headers("user"), json={
        "title": "Printer paper jam", "description": "Paper stuck in printer.",
        "category": "Hardware Issue",
    })
    assert ticket.status_code == 200
    ticket_id = ticket.json()["ticket_id"]
    approval = client.post(f"/api/tickets/{ticket_id}/feedback", headers=headers("reviewer"), json={
        "action": "accepted", "solution_text": "1. Stop printing.\n2. Follow the printer manual.",
    })
    assert approval.status_code == 200
    memory = db_session.query(CollectiveMemory).one()
    assert memory.verified
    second = client.post("/api/tickets", headers=headers("user"), json={
        "title": "Network disconnect", "description": "Wireless connection drops.",
        "category": "Network Issue",
    })
    assert second.status_code == 200
    rejection = client.post(
        f"/api/tickets/{second.json()['ticket_id']}/feedback", headers=headers("reviewer"),
        json={"action": "rejected", "solution_text": "Incorrect steps", "reason": "Needs investigation"},
    )
    assert rejection.status_code == 200
    assert rejection.json()["verified"] is False
    assert db_session.query(CollectiveMemory).count() == 1
