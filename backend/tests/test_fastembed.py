"""FastEmbed integration tests: unit safeguards plus real ONNX model download/cache/retrieval."""

import os
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

import embeddings
from agents.memory_retrieval_agent import MemoryRetrievalAgent
from agents.orchestrator import MEMORAOrchestrator
from agents.solution_agent import SolutionAgent
from agents.verification_agent import VerificationAgent
from models import CollectiveMemory


def fake(monkeypatch, vector=None, error=None):
    class Engine:
        def __init__(self, **kwargs):
            if error:
                raise error
            self.model = types.SimpleNamespace(
                tokenizer=types.SimpleNamespace(enable_truncation=lambda **k: None)
            )

        def embed(self, texts):
            yield vector

    monkeypatch.setitem(sys.modules, "fastembed", types.SimpleNamespace(TextEmbedding=Engine))
    monkeypatch.setattr(embeddings, "_failed_at", None)


def test_returns_normalized_384(monkeypatch):
    fake(monkeypatch, np.ones(384))
    result = embeddings.load_model("x", local_only=True).encode("ticket")
    assert result.shape == (384,) and np.isclose(np.linalg.norm(result), 1)


def test_wrong_dimensions_rejected(monkeypatch):
    fake(monkeypatch, np.ones(10))
    with pytest.raises(ValueError):
        embeddings.load_model("x", local_only=True)


def test_failed_load_is_not_retried_immediately(monkeypatch):
    fake(monkeypatch, error=OSError("download failed"))
    with pytest.raises(OSError):
        embeddings.load_model("x", local_only=True)
    with pytest.raises(RuntimeError):
        embeddings.load_model("x", local_only=True)


def test_unavailable_model_falls_back_to_none_and_lexical_search(db_session, monkeypatch):
    import main

    fake(monkeypatch, error=OSError("download failed"))
    monkeypatch.setattr(main, "EMBEDDINGS_ENABLED", True)
    monkeypatch.setattr(main, "_embedding_model", None)
    assert main.generate_embedding("a ticket never cached before") is None

    db_session.add(
        CollectiveMemory(
            title="Printer paper jam",
            problem_pattern="Printer paper stuck in tray",
            category="Hardware Issue",
            solution="1. Clear paper tray.\n2. Escalate.",
            verified=True,
        )
    )
    db_session.flush()
    res = main.memory_agent.retrieve_memory("Printer paper jam", db_session, "Hardware Issue")
    assert res["memory_found"] is True
    assert res["similarity_score"] is None
    assert res["similarity_score_kind"] == "postgres_text_rank"


def test_real_fastembed_download_cache_similarity_and_db_retrieval(db_session, monkeypatch):
    import main

    pytest.importorskip("fastembed")
    monkeypatch.setattr(main, "EMBEDDINGS_ENABLED", True)
    monkeypatch.setattr(main, "_embedding_model", None)
    monkeypatch.setattr(embeddings, "_failed_at", None)
    monkeypatch.setenv("EMBEDDING_LOCAL_ONLY", "false")

    # 1. Real model download/initialization + cache dir population
    model = embeddings.load_model("sentence-transformers/all-MiniLM-L6-v2", local_only=False)
    cache_dir = Path(embeddings._cache_dir())
    assert cache_dir.exists() and any(cache_dir.iterdir())

    # 2. Local-only reload from cache succeeds without network
    cached_model = embeddings.load_model("sentence-transformers/all-MiniLM-L6-v2", local_only=True)
    vec_a = cached_model.encode("VPN fails. Cannot connect to the office VPN from home.")
    vec_b = cached_model.encode("VPN not working. I am unable to connect to the company VPN remotely.")
    vec_c = cached_model.encode("Printer paper jam. Paper is stuck in the second floor printer.")
    assert vec_a.shape == (384,)
    assert np.isclose(np.linalg.norm(vec_a), 1.0, atol=1e-4)
    assert float(vec_a @ vec_b) >= 0.75 > float(vec_a @ vec_c)

    # 3. Main embedding generation + LRU cache + similarity + DB storage & retrieval
    monkeypatch.setattr(main, "_embedding_model", cached_model)
    e1 = main.generate_embedding("Campus Wi-Fi disconnects every 5 minutes")
    e2 = main.generate_embedding("Campus Wi-Fi disconnects every 5 minutes")
    assert e1 is e2  # returned from LRU cache
    assert len(e1) == 384

    mem = CollectiveMemory(
        title="Campus VPN fails off-campus",
        problem_pattern="VPN client shows timeout when connecting from home internet.",
        category="Network Issue",
        solution="1. Switch VPN to TCP mode.\n2. Escalate to Network Security.",
        confidence=92,
        verified=True,
        embedding=main.generate_embedding(
            "Campus VPN fails off-campus. VPN client shows timeout when connecting from home internet."
        ),
    )
    db_session.add(mem)
    db_session.commit()

    agent = MemoryRetrievalAgent(main.generate_embedding, main.calculate_similarity, threshold=0.75)
    orchestrator = MEMORAOrchestrator(
        SimpleNamespace(analyze_ticket=lambda **_: {"category": "Network Issue", "priority": "Medium"}),
        agent,
        SolutionAgent(),
        VerificationAgent(),
        meko_client=SimpleNamespace(settings=SimpleNamespace(configured=False)),
    )
    res = orchestrator.process_ticket(
        "Campus VPN fails to connect off-campus",
        "VPN client shows gateway timeout when connecting from home internet.",
        "Network Issue",
        db_session,
    )
    assert res["memory_found"] is True
    assert res["matched_memory_id"] == mem.id
    assert res["similarity_score"] >= 0.78
    assert res["verification"]["verified"] is True

    borderline = orchestrator.process_ticket(
        "Office VPN not working remotely",
        "Unable to connect to the campus VPN client from home network.",
        "Network Issue",
        db_session,
    )
    assert borderline["memory_found"] is True
    assert borderline["matched_memory_id"] == mem.id
    assert 0.75 <= borderline["similarity_score"] < 0.78
    assert borderline["verification"]["verified"] is False


def test_production_defaults_to_local_only_no_runtime_download(monkeypatch):
    seen = {}

    class Engine:
        def __init__(self, **kwargs):
            seen.update(kwargs)
            self.model = types.SimpleNamespace(
                tokenizer=types.SimpleNamespace(enable_truncation=lambda **k: None)
            )

        def embed(self, texts):
            yield np.ones(384)

    monkeypatch.setitem(sys.modules, "fastembed", types.SimpleNamespace(TextEmbedding=Engine))
    monkeypatch.setattr(embeddings, "_failed_at", None)
    monkeypatch.delenv("EMBEDDING_LOCAL_ONLY", raising=False)
    monkeypatch.setenv("MEMORA_ENV", "production")

    embeddings.load_model("sentence-transformers/all-MiniLM-L6-v2")
    assert seen["local_files_only"] is True
