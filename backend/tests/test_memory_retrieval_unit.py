from agents.memory_retrieval_agent import MemoryRetrievalAgent
from models import CollectiveMemory
from tests.conftest import cosine_sim, deterministic_embedding


def test_high_similarity_verified_memory_retrieved(db_session):
    text = "Campus Wi-Fi keeps disconnecting. Wireless internet drops frequently."
    mem = CollectiveMemory(
        title="Campus Wi-Fi keeps disconnecting",
        problem_pattern="Wireless internet drops frequently.",
        category="Network Issue",
        solution="1. Forget network and reconnect.\n2. Escalate to IT support if persistent.",
        confidence=90,
        verified=True,
        embedding=deterministic_embedding(text),
    )
    db_session.add(mem)
    db_session.commit()

    agent = MemoryRetrievalAgent(deterministic_embedding, cosine_sim, threshold=0.75)
    result = agent.retrieve_memory("Wi-Fi internet keeps disconnecting", db_session, category="Network Issue")
    assert result["memory_found"] is True
    assert result["memory"].id == mem.id
    assert result["similarity_score"] >= 0.75


def test_unverified_memory_is_never_retrieved(db_session):
    text = "Printer paper jam. Printer not printing."
    mem = CollectiveMemory(
        title="Printer paper jam",
        problem_pattern="Printer not printing.",
        solution="Clear paper tray.",
        confidence=95,
        verified=False,
        embedding=deterministic_embedding(text),
    )
    db_session.add(mem)
    db_session.commit()

    agent = MemoryRetrievalAgent(deterministic_embedding, cosine_sim, threshold=0.75)
    result = agent.retrieve_memory("Printer paper jam. Printer not printing.", db_session)
    assert result["memory_found"] is False
    assert result["memory"] is None


def test_low_similarity_and_irrelevant_memory_rejected(db_session):
    mem = CollectiveMemory(
        title="Password reset failure",
        problem_pattern="Cannot login with new password",
        solution="Clear browser cookies.",
        confidence=90,
        verified=True,
        embedding=deterministic_embedding("Password reset failure. Cannot login"),
    )
    db_session.add(mem)
    db_session.commit()

    agent = MemoryRetrievalAgent(deterministic_embedding, cosine_sim, threshold=0.75)
    result = agent.retrieve_memory("Printer paper jam stuck in tray", db_session)
    assert result["memory_found"] is False
    assert result["memory"] is None


def test_missing_and_invalid_embeddings_handled_safely(db_session):
    mem_missing = CollectiveMemory(
        title="Battery drains quickly",
        problem_pattern="Laptop battery does not hold charge",
        solution="Check power settings.",
        confidence=90,
        verified=True,
        embedding=None,
    )
    mem_corrupt = CollectiveMemory(
        title="Keyboard broken",
        problem_pattern="Laptop keyboard keys stuck",
        solution="Test external USB keyboard.",
        confidence=90,
        verified=True,
        embedding=["bad", "dim"],  # invalid embedding should regenerate cleanly
    )
    db_session.add_all([mem_missing, mem_corrupt])
    db_session.commit()

    agent = MemoryRetrievalAgent(deterministic_embedding, cosine_sim, threshold=0.75)
    result = agent.retrieve_memory("Laptop battery drains quickly and charge drops", db_session)
    assert result["memory_found"] is True
    assert result["memory"].id == mem_missing.id
    assert mem_missing.embedding is not None
    assert len(mem_corrupt.embedding) == 8


def test_multiple_candidates_picks_strongest(db_session):
    m1 = CollectiveMemory(
        title="Laptop fan loud",
        problem_pattern="System overheating",
        solution="Clean vents.",
        confidence=85,
        verified=True,
        embedding=deterministic_embedding("Laptop fan loud. System overheating"),
    )
    m2 = CollectiveMemory(
        title="Laptop battery drains",
        problem_pattern="Battery charge drops fast",
        solution="Check battery usage.",
        confidence=90,
        verified=True,
        embedding=deterministic_embedding("Laptop battery drains. Battery charge drops fast"),
    )
    db_session.add_all([m1, m2])
    db_session.commit()

    agent = MemoryRetrievalAgent(deterministic_embedding, cosine_sim, threshold=0.75)
    result = agent.retrieve_memory("Battery drains and charge drops", db_session)
    assert result["memory_found"] is True
    assert result["memory"].id == m2.id
    assert len(result["top_candidates"]) == 2
