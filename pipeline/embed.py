"""Local embeddings. No API, no per-call cost; runs on the M2 via MPS/CPU."""
from __future__ import annotations
import functools, numpy as np

TURN_MODEL   = "BAAI/bge-small-en-v1.5"   # fast, for turn-level topic drift
RECORD_MODEL = "BAAI/bge-large-en-v1.5"   # better separation, for clustering problems

@functools.lru_cache(maxsize=4)
def _model(name: str):
    from sentence_transformers import SentenceTransformer
    return SentenceTransformer(name)

def get_embedder(name: str = TURN_MODEL, batch: int = 128):
    m = _model(name)
    def encode(texts: list[str]) -> np.ndarray:
        return m.encode(texts, batch_size=batch, convert_to_numpy=True,
                        normalize_embeddings=True, show_progress_bar=False)
    return encode

def embed_records(texts: list[str]) -> np.ndarray:
    return get_embedder(RECORD_MODEL)(texts)
