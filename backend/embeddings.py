"""all-MiniLM-L6-v2 through FastEmbed (ONNX, no PyTorch)."""
import os
import time
from pathlib import Path

import numpy as np

DIMENSIONS = 384
MAX_TOKENS = 256  # Sentence Transformers' limit for this model; FastEmbed defaults to 512
RETRY_SECONDS = 300
_failed_at = None


def _cache_dir() -> str:
    return os.getenv("EMBEDDING_CACHE_DIR") or str(Path(__file__).parent / ".model_cache")


class _Model:
    def __init__(self, engine):
        self.engine = engine

    def encode(self, text, normalize_embeddings=True):
        vector = np.asarray(next(iter(self.engine.embed([text]))), dtype=np.float32)
        if vector.shape != (DIMENSIONS,) or not np.isfinite(vector).all():
            raise ValueError("Unexpected embedding output.")
        norm = np.linalg.norm(vector)
        return vector / norm if normalize_embeddings and norm else vector


def load_model(name: str, local_only: bool | None = None):
    """Load from cache or download when allowed. Enforces 384-d normalized output."""
    global _failed_at
    if local_only is None:
        raw_local_only = os.getenv("EMBEDDING_LOCAL_ONLY")
        if raw_local_only is None or not raw_local_only.strip():
            local_only = os.getenv("MEMORA_ENV", "").strip().lower() == "production"
        else:
            local_only = raw_local_only.strip().lower() in {
                "1", "true", "yes", "on",
            }
    if local_only and _failed_at is not None and time.monotonic() - _failed_at < RETRY_SECONDS:
        raise RuntimeError("Embedding model unavailable; retrying later.")
    try:
        from fastembed import TextEmbedding

        engine = TextEmbedding(
            model_name=name,
            cache_dir=_cache_dir(),
            threads=1,
            local_files_only=local_only,
            specific_model_path=os.getenv("EMBEDDING_MODEL_PATH") or None,
        )
        engine.model.tokenizer.enable_truncation(max_length=MAX_TOKENS)
        model = _Model(engine)
        model.encode("startup check")
    except Exception:
        _failed_at = time.monotonic()
        raise
    _failed_at = None
    return model
