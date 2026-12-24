import math
import os
from pathlib import Path
import sys

# Ensure backend root is importable regardless of pytest working directory
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault("MEMORA_SKIP_MODEL_WARMUP", "1")
os.environ.setdefault("MEMORA_OLLAMA_ANALYSIS_ENABLED", "false")
os.environ.setdefault("MEMORA_JWT_SECRET", "test-only-jwt-secret-key-at-least-32-bytes")

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from database import Base
import models  # noqa: F401


@pytest.fixture()
def db_session():
    """Provide a clean isolated in-memory SQLite session per test."""
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def deterministic_embedding(text: str) -> list[float]:
    """Fast deterministic bag-of-concept embedding for unit/integration tests."""
    concepts = [
        ("wifi", "internet", "network", "disconnect", "disconnecting", "router", "wireless"),
        ("login", "password", "account", "locked", "reset", "signin", "authentication"),
        ("battery", "charge", "charging", "drains", "power"),
        ("overheat", "overheating", "fan", "loudly", "heat", "hot"),
        ("printer", "printing", "paper", "jam", "stuck"),
        ("software", "install", "installer", "setup", "crash", "crashing"),
        ("website", "webpage", "browser", "slow", "loading", "timeout"),
        ("keyboard", "typing", "keys", "laptop"),
    ]
    tokens = set((text or "").lower().replace("-", " ").split())
    vec = []
    for group in concepts:
        hits = sum(1 for kw in group if kw in tokens or any(kw in t for t in tokens))
        vec.append(float(hits))
    norm = math.sqrt(sum(v * v for v in vec))
    if norm == 0.0:
        return [0.0] * len(concepts)
    return [v / norm for v in vec]


def cosine_sim(v1, v2) -> float:
    if len(v1) != len(v2):
        raise ValueError("Embedding dimensions do not match.")
    n1 = math.sqrt(sum(x * x for x in v1))
    n2 = math.sqrt(sum(y * y for y in v2))
    if n1 == 0.0 or n2 == 0.0:
        return 0.0
    return sum(x * y for x, y in zip(v1, v2)) / (n1 * n2)
