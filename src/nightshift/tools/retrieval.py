"""Ranking for runbooks and past incidents (`Settings.runbook_search`).

- `bm25`: rank-bm25 over lower-cased word tokens. The default: no models, fully repeatable.
- `hybrid`: BM25 and nearest neighbours by meaning, joined with reciprocal rank fusion (k=60).
- `reranked`: the best candidates of `hybrid`, put in order by a reranker.

The last two need the optional models (see `semantic.py`). Without them the search falls back to BM25
and says so in the note, so an investigation never stops because of a missing model.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass

from rank_bm25 import BM25Okapi

from nightshift.config import Settings
from nightshift.tools.semantic import Encoder, SemanticIndex, SemanticSearchError, shared_index

log = logging.getLogger(__name__)

RRF_K = 60
CANDIDATES = 12  # what the reranker looks at
FALLBACK_NOTE = "meaning-based search is unavailable; results use keyword search only"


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


def fuse(rankings: Iterable[list[Hit]]) -> list[Hit]:
    """Reciprocal rank fusion: only the positions count, so the scores need no common scale."""
    fused: dict[int, float] = {}
    for ranking in rankings:
        for rank, hit in enumerate(ranking):
            fused[hit.index] = fused.get(hit.index, 0.0) + 1.0 / (RRF_K + rank + 1)
    return [Hit(i, s) for i, s in sorted(fused.items(), key=lambda kv: (-kv[1], kv[0]))]


class Retriever:
    """Ranks a fixed list of documents for free-text queries."""

    def __init__(self, documents: list[str], settings: Settings | None = None, encoder: Encoder | None = None):
        self._tokens = [tokenize(d) for d in documents]
        self._bm25 = BM25Okapi(self._tokens) if any(self._tokens) else None
        self._mode = (settings or Settings()).runbook_search
        self._index: SemanticIndex | None = None
        if self._mode != "bm25" and documents:
            try:
                self._index = SemanticIndex(documents, encoder) if encoder else shared_index(tuple(documents))
            except (SemanticSearchError, OSError, RuntimeError, ValueError) as exc:
                log.warning(
                    "meaning-based search is off", extra={"error_type": type(exc).__name__, "reason": str(exc)[:200]}
                )

    def bm25(self, query: str) -> list[Hit]:
        terms = tokenize(query)
        if self._bm25 is None or not terms:
            return []
        scores = [float(s) for s in self._bm25.get_scores(terms)]
        hits = [Hit(i, s) for i, s in enumerate(scores) if s > 0 and set(terms) & set(self._tokens[i])]
        return sorted(hits, key=lambda h: (-h.score, h.index))

    def nearest(self, query: str) -> list[Hit]:
        """Every document by similarity of meaning; empty without the models."""
        if self._index is None:
            return []
        return [Hit(i, s) for i, s in self._index.nearest(query, len(self._tokens))]

    def rerank(self, query: str, hits: list[Hit]) -> list[Hit]:
        """The best `CANDIDATES` hits in the reranker's order; unchanged without the models."""
        if self._index is None:
            return hits
        return [Hit(i, s) for i, s in self._index.rerank(query, [h.index for h in hits[:CANDIDATES]])]

    def search(self, query: str, limit: int) -> tuple[list[Hit], str | None]:
        lexical = self.bm25(query)
        if self._mode == "bm25" or not self._tokens:
            return lexical[:limit], None
        if self._index is None or not tokenize(query):
            return lexical[:limit], FALLBACK_NOTE if self._index is None else None
        try:
            hits = fuse([lexical, self.nearest(query)])
            if self._mode == "reranked":
                hits = self.rerank(query, hits)
        except (RuntimeError, ValueError) as exc:
            log.warning("meaning-based search failed", extra={"error_type": type(exc).__name__})
            return lexical[:limit], FALLBACK_NOTE
        return hits[:limit], None
