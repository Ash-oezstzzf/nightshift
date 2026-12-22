"""Meaning-based search with a fake encoder and the real Qdrant, and the checks around the model files."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from pathlib import Path

import pytest

from nightshift import config
from nightshift.config import ConfigError, Settings
from nightshift.sim import Simulator
from nightshift.tools import ToolRegistry, semantic
from nightshift.tools.retrieval import CANDIDATES, FALLBACK_NOTE, Hit, Retriever, fuse, tokenize

HYBRID = Settings(runbook_search="hybrid")
RERANKED = Settings(runbook_search="reranked")
# Words that mean the same get the same direction, so "sluggish" finds "slow" although no word matches.
MEANING = (("redis", "cache"), ("payment", "card", "till"), ("slow", "sluggish", "latency"), ("deploy", "release"))


class FakeEncoder:
    def __init__(self, broken: bool = False) -> None:
        self.broken = broken
        self.reranked: list[list[str]] = []

    def embed(self, texts: Sequence[str], *, query: bool) -> list[list[float]]:
        if self.broken and query:
            raise RuntimeError("model failed")
        return [[sum(tokenize(t).count(w) for w in group) + 0.01 for group in MEANING] for t in texts]

    def rerank(self, query: str, texts: Sequence[str]) -> list[float]:
        self.reranked.append(list(texts))
        return [float(len(set(tokenize(query)) & set(tokenize(t)))) for t in texts]


DOCS = ["the card terminal failed", "latency of the database", "a new release"]


def test_finds_by_meaning_what_keywords_miss() -> None:
    assert Retriever(DOCS).search("site is sluggish", 3) == ([], None)
    hits, note = Retriever(DOCS, HYBRID, FakeEncoder()).search("site is sluggish", 1)
    assert note is None and [h.index for h in hits] == [1]


def test_reranker_orders_a_bounded_number_of_candidates() -> None:
    encoder = FakeEncoder()
    docs = [f"release {i}" for i in range(40)]
    hits, note = Retriever(docs, RERANKED, encoder).search("release 7", 3)
    assert note is None and hits[0].index == 7 and len(hits) == 3
    assert [len(batch) for batch in encoder.reranked] == [CANDIDATES]


def test_fusion_rewards_agreement() -> None:
    assert [h.index for h in fuse([[Hit(1, 9.0), Hit(2, 1.0)], [Hit(2, 0.5), Hit(3, 0.4)]])] == [2, 1, 3]


def test_tools_use_it_and_keep_their_shape() -> None:
    reg = ToolRegistry(Simulator(), settings=HYBRID, encoder=FakeEncoder())
    result = reg.call("search_runbooks", {"query": "redis cache down", "limit": 3})
    assert result["note"] is None and result["items"][0]["runbook"] == "redis-outage"
    assert reg.call("search_past_incidents", {"query": "card payment trouble"})["items"]


def test_no_words_no_results() -> None:
    assert Retriever(DOCS, HYBRID, FakeEncoder()).search("!!!", 3) == ([], None)
    assert Retriever([], HYBRID, FakeEncoder()).search("redis", 3) == ([], None)


def test_falls_back_to_keywords_when_the_model_fails() -> None:
    hits, note = Retriever(DOCS, HYBRID, FakeEncoder(broken=True)).search("release", 3)
    assert note == FALLBACK_NOTE and [h.index for h in hits] == [2]


def test_falls_back_to_keywords_without_model_files(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path)
    semantic.hub_encoder.cache_clear()
    semantic.shared_index.cache_clear()
    retriever = Retriever([*DOCS, "only here"], HYBRID)
    hits, note = retriever.search("release", 3)
    assert note == FALLBACK_NOTE and [h.index for h in hits] == [2]
    assert retriever.nearest("release") == [] and retriever.rerank("release", hits) == hits


def test_only_the_pinned_weights_are_accepted(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path)
    model = semantic.HubModel("a/b", "r", "MIT", hashlib.sha256(b"good").hexdigest())
    with pytest.raises(semantic.SemanticSearchError, match="fetch_models"):
        semantic.check_weights(model)
    model.folder.mkdir()
    (model.folder / "model.safetensors").write_bytes(b"evil")
    with pytest.raises(semantic.SemanticSearchError, match="not the pinned"):
        semantic.check_weights(model)
    (model.folder / "model.safetensors").write_bytes(b"good")
    assert semantic.check_weights(model) == tmp_path / "a--b"


def test_models_are_pinned() -> None:
    for model in (semantic.EMBEDDER, semantic.RERANKER):
        assert len(model.revision) == 40 and len(model.weights_sha256) == 64
        assert model.licence in ("MIT", "Apache-2.0")


def test_setting_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NIGHTSHIFT_RUNBOOK_SEARCH", "reranked")
    assert Settings.from_env().runbook_search == "reranked"
    monkeypatch.setenv("NIGHTSHIFT_RUNBOOK_SEARCH", "magic")
    with pytest.raises(ConfigError, match="RUNBOOK_SEARCH"):
        Settings.from_env()


@pytest.mark.live
def test_live_real_models() -> None:
    """Opt in with NIGHTSHIFT_LIVE_TESTS=1; needs scripts/fetch_models.py."""
    semantic.hub_encoder.cache_clear()
    semantic.shared_index.cache_clear()
    reg = ToolRegistry(Simulator(), settings=RERANKED)
    result = reg.call("search_runbooks", {"query": "everything that remembers things for speed is down"})
    assert result["note"] is None and "redis-outage" in [i["runbook"] for i in result["items"]]
