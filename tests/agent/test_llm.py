"""OllamaChat request and response shapes (httpx.MockTransport, no network), safe ModelErrors, timeouts
(C-22, T-29), the readiness probe (T-49) and FakeChat."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import httpx
import pytest

from nightshift.agent.llm import (
    FakeChat,
    ModelError,
    OllamaChat,
    check_model,
    normalise_tool_calls,
    parse_chat_response,
)
from nightshift.config import Settings
from nightshift.contracts import ChatModel, ChatResult

SETTINGS = Settings(ollama_url="http://ollama.test:11434", model="qwen3:4b", seed=7, num_ctx=4096)


def transport(handler: Callable[[httpx.Request], httpx.Response], seen: list[httpx.Request] | None = None) -> Any:
    def wrapped(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        return handler(request)

    return httpx.MockTransport(wrapped)


def reply(message: dict[str, Any], **extra: Any) -> httpx.Response:
    body = {"model": "qwen3:4b", "message": {"role": "assistant", **message}, "done": True, **extra}
    return httpx.Response(200, json=body)


async def test_request_shape_and_timeouts() -> None:
    seen: list[httpx.Request] = []
    model = OllamaChat(SETTINGS, transport=transport(lambda r: reply({"content": "{}"}), seen))
    tools = [{"type": "function", "function": {"name": "get_alerts", "parameters": {"type": "object"}}}]
    fmt = {"type": "object"}
    await model.chat([{"role": "user", "content": "hi"}], tools=tools, format=fmt, think=True, num_predict=128)
    request = seen[0]
    assert request.method == "POST" and str(request.url) == "http://ollama.test:11434/api/chat"
    body = json.loads(request.content)
    assert body == {
        "model": "qwen3:4b",
        "messages": [{"role": "user", "content": "hi"}],
        "stream": False,
        "think": True,
        "keep_alive": "10m",
        "options": {"temperature": 0.0, "seed": 7, "num_ctx": 4096, "num_predict": 128},
        "tools": tools,
        "format": fmt,
    }
    timeout = request.extensions["timeout"]
    assert timeout["connect"] == SETTINGS.connect_timeout_s and timeout["read"] == SETTINGS.request_timeout_s


def test_request_without_tools_format_or_cap() -> None:
    body = OllamaChat(SETTINGS).build_request([{"role": "user", "content": "x"}])
    assert "tools" not in body and "format" not in body and "num_predict" not in body["options"]
    assert body["think"] is False and OllamaChat(SETTINGS).name == "qwen3:4b"
    assert isinstance(OllamaChat(SETTINGS), ChatModel) and isinstance(FakeChat([]), ChatModel)


async def test_response_parsing_thinking_tool_calls_and_tokens() -> None:
    message = {
        "content": "",
        "thinking": "check alerts first",
        "tool_calls": [
            {"function": {"name": "get_alerts", "arguments": {"include_resolved": True}}},
            {"function": {"name": "search_logs", "arguments": '{"service": "checkout"}'}},
        ],
    }
    model = OllamaChat(SETTINGS, transport=transport(lambda r: reply(message, prompt_eval_count=812, eval_count=34)))
    result = await model.chat([])
    assert result.thinking == "check alerts first"
    assert result.tool_calls == [
        {"name": "get_alerts", "arguments": {"include_resolved": True}},
        {"name": "search_logs", "arguments": {"service": "checkout"}},
    ]
    assert (result.prompt_tokens, result.completion_tokens) == (812, 34)
    assert result.duration_ms >= 0


def test_think_tags_in_content_move_to_thinking() -> None:
    body = {"message": {"content": '<think>reason here</think>\n{"tool": "x"}', "thinking": ""}}
    result = parse_chat_response(body, 5.0)
    assert result.content == '{"tool": "x"}' and result.thinking == "reason here"
    result = parse_chat_response({"message": {"content": "<think>a</think>b", "thinking": "pre"}}, 1.0)
    assert result.thinking == "pre\na" and result.content == "b"


def test_tool_call_normalisation_edge_cases() -> None:
    raw = [
        {"function": {"name": "a", "arguments": "not json"}},
        {"function": {"name": "b", "arguments": ""}},
        {"function": {"name": "c", "arguments": None}},
        {"name": "d", "arguments": {"x": 1}},
        {"function": {"name": ""}},
        {"function": "weird"},
        "junk",
    ]
    assert normalise_tool_calls(raw) == [
        {"name": "a", "arguments": "not json"},
        {"name": "b", "arguments": {}},
        {"name": "c", "arguments": {}},
        {"name": "d", "arguments": {"x": 1}},
    ]
    assert normalise_tool_calls(None) == []


@pytest.mark.parametrize(
    "body",
    [[], {"message": "x"}, {"message": {"content": 5}}, {"message": {"content": "", "thinking": 3}}],
)
def test_bad_bodies_raise_bad_response(body: object) -> None:
    with pytest.raises(ModelError) as info:
        parse_chat_response(body, 0.0)
    assert info.value.kind == "bad_response"


def test_bad_token_counts_become_zero() -> None:
    result = parse_chat_response({"message": {"content": "x"}, "prompt_eval_count": -3, "eval_count": True}, 0)
    assert (result.prompt_tokens, result.completion_tokens) == (0, 0)


def raise_(exc: Exception) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        raise exc

    return handler


@pytest.mark.parametrize(
    ("handler", "kind", "message"),
    [
        (lambda r: httpx.Response(500, text="Traceback: secret"), "http", "The model server answered with HTTP 500."),
        (lambda r: httpx.Response(404, json={"error": "model not found"}), "missing", "not installed"),
        (lambda r: httpx.Response(200, text="<html>"), "bad_response", "could not be read"),
        (raise_(httpx.ReadTimeout("slow")), "timeout", "did not answer in time"),
        (raise_(httpx.ConnectTimeout("slow")), "timeout", "did not answer in time"),
        (raise_(httpx.ConnectError("refused at C:/secret/path")), "unreachable", "unreachable"),
        (raise_(httpx.DecodingError("bad gzip")), "http", "returned an error"),
    ],
)
async def test_c22_t29_errors_become_safe_model_errors(
    handler: Callable[[httpx.Request], httpx.Response], kind: str, message: str
) -> None:
    model = OllamaChat(SETTINGS, transport=transport(handler))
    with pytest.raises(ModelError) as info:
        await model.chat([])
    assert info.value.kind == kind and message in str(info.value)
    assert "secret" not in str(info.value) and info.value.__cause__ is None


async def test_oversized_replies_are_refused() -> None:
    big = b'{"message": {"content": "' + b"x" * (4 * 1024 * 1024 + 10) + b'"}}'
    model = OllamaChat(SETTINGS, transport=transport(lambda r: httpx.Response(200, content=big)))
    with pytest.raises(ModelError) as info:
        await model.chat([])
    assert info.value.kind == "bad_response"


def test_ollama_client_ignores_proxy_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.invalid:1")
    # trust_env=False is passed on every client; checking the built client keeps this from regressing
    captured: dict[str, Any] = {}
    real = httpx.AsyncClient

    class Spy(real):  # type: ignore[misc, valid-type]
        def __init__(self, **kw: Any) -> None:
            captured.update(kw)
            super().__init__(**kw)

    monkeypatch.setattr(httpx, "AsyncClient", Spy)
    import asyncio

    model = OllamaChat(SETTINGS, transport=transport(lambda r: reply({"content": "x"})))
    asyncio.run(model.chat([]))
    assert captured["trust_env"] is False and captured["follow_redirects"] is False


# --------------------------------------------------------------------------------------------------
# check_model (readiness, startup log)
# --------------------------------------------------------------------------------------------------

TAGS = {
    "models": [
        {"name": "nomic-embed-text:latest", "model": "nomic-embed-text:latest", "digest": "aaa"},
        {"name": "qwen3:4b", "model": "qwen3:4b", "digest": "e55aed6fe643"},
    ]
}


async def test_c22_t49_check_model_ok_with_digest() -> None:
    seen: list[httpx.Request] = []
    status = await check_model(SETTINGS, transport=transport(lambda r: httpx.Response(200, json=TAGS), seen))
    assert status.available and status.status == "ok" and status.digest == "e55aed6fe643"
    assert str(seen[0].url) == "http://ollama.test:11434/api/tags" and seen[0].method == "GET"
    assert seen[0].extensions["timeout"]["connect"] == SETTINGS.connect_timeout_s


async def test_check_model_untagged_name_matches_latest() -> None:
    settings = Settings(ollama_url="http://ollama.test:11434", model="nomic-embed-text")
    status = await check_model(settings, transport=transport(lambda r: httpx.Response(200, json=TAGS)))
    assert status.status == "ok" and status.digest == "aaa"


async def test_check_model_missing() -> None:
    settings = Settings(ollama_url="http://ollama.test:11434", model="llama9:1b")
    status = await check_model(settings, transport=transport(lambda r: httpx.Response(200, json=TAGS)))
    assert not status.available and status.status == "missing" and status.digest is None


@pytest.mark.parametrize(
    "handler",
    [
        raise_(httpx.ConnectError("refused")),
        lambda r: httpx.Response(500),
        lambda r: httpx.Response(200, text="nope"),
        lambda r: httpx.Response(200, json={"models": "x"}),
        lambda r: httpx.Response(200, json=[1]),
    ],
)
async def test_check_model_unreachable(handler: Callable[[httpx.Request], httpx.Response]) -> None:
    status = await check_model(SETTINGS, transport=transport(handler))
    assert not status.available and status.status == "unreachable"


async def test_check_model_skips_junk_entries() -> None:
    body = {"models": ["junk", {"name": "qwen3:4b", "digest": 5}]}
    status = await check_model(SETTINGS, transport=transport(lambda r: httpx.Response(200, json=body)))
    assert status.status == "ok" and status.digest is None


# --------------------------------------------------------------------------------------------------
# FakeChat
# --------------------------------------------------------------------------------------------------


async def test_fake_chat_scripts_and_records() -> None:
    fake = FakeChat([ChatResult(content="a"), "b", {"c": 1}, ModelError("timeout")])
    msgs = [{"role": "user", "content": "q"}]
    assert (await fake.chat(msgs, format={"type": "object"}, num_predict=9)).content == "a"
    msgs.append({"role": "assistant", "content": "later change"})
    assert fake.requests[0].messages == [{"role": "user", "content": "q"}]  # copied at call time
    assert fake.requests[0].num_predict == 9 and fake.requests[0].format == {"type": "object"}
    assert (await fake.chat(msgs)).content == "b"
    assert json.loads((await fake.chat(msgs)).content) == {"c": 1}
    with pytest.raises(ModelError):
        await fake.chat(msgs)
    with pytest.raises(ModelError) as info:
        await fake.chat(msgs)
    assert info.value.kind == "exhausted"


async def test_fake_chat_with_sync_and_async_functions() -> None:
    def sync(messages: Any, tools: Any, fmt: Any, think: bool) -> ChatResult:
        return ChatResult(content=f"{len(messages)}:{think}")

    async def async_(messages: Any, tools: Any, fmt: Any, think: bool) -> ChatResult:
        return ChatResult(content="async")

    assert (await FakeChat(sync).chat([{}], think=True)).content == "1:True"
    assert (await FakeChat(async_, name="f2").chat([])).content == "async"


def test_gpu_layers_are_sent_only_when_set() -> None:
    assert "num_gpu" not in OllamaChat(SETTINGS).build_request([])["options"]
    assert OllamaChat(replace(SETTINGS, num_gpu=37)).build_request([])["options"]["num_gpu"] == 37
