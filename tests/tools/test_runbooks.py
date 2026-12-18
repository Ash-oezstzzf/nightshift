"""Runbooks and past incidents: content, loading from fixed folders only (C-19), BM25 search and
the hybrid mode with a mocked Ollama (no network)."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from nightshift import config
from nightshift import contracts as c
from nightshift.config import Settings
from nightshift.sim import Simulator
from nightshift.tools import (
    ToolRegistry,
    load_past_incidents,
    load_runbooks,
    parse_past_incidents,
    parse_runbook,
    retrieval,
)
from nightshift.tools.knowledge import MAX_RUNBOOK_BYTES, slugify
from nightshift.tools.retrieval import FALLBACK_NOTE, Retriever, tokenize


@pytest.fixture(autouse=True)
def fresh_caches() -> Iterator[None]:
    load_runbooks.cache_clear()
    load_past_incidents.cache_clear()
    retrieval.clear_embedding_cache()
    yield
    load_runbooks.cache_clear()
    load_past_incidents.cache_clear()
    retrieval.clear_embedding_cache()


@pytest.fixture
def reg() -> ToolRegistry:
    sim = Simulator(seed=1)
    sim.advance(5)
    return ToolRegistry(sim)


# --- the shipped knowledge files ------------------------------------------------------------------


def test_about_ten_runbooks_with_standard_sections() -> None:
    sections = load_runbooks()
    books = {s.runbook for s in sections}
    assert 9 <= len(books) <= 14
    for book in books:
        names = {s.section for s in sections if s.runbook == book}
        assert "mitigation" in names or "when-to-roll-back" in names, book
    assert all(c.is_evidence_id(s.id) for s in sections)
    assert "runbook:redis-outage#mitigation" in {s.id for s in sections}
    assert len({s.id for s in sections}) == len(sections)


def test_about_fifteen_past_incidents_across_all_categories() -> None:
    incidents = load_past_incidents()
    assert 12 <= len(incidents) <= 20
    assert {i.category for i in incidents} == set(c.CATEGORIES)
    assert all(c.is_evidence_id(i.id) for i in incidents)
    assert all(set(i.services) <= set(c.NODES) for i in incidents)
    # Some are misleading on purpose: same symptom, different cause.
    misleading = [i for i in incidents if "not" in i.title.lower() or "blamed" in i.title.lower()]
    assert len(misleading) >= 3


def test_knowledge_text_is_synthetic_and_generic() -> None:
    text = " ".join(s.text for s in load_runbooks()) + json.dumps([i.model_dump() for i in load_past_incidents()])
    for word in ("http://", "https://", "@", " cpu", " disk"):
        assert word not in text.lower(), word


# --- C-19: fixed folders, fixed names -------------------------------------------------------------


def test_c19_runbooks_only_from_the_fixed_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / "runbooks"
    folder.mkdir()
    (folder / "good-one.md").write_text("# Good\n\n## Symptoms\n\nerrors\n", encoding="utf-8")
    (folder / "Bad Name.md").write_text("## Symptoms\n\nignored\n", encoding="utf-8")
    (folder / "notes.txt").write_text("## Symptoms\n\nignored\n", encoding="utf-8")
    (folder / "huge.md").write_text("## Symptoms\n\n" + "x" * (MAX_RUNBOOK_BYTES + 1), encoding="utf-8")
    sub = folder / "sub.md"
    sub.mkdir()
    outside = tmp_path / "secret.md"
    outside.write_text("## Symptoms\n\nsecret\n", encoding="utf-8")
    try:
        os.symlink(outside, folder / "link.md")
    except OSError:
        pass  # creating symlinks needs a privilege on Windows; the other cases still run
    monkeypatch.setattr(config, "RUNBOOKS_DIR", folder)
    sections = load_runbooks()
    assert [s.id for s in sections] == ["runbook:good-one#symptoms"]
    monkeypatch.setattr(config, "RUNBOOKS_DIR", tmp_path / "missing")
    load_runbooks.cache_clear()
    assert load_runbooks() == ()


def test_c19_incidents_only_from_the_fixed_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    assert load_past_incidents() == ()
    (tmp_path / "past_incidents.json").write_text(" " * 300_000, encoding="utf-8")
    load_past_incidents.cache_clear()
    with pytest.raises(ValueError, match="too large"):
        load_past_incidents()


def incident(**overrides: Any) -> dict[str, Any]:
    base = {
        "slug": "pm-100",
        "title": "t",
        "date": "2026-01-01",
        "services": ["cart"],
        "category": "bad_deploy",
        "summary": "s",
        "resolution": "r",
    }
    return base | overrides


@pytest.mark.parametrize(
    "raw",
    [
        json.dumps({"not": "a list"}),
        json.dumps([incident(), incident()]),
        json.dumps([incident(slug="../x")]),
        json.dumps([incident(category="made_up")]),
        json.dumps([incident(extra="field")]),
        json.dumps([incident(summary="x" * 701)]),
    ],
)
def test_bad_incident_files_are_refused(raw: str) -> None:
    with pytest.raises((ValueError, ValidationError)):
        parse_past_incidents(raw)


def test_parse_runbook_sections() -> None:
    sections = parse_runbook(
        "demo", "intro text\n# Title\n## Checks\none\n## Checks\ntwo\n## Empty\n\n## Odd! Heading?\nx"
    )
    assert [s.section for s in sections] == ["overview", "checks", "checks-2", "odd-heading"]
    assert sections[0].title == "Title" and sections[1].text == "one"
    assert parse_runbook("plain", "## A\nb")[0].title == "plain"
    with pytest.raises(ValueError):
        parse_runbook("../evil", "## A\nb")
    assert slugify("!!!") == "section"


# --- search ---------------------------------------------------------------------------------------


def test_tokenize_is_plain() -> None:
    assert tokenize("Redis: connection-refused (6379)!") == ["redis", "connection", "refused", "6379"]
    assert tokenize("") == []


def test_search_runbooks_finds_the_right_runbook(reg: ToolRegistry) -> None:
    cases = {
        "redis connection refused": "redis-outage",
        "payment provider timeout 5000ms": "payment-provider",
        "pool near limit timed out waiting for a database connection": "db-pool-exhaustion",
        "rate limit exceeded 429": "rate-limiting",
        "worker exited with code 1": "crash-loops",
        "seq scan slow query": "slow-queries",
    }
    for query, runbook in cases.items():
        result = reg.call("search_runbooks", {"query": query})
        assert result["items"][0]["runbook"] == runbook, query
        assert result["note"] is None
        first = result["items"][0]
        assert set(first) == {"id", "runbook", "title", "section", "text", "score"}
        assert len(first["text"]) <= 600 and first["score"] > 0


def test_search_past_incidents_returns_lookalikes(reg: ToolRegistry) -> None:
    result = reg.call("search_past_incidents", {"query": "checkout errors after a deploy", "limit": 5})
    ids = [i["id"] for i in result["items"]]
    assert "incident:pm-001" in ids and "incident:pm-002" in ids
    item = result["items"][0]
    assert set(item) == {"id", "title", "date", "services", "category", "summary", "resolution", "score"}
    scores = [i["score"] for i in result["items"]]
    assert scores == sorted(scores, reverse=True)


def test_search_with_no_hits_or_no_knowledge(reg: ToolRegistry) -> None:
    nothing = reg.call("search_runbooks", {"query": "zzzz qqqq"})
    assert nothing["items"] == [] and "no matching" in nothing["note"]
    nothing = reg.call("search_past_incidents", {"query": "zzzz qqqq"})
    assert nothing["items"] == [] and "no matching" in nothing["note"]
    empty = ToolRegistry(Simulator(), runbooks=[], incidents=[])
    assert empty.call("search_runbooks", {"query": "redis"})["note"] == "no runbooks are available"
    assert empty.call("search_past_incidents", {"query": "redis"})["note"] == "no past incidents are available"
    assert Retriever([]).search("redis", 3) == ([], None)
    assert Retriever(["a b"]).bm25("!!!") == []


# --- hybrid retrieval with a mocked Ollama --------------------------------------------------------

HYBRID = Settings(runbook_search="hybrid", ollama_url="http://127.0.0.1:11434")
VOCAB = ("redis", "cache", "payment", "provider", "pool", "deploy", "flag", "queue")


def fake_vector(text: str) -> list[float]:
    words = tokenize(text)
    return [float(words.count(v)) + 0.01 for v in VOCAB]


def embed_handler(seen: list[dict[str, Any]]) -> Any:
    def handle(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append({"url": str(request.url), "body": body})
        return httpx.Response(200, json={"embeddings": [fake_vector(t) for t in body["input"]]})

    return handle


def hybrid_registry(handler: Any) -> ToolRegistry:
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return ToolRegistry(Simulator(), settings=HYBRID, http_client=client)


def test_hybrid_fuses_bm25_and_embeddings() -> None:
    seen: list[dict[str, Any]] = []
    reg = hybrid_registry(embed_handler(seen))
    result = reg.call("search_runbooks", {"query": "redis cache down", "limit": 3})
    assert result["note"] is None
    assert result["items"][0]["runbook"] == "redis-outage"
    assert seen[0]["url"] == "http://127.0.0.1:11434/api/embed"
    assert seen[0]["body"]["model"] == "nomic-embed-text"
    calls = len(seen)
    reg.call("search_runbooks", {"query": "redis cache down", "limit": 3})
    assert len(seen) == calls  # document and query vectors are cached in memory
    inc = reg.call("search_past_incidents", {"query": "payment provider timeouts"})
    assert inc["items"] and inc["note"] is None


@pytest.mark.parametrize(
    "answer",
    [
        httpx.ConnectError("refused"),
        httpx.Response(500, json={"error": "boom"}),
        httpx.Response(200, json={"embeddings": "nope"}),
        httpx.Response(200, json={"embeddings": [[1.0]]}),
        httpx.Response(200, text="not json"),
        httpx.Response(200, json=["not", "an", "object"]),
    ],
)
def test_hybrid_falls_back_to_bm25_with_a_note(answer: httpx.Response | Exception) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if isinstance(answer, Exception):
            raise answer
        return answer

    reg = hybrid_registry(handle)
    result = reg.call("search_runbooks", {"query": "redis connection refused"})
    assert result["note"] == FALLBACK_NOTE
    plain = ToolRegistry(Simulator()).call("search_runbooks", {"query": "redis connection refused"})
    assert result["items"] == plain["items"]


def test_hybrid_rejects_bad_vectors_and_mismatched_sizes() -> None:
    def bad_vectors(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        return httpx.Response(200, json={"embeddings": [["x"] for _ in body["input"]]})

    assert hybrid_registry(bad_vectors).call("search_runbooks", {"query": "redis"})["note"] == FALLBACK_NOTE
    retrieval.clear_embedding_cache()
    sizes = iter(range(1, 1000))

    def ragged(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        return httpx.Response(200, json={"embeddings": [[1.0] * next(sizes) for _ in body["input"]]})

    assert hybrid_registry(ragged).call("search_runbooks", {"query": "redis"})["note"] == FALLBACK_NOTE


def test_hybrid_without_injected_client_uses_configured_url(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[dict[str, Any]] = []
    transport = httpx.MockTransport(embed_handler(seen))
    real_client = httpx.Client

    def client_factory(**kwargs: Any) -> httpx.Client:
        assert isinstance(kwargs["timeout"], httpx.Timeout)
        return real_client(transport=transport, timeout=kwargs["timeout"])

    monkeypatch.setattr(httpx, "Client", client_factory)
    retriever = Retriever(["redis cache outage", "payment provider"], HYBRID)
    hits, note = retriever.search("redis", 2)
    assert note is None and hits[0].index == 0
    assert seen and seen[0]["url"].startswith(HYBRID.ollama_url)


def test_cosine_of_zero_vectors_is_zero() -> None:
    assert retrieval._cosine([0.0, 0.0], [1.0, 2.0]) == 0.0


@pytest.mark.live
def test_live_hybrid_search_with_ollama() -> None:
    """One real embedding round trip (opt in: NIGHTSHIFT_LIVE_TESTS=1; needs nomic-embed-text pulled)."""
    reg = ToolRegistry(Simulator(), settings=Settings(runbook_search="hybrid"))
    result = reg.call("search_runbooks", {"query": "redis connection refused"})
    assert result["note"] is None
    assert result["items"][0]["runbook"] == "redis-outage"
