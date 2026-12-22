"""Meaning-based search: a Hugging Face embedding model, a Qdrant index and a reranker.

The models are optional (`pip install .[search]`) and never downloaded at run time: they are loaded from
`config.MODELS_DIR`, where `scripts/fetch_models.py` puts them. Each is pinned to one revision, and the
SHA-256 of its weights is checked before loading. Weights are safetensors only, so loading cannot run
code. Everything runs on the CPU, which leaves a small GPU to the language model.

Qdrant runs inside the process and in memory: the documents are a few files that ship with the
repository, so the index is rebuilt at start and there is no second copy to protect or keep in step.
"""

from __future__ import annotations

import hashlib
import logging
import os
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Protocol

from nightshift import config

log = logging.getLogger(__name__)

COLLECTION = "documents"
MAX_QUERY_CHARS = 1_000


@dataclass(frozen=True)
class HubModel:
    repo: str
    revision: str
    licence: str
    weights_sha256: str
    query_prefix: str = ""

    @property
    def folder(self) -> Path:
        return config.MODELS_DIR / self.repo.replace("/", "--")


EMBEDDER = HubModel(
    repo="BAAI/bge-small-en-v1.5",
    revision="5c38ec7c405ec4b44b94cc5a9bb96e735b38267a",
    licence="MIT",
    weights_sha256="3c9f31665447c8911517620762200d2245a2518d6e7208acc78cd9db317e21ad",
    query_prefix="Represent this sentence for searching relevant passages: ",
)
RERANKER = HubModel(
    repo="cross-encoder/ms-marco-MiniLM-L6-v2",
    revision="233902d25c440f23af6f7d6e94d2946bac0bee0a",
    licence="Apache-2.0",
    weights_sha256="821d1aa69520101d6e0737f78a042ae25b19e5cb9160701909d10434f4aeb0ae",
)


class SemanticSearchError(Exception):
    """The optional packages or the model files are missing, or a model failed."""


class Encoder(Protocol):
    """The two models. Tests use a fake one."""

    def embed(self, texts: Sequence[str], *, query: bool) -> list[list[float]]: ...

    def rerank(self, query: str, texts: Sequence[str]) -> list[float]: ...


def check_weights(model: HubModel) -> Path:
    """The folder of a model whose weights are the pinned ones."""
    weights = model.folder / "model.safetensors"
    if not weights.is_file():
        raise SemanticSearchError(f"{model.repo} is not in {config.MODELS_DIR}; run scripts/fetch_models.py")
    with weights.open("rb") as fh:
        digest = hashlib.file_digest(fh, "sha256").hexdigest()
    if digest != model.weights_sha256:
        raise SemanticSearchError(f"the weights of {model.repo} are not the pinned ones")
    return model.folder


class HubEncoder:
    def __init__(self) -> None:
        # Read when the libraries are imported below.
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
        os.environ.setdefault("TQDM_DISABLE", "1")
        try:
            from sentence_transformers import CrossEncoder, SentenceTransformer
        except ImportError as exc:
            raise SemanticSearchError("the optional search packages are not installed") from exc
        safe = {"use_safetensors": True}
        self._embedder = SentenceTransformer(
            str(check_weights(EMBEDDER)), device="cpu", local_files_only=True, model_kwargs=safe
        )
        self._reranker = CrossEncoder(
            str(check_weights(RERANKER)), device="cpu", local_files_only=True, model_kwargs=safe
        )
        self._lock = threading.Lock()

    def embed(self, texts: Sequence[str], *, query: bool) -> list[list[float]]:
        prefix = EMBEDDER.query_prefix if query else ""
        with self._lock:
            vectors = self._embedder.encode(
                [prefix + t for t in texts], normalize_embeddings=True, show_progress_bar=False
            )
        return [[float(x) for x in v] for v in vectors]

    def rerank(self, query: str, texts: Sequence[str]) -> list[float]:
        with self._lock:
            scores = self._reranker.predict([(query, t) for t in texts], show_progress_bar=False)
        return [float(s) for s in scores]


@lru_cache(maxsize=1)
def hub_encoder() -> Encoder:
    """The real models, loaded once per process (a few seconds)."""
    return HubEncoder()


class SemanticIndex:
    """Nearest documents by meaning, and a second look at candidates by the reranker."""

    def __init__(self, documents: Sequence[str], encoder: Encoder) -> None:
        try:
            from qdrant_client import QdrantClient, models
        except ImportError as exc:
            raise SemanticSearchError("the optional search packages are not installed") from exc
        self._documents = tuple(documents)
        self._encoder = encoder
        self._lock = threading.Lock()
        vectors = encoder.embed(self._documents, query=False)
        self._client = QdrantClient(location=":memory:")
        self._client.create_collection(
            COLLECTION, vectors_config=models.VectorParams(size=len(vectors[0]), distance=models.Distance.COSINE)
        )
        self._client.upsert(
            COLLECTION, points=[models.PointStruct(id=i, vector=v, payload={}) for i, v in enumerate(vectors)]
        )

    def nearest(self, query: str, limit: int) -> list[tuple[int, float]]:
        """(document index, cosine similarity), best first."""
        vector = self._encoder.embed([query[:MAX_QUERY_CHARS]], query=True)[0]
        with self._lock:
            found = self._client.query_points(COLLECTION, query=vector, limit=limit).points
        return sorted(((int(p.id), float(p.score)) for p in found), key=lambda hit: (-hit[1], hit[0]))

    def rerank(self, query: str, candidates: Sequence[int]) -> list[tuple[int, float]]:
        """The same candidates, ordered by how well the reranker thinks each answers the query."""
        if not candidates:
            return []
        scores = self._encoder.rerank(query[:MAX_QUERY_CHARS], [self._documents[i] for i in candidates])
        return sorted(zip(candidates, scores, strict=True), key=lambda hit: (-hit[1], hit[0]))


@lru_cache(maxsize=8)
def shared_index(documents: tuple[str, ...]) -> SemanticIndex:
    """One index per document set and process; every simulator searches the same files."""
    return SemanticIndex(documents, hub_encoder())
