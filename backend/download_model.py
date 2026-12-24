"""Run during the build so the service never downloads the model while serving."""
import os

from embeddings import load_model

load_model(
    os.getenv("EMBEDDING_MODEL", "sentence-transformers/all-MiniLM-L6-v2"),
    local_only=False,
)
print("Embedding model ready.")
