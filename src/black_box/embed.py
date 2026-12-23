"""Local embeddings, so a search finds notes by meaning as well as by words.

The model runs on this computer (fastembed, a small model covering about 50 languages). It doesn't know Maltese:
tested on 2026-12-12, Maltese queries scored near zero against matching English notes, so Maltese is found by its
words (the full-text half of search), not by meaning. It is
downloaded once, about 240 MB, into black-box's cache folder. Without fastembed installed, or with
BLACK_BOX_EMBED=off, search falls back to words only.
"""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np

MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
CHUNK = 1200
OVERLAP = 150
MAX_CHUNKS = 12


class Embedder:
    def __init__(self, model: str = MODEL):
        self.model_name = model
        self._model = None

    def embed(self, texts: list[str]) -> np.ndarray:
        """Unit-length float32 vectors, one row per text."""
        if self._model is None:
            from fastembed import TextEmbedding

            cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "black-box" / "models"
            self._model = TextEmbedding(self.model_name, cache_dir=str(cache))
        vectors = np.array(list(self._model.embed(texts)), dtype=np.float32)
        return normalise(vectors)


def get_embedder() -> Embedder | None:
    if os.environ.get("BLACK_BOX_EMBED", "").lower() in ("off", "0", "no"):
        return None
    try:
        import fastembed  # noqa: F401
    except ImportError:
        return None
    return Embedder()


def normalise(vectors: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    return vectors / np.where(norms == 0, 1, norms)


def chunks(text: str, size: int = CHUNK, overlap: int = OVERLAP, limit: int = MAX_CHUNKS) -> list[str]:
    """Pieces of about `size` characters, cut at paragraph or sentence ends where possible."""
    text = text.strip()
    if not text:
        return []
    out, start = [], 0
    while start < len(text) and len(out) < limit:
        end = min(len(text), start + size)
        if end < len(text):
            cut = max(text.rfind("\n\n", start, end), text.rfind(". ", start, end))
            if cut > start + size // 2:
                end = cut + 1
        out.append(text[start:end].strip())
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return [c for c in out if c]


def to_blob(vector: np.ndarray) -> bytes:
    return vector.astype(np.float32).tobytes()


def from_blobs(blobs: list[bytes]) -> np.ndarray:
    return np.frombuffer(b"".join(blobs), dtype=np.float32).reshape(len(blobs), -1) if blobs else np.zeros((0, 0))


def fuse(*rankings: list[str], k: int = 60) -> list[str]:
    """Reciprocal rank fusion: one ranking from several, rewarding what ranks well in any of them."""
    score: dict[str, float] = {}
    for ranking in rankings:
        for i, key in enumerate(ranking):
            score[key] = score.get(key, 0.0) + 1.0 / (k + i + 1)
    return sorted(score, key=lambda key: -score[key])
