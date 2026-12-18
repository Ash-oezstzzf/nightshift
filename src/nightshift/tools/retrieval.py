"""Ranking for runbooks and past incidents: BM25, optionally fused with embeddings.

BM25 (rank-bm25, Apache-2.0) over lower-cased word tokens is the default and is fully repeatable.
In `hybrid` mode the texts are also embedded with `Settings.embed_model` through Ollama's
`/api/embed` (the URL comes from configuration only, with timeouts) and the two rankings are fused
with reciprocal rank fusion (k=60). Any failure falls back to BM25 and says so in the note.
"""

from __future__ import annotations

import hashlib
import math
import threading
from dataclasses import dataclass

import httpx
from rank_bm25 import BM25Okapi

from nightshift.config import Settings

RRF_K = 60
EMBED_TIMEOUT_S = 8.0
MAX_EMBED_CACHE = 4096
MAX_EMBED_DIMS = 8192
FALLBACK_NOTE = "semantic search is unavailable (embedding model unreachable); results use keyword search only"

_cache: dict[tuple[str, str], list[float]] = {}
_cache_lock = threading.Lock()


def tokenize(text: str) -> list[str]:
    """Lower-cased runs of letters and digits; no regular expressions over user text."""
    out: list[str] = []
    word: list[str] = []
    for ch in text.lower():
        if ch.isalnum():
            word.append(ch)
        elif word:
            out.append("".join(word))
            word = []
    if word:
        out.append("".join(word))
    return out


@dataclass(frozen=True)
class Hit:
    index: int
    score: float


class EmbeddingError(Exception):
    """Ollama could not embed the texts (unreachable, HTTP error or a malformed answer)."""


def _embed(texts: list[str], settings: Settings, client: httpx.Client | None) -> list[list[float]]:
    keys = [(settings.embed_model, hashlib.sha256(t.encode("utf-8")).hexdigest()) for t in texts]
    with _cache_lock:
        missing = [i for i, k in enumerate(keys) if k not in _cache]
    if missing:
        timeout = httpx.Timeout(EMBED_TIMEOUT_S, connect=settings.connect_timeout_s)
        payload = {"model": settings.embed_model, "input": [texts[i] for i in missing]}
        url = f"{settings.ollama_url}/api/embed"
        try:
            if client is not None:
                resp = client.post(url, json=payload, timeout=timeout)
            else:
                with httpx.Client(timeout=timeout) as own:
                    resp = own.post(url, json=payload)
            resp.raise_for_status()
            vectors = resp.json().get("embeddings")
        except (httpx.HTTPError, ValueError, AttributeError) as exc:
            raise EmbeddingError("embedding request failed") from exc
        if not isinstance(vectors, list) or len(vectors) != len(missing):
            raise EmbeddingError("embedding answer has the wrong shape")
        with _cache_lock:
            for i, vec in zip(missing, vectors, strict=True):
                if (
                    not isinstance(vec, list)
                    or not 0 < len(vec) <= MAX_EMBED_DIMS
                    or not all(isinstance(x, int | float) and not isinstance(x, bool) for x in vec)
                ):
                    raise EmbeddingError("embedding answer has the wrong shape")
                if len(_cache) >= MAX_EMBED_CACHE:
                    _cache.pop(next(iter(_cache)))
                _cache[keys[i]] = [float(x) for x in vec]
    with _cache_lock:
        try:
            return [_cache[k] for k in keys]
        except KeyError as exc:  # evicted by a concurrent caller; treat like a failed call
            raise EmbeddingError("embedding cache was evicted") from exc


def _cosine(a: list[float], b: list[float]) -> float:
    if len(a) != len(b):
        raise EmbeddingError("embedding sizes differ")
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na > 0 and nb > 0 else 0.0


class Retriever:
    """Ranks a fixed list of documents for free-text queries."""

    def __init__(self, documents: list[str], settings: Settings | None = None, client: httpx.Client | None = None):
        self._docs = documents
        self._tokens = [tokenize(d) for d in documents]
        self._bm25 = BM25Okapi(self._tokens) if any(self._tokens) else None
        self._settings = settings or Settings()
        self._client = client

    def bm25(self, query: str) -> list[Hit]:
        terms = tokenize(query)
        if self._bm25 is None or not terms:
            return []
        scores = [float(s) for s in self._bm25.get_scores(terms)]
        hits = [Hit(i, s) for i, s in enumerate(scores) if s > 0 and set(terms) & set(self._tokens[i])]
        return sorted(hits, key=lambda h: (-h.score, h.index))

    def search(self, query: str, limit: int) -> tuple[list[Hit], str | None]:
        lexical = self.bm25(query)
        if self._settings.runbook_search != "hybrid" or not self._docs:
            return lexical[:limit], None
        try:
            vectors = _embed([*self._docs, query], self._settings, self._client)
        except EmbeddingError:
            return lexical[:limit], FALLBACK_NOTE
        qvec = vectors[-1]
        try:
            sims = [_cosine(qvec, v) for v in vectors[:-1]]
        except EmbeddingError:
            return lexical[:limit], FALLBACK_NOTE
        semantic = sorted(range(len(sims)), key=lambda i: (-sims[i], i))
        fused: dict[int, float] = {}
        for rank, hit in enumerate(lexical):
            fused[hit.index] = fused.get(hit.index, 0.0) + 1.0 / (RRF_K + rank + 1)
        for rank, i in enumerate(semantic):
            fused[i] = fused.get(i, 0.0) + 1.0 / (RRF_K + rank + 1)
        ranked = sorted(fused.items(), key=lambda kv: (-kv[1], kv[0]))
        return [Hit(i, s) for i, s in ranked[:limit]], None


def clear_embedding_cache() -> None:
    with _cache_lock:
        _cache.clear()
